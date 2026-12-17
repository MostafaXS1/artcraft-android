'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const zlib = require('zlib');
const crypto = require('crypto');
const { Readable } = require('stream');

const C = require('../containers');

// ---------------------------------------------------------------------------
// Tiny tar writer
// ---------------------------------------------------------------------------

function octal(n, len) {
  return n.toString(8).padStart(len - 1, '0') + '\0';
}

function header(e) {
  const h = Buffer.alloc(512);
  const put = (s, off, len) => h.write(s, off, Math.min(len, Buffer.byteLength(s)), 'utf8');
  put(e.name, 0, 100);
  put(octal(e.mode === undefined ? 0o644 : e.mode, 8), 100, 8);
  put(octal(0, 8), 108, 8);
  put(octal(0, 8), 116, 8);
  put(octal(e.size || 0, 12), 124, 12);
  put(octal(e.mtime || 0, 12), 136, 12);
  h.fill(0x20, 148, 156);
  h[156] = (e.type || '0').charCodeAt(0);
  put(e.link || '', 157, 100);
  put('ustar\0', 257, 6);
  put('00', 263, 2);
  put(e.prefix || '', 345, 155);
  let sum = 0;
  for (const b of h) sum += b;
  put(octal(sum, 7).slice(0, 6) + '\0 ', 148, 8);
  return h;
}

function padded(data) {
  const pad = (512 - (data.length % 512)) % 512;
  return Buffer.concat([data, Buffer.alloc(pad)]);
}

function tarBuffer(entries) {
  const parts = [];
  for (const e of entries) {
    let data = e.data === undefined ? Buffer.alloc(0) : Buffer.from(e.data);
    if (e.longName) {
      const n = Buffer.from(`${e.name}\0`);
      parts.push(header({ name: '././@LongLink', type: 'L', size: n.length }), padded(n));
      parts.push(header({ ...e, name: e.name.slice(0, 50), size: data.length }), padded(data));
      continue;
    }
    if (e.pax) {
      const recs = Object.entries(e.pax).map(([k, v]) => {
        const body = ` ${k}=${v}\n`;
        let len = Buffer.byteLength(body) + 1;
        while (String(len).length + Buffer.byteLength(body) !== len) len = String(len).length + Buffer.byteLength(body);
        return `${len}${body}`;
      });
      const p = Buffer.from(recs.join(''));
      parts.push(header({ name: 'PaxHeader', type: 'x', size: p.length }), padded(p));
    }
    if (e.type === '5' || e.type === '2' || e.type === '1') data = Buffer.alloc(0);
    parts.push(header({ ...e, size: data.length }), padded(data));
  }
  parts.push(Buffer.alloc(1024));
  return Buffer.concat(parts);
}

const tgz = (entries) => zlib.gzipSync(tarBuffer(entries));
const sha = (buf) => crypto.createHash('sha256').update(buf).digest('hex');

function tmp(t) {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'rsenv-test-'));
  t.after(() => {
    try { C.removeTreeSync(d); } catch (_) { /* ignore */ }
  });
  return d;
}

async function extract(root, buf, opts = {}) {
  const ctx = C.createContext(root, opts.ctx);
  await C.extractStream(ctx, Readable.from([buf]), opts);
  return { ctx, stats: C.finishContext(ctx) };
}

function symlinkOrSkip(t, target, p) {
  try {
    fs.symlinkSync(target, p);
    return true;
  } catch (e) {
    if (e.code === 'EPERM' || e.code === 'EACCES') {
      t.skip('symlinks not permitted on this system');
      return false;
    }
    throw e;
  }
}

const canSymlink = (() => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'rsenv-probe-'));
  try {
    fs.symlinkSync('x', path.join(d, 'l'));
    return true;
  } catch (_) {
    return false;
  } finally {
    fs.rmSync(d, { recursive: true, force: true });
  }
})();

const isWin = process.platform === 'win32';

// ---------------------------------------------------------------------------

test('regular file, mode and directory', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  await extract(root, tgz([
    { name: 'bin/', type: '5', mode: 0o755 },
    { name: 'bin/tool', data: 'hello', mode: 0o755 },
    { name: 'etc/secret', data: 'x', mode: 0o4755 },
    { name: 'empty', data: '' },
  ]));
  assert.strictEqual(fs.readFileSync(path.join(root, 'bin', 'tool'), 'utf8'), 'hello');
  assert.strictEqual(fs.readFileSync(path.join(root, 'empty'), 'utf8'), '');
  assert.ok(fs.statSync(path.join(root, 'bin')).isDirectory());
  if (!isWin) {
    assert.strictEqual(fs.statSync(path.join(root, 'bin', 'tool')).mode & 0o7777, 0o755);
    assert.strictEqual(fs.statSync(path.join(root, 'etc', 'secret')).mode & 0o7777, 0o755);
  }
});

test('large file spanning many chunks', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  const big = crypto.randomBytes(3 * 1024 * 1024 + 123);
  await extract(root, tgz([{ name: 'big.bin', data: big }, { name: 'after', data: 'ok' }]));
  assert.ok(fs.readFileSync(path.join(root, 'big.bin')).equals(big));
  assert.strictEqual(fs.readFileSync(path.join(root, 'after'), 'utf8'), 'ok');
});

test('symlink is stored verbatim', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  if (!canSymlink) return t.skip('symlinks not permitted');
  await extract(root, tgz([
    { name: 'usr/bin/', type: '5' },
    { name: 'bin', type: '2', link: '/usr/bin' },
    { name: 'rel', type: '2', link: 'usr/bin' },
  ]));
  assert.strictEqual(fs.readlinkSync(path.join(root, 'bin')), '/usr/bin');
  assert.strictEqual(fs.readlinkSync(path.join(root, 'rel')), 'usr/bin');
});

test('hardlink', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  await extract(root, tgz([
    { name: 'a', data: 'same', mode: 0o755 },
    { name: 'b', type: '1', link: 'a' },
  ]));
  assert.strictEqual(fs.readFileSync(path.join(root, 'b'), 'utf8'), 'same');
});

test('hardlink falls back to copy when linking is denied', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  const link = () => {
    const e = new Error('denied');
    e.code = 'EPERM';
    throw e;
  };
  await extract(root, tgz([
    { name: 'a', data: 'same', mode: 0o755 },
    { name: 'sub/b', type: '1', link: 'a' },
  ]), { ctx: { link } });
  assert.strictEqual(fs.readFileSync(path.join(root, 'sub', 'b'), 'utf8'), 'same');
  assert.notStrictEqual(fs.statSync(path.join(root, 'a')).ino, fs.statSync(path.join(root, 'sub', 'b')).ino);
});

test('hardlink whose target appears later is copied at the end', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  await extract(root, tgz([
    { name: 'b', type: '1', link: 'a' },
    { name: 'a', data: 'late' },
  ]));
  assert.strictEqual(fs.readFileSync(path.join(root, 'b'), 'utf8'), 'late');
});

test('GNU long name', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  const name = `${'d'.repeat(60)}/${'e'.repeat(60)}/file.txt`;
  await extract(root, tgz([{ name, longName: true, data: 'long' }]));
  assert.strictEqual(fs.readFileSync(path.join(root, ...name.split('/')), 'utf8'), 'long');
});

test('PAX path overrides the header name', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  const name = `pax/${'ü'.repeat(70)}/f`;
  await extract(root, tgz([{ name: 'short', pax: { path: name }, data: 'pax' }]));
  assert.strictEqual(fs.readFileSync(path.join(root, ...name.split('/')), 'utf8'), 'pax');
  assert.ok(!fs.existsSync(path.join(root, 'short')));
});

test('ustar prefix field is honoured', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  await extract(root, tgz([{ name: 'file', prefix: 'deep/dir', data: 'p' }]));
  assert.strictEqual(fs.readFileSync(path.join(root, 'deep', 'dir', 'file'), 'utf8'), 'p');
});

test('path traversal never escapes the rootfs', async (t) => {
  const base = tmp(t);
  const root = path.join(base, 'rootfs');
  const { stats } = await extract(root, tgz([
    { name: '../evil', data: 'x' },
    { name: '/abs/../../evil2', data: 'x' },
    { name: 'a/../../evil3', data: 'x' },
    { name: '/abs/ok', data: 'fine' },
  ]));
  assert.ok(!fs.existsSync(path.join(base, 'evil')));
  assert.ok(!fs.existsSync(path.join(base, 'evil2')));
  assert.ok(!fs.existsSync(path.join(base, 'evil3')));
  assert.strictEqual(stats.skipped, 3);
  assert.strictEqual(fs.readFileSync(path.join(root, 'abs', 'ok'), 'utf8'), 'fine');
});

test('entries below a symlinked parent are skipped', async (t) => {
  if (!canSymlink) return t.skip('symlinks not permitted');
  const base = tmp(t);
  const root = path.join(base, 'rootfs');
  const outside = path.join(base, 'outside');
  fs.mkdirSync(outside);
  const { stats } = await extract(root, tgz([
    { name: 'link', type: '2', link: outside },
    { name: 'link/pwned', data: 'x' },
    { name: 'link/sub/dir', type: '5' },
    { name: 'other', type: '1', link: 'link/pwned' },
  ]));
  assert.deepStrictEqual(fs.readdirSync(outside), []);
  assert.ok(stats.skipped >= 3);
});

test('hardlink through a symlink is refused', async (t) => {
  if (!canSymlink) return t.skip('symlinks not permitted');
  const base = tmp(t);
  const root = path.join(base, 'rootfs');
  const outside = path.join(base, 'outside');
  fs.mkdirSync(outside);
  fs.writeFileSync(path.join(outside, 'secret'), 's');
  await extract(root, tgz([
    { name: 'x', type: '2', link: outside },
    { name: 'h', type: '1', link: 'x/secret' },
  ]));
  assert.ok(!fs.existsSync(path.join(root, 'h')));
});

test('a file replaces an existing symlink instead of following it', async (t) => {
  if (!canSymlink) return t.skip('symlinks not permitted');
  const base = tmp(t);
  const root = path.join(base, 'rootfs');
  const outside = path.join(base, 'target-file');
  fs.writeFileSync(outside, 'orig');
  await extract(root, tgz([
    { name: 'f', type: '2', link: outside },
    { name: 'f', data: 'new' },
  ]));
  assert.strictEqual(fs.readFileSync(outside, 'utf8'), 'orig');
  assert.strictEqual(fs.readFileSync(path.join(root, 'f'), 'utf8'), 'new');
});

test('two OCI layers with whiteout and opaque directory', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  const ctx = C.createContext(root);
  const layer1 = tgz([
    { name: 'keep', data: 'k' },
    { name: 'gone', data: 'g' },
    { name: 'dir/', type: '5' },
    { name: 'dir/old1', data: '1' },
    { name: 'dir/old2', data: '2' },
    { name: 'sub/', type: '5' },
    { name: 'sub/inner', data: 'i' },
    { name: 'tree/deep/file', data: 'd' },
  ]);
  const layer2 = tgz([
    { name: '.wh.gone', data: '' },
    { name: 'dir/', type: '5' },
    { name: 'dir/.wh..wh..opq', data: '' },
    { name: 'dir/new', data: 'n' },
    { name: 'sub/.wh.inner', data: '' },
    { name: '.wh.tree', data: '' },
    { name: 'added', data: 'a' },
  ]);
  await C.extractStream(ctx, Readable.from([layer1]), { oci: true });
  await C.extractStream(ctx, Readable.from([layer2]), { oci: true });
  C.finishContext(ctx);
  assert.ok(fs.existsSync(path.join(root, 'keep')));
  assert.ok(!fs.existsSync(path.join(root, 'gone')));
  assert.deepStrictEqual(fs.readdirSync(path.join(root, 'dir')), ['new']);
  assert.ok(!fs.existsSync(path.join(root, 'sub', 'inner')));
  assert.ok(!fs.existsSync(path.join(root, 'tree')));
  assert.ok(fs.existsSync(path.join(root, 'added')));
  assert.ok(!fs.existsSync(path.join(root, '.wh.gone')));
});

test('read-only directories are made writable during extraction and removable afterwards', async (t) => {
  const root = path.join(tmp(t), 'rootfs');
  await extract(root, tgz([
    { name: 'ro/', type: '5', mode: 0o555 },
    { name: 'ro/file', data: 'x', mode: 0o444 },
  ]));
  if (!isWin) assert.strictEqual(fs.statSync(path.join(root, 'ro')).mode & 0o777, 0o755 & 0o555 | 0o700);
  await C.removeTree(root);
  assert.ok(!fs.existsSync(root));
});

test('environment file round-trip', (t) => {
  const files = tmp(t);
  assert.deepStrictEqual(C.readEnvironment(files), { kind: 'termux' });
  assert.strictEqual(C.writeEnvironment(files, { kind: 'container', name: 'ubuntu' }), true);
  assert.strictEqual(fs.readFileSync(C.environmentFile(files), 'utf8'), 'container ubuntu');
  assert.deepStrictEqual(C.readEnvironment(files), { kind: 'container', name: 'ubuntu' });
  assert.strictEqual(C.writeEnvironment(files, { kind: 'container', name: 'ubuntu' }), false);
  assert.strictEqual(C.writeEnvironment(files, { kind: 'termux' }), true);
  assert.strictEqual(fs.readFileSync(C.environmentFile(files), 'utf8'), 'termux');
  assert.deepStrictEqual(fs.readdirSync(files), ['rscode-environment']);
  assert.deepStrictEqual(C.parseEnvironment('container ../evil'), { kind: 'termux' });
  assert.deepStrictEqual(C.parseEnvironment('container alpine\n'), { kind: 'container', name: 'alpine' });
});

test('environment file: android shell', (t) => {
  const files = tmp(t);
  assert.strictEqual(C.writeEnvironment(files, { kind: 'android' }), true);
  assert.strictEqual(fs.readFileSync(C.environmentFile(files), 'utf8'), 'android');
  assert.deepStrictEqual(C.readEnvironment(files), { kind: 'android' });
  assert.strictEqual(C.writeEnvironment(files, { kind: 'android' }), false);
  assert.strictEqual(C.writeEnvironment(files, { kind: 'termux' }), true);
  assert.deepStrictEqual(C.readEnvironment(files), { kind: 'termux' });
  assert.deepStrictEqual(C.parseEnvironment('android'), { kind: 'android' });
  assert.deepStrictEqual(C.parseEnvironment('android\n'), { kind: 'android' });
  assert.deepStrictEqual(C.parseEnvironment('  android  \r\n'), { kind: 'android' });
  assert.deepStrictEqual(C.parseEnvironment('androidx'), { kind: 'termux' });
});

test('getFilesDir', () => {
  const sep = path.sep;
  assert.strictEqual(C.getFilesDir({ RSCODE_TERMUX_REQ: ['', 'app', 'files', 'req'].join(sep) }), ['', 'app', 'files'].join(sep));
  assert.strictEqual(C.getFilesDir({ RSCODE_APP_ROOT: ['', 'app', 'files', 'x', 'root'].join(sep) }), ['', 'app', 'files'].join(sep));
  assert.strictEqual(C.getFilesDir({}), null);
});

test('remove() deletes a tree containing a read-only directory', async (t) => {
  const files = tmp(t);
  const rootfs = C.rootfsPath(files, 'demo');
  fs.mkdirSync(path.join(rootfs, 'locked', 'inner'), { recursive: true });
  fs.writeFileSync(path.join(rootfs, 'locked', 'inner', 'f'), 'x');
  fs.chmodSync(path.join(rootfs, 'locked', 'inner'), 0o555);
  fs.chmodSync(path.join(rootfs, 'locked'), 0o555);
  fs.writeFileSync(path.join(C.containerPath(files, 'demo'), 'container.json'), '{}');
  assert.deepStrictEqual(C.listInstalled(files).map((c) => c.name), ['demo']);
  assert.strictEqual(await C.remove(files, 'demo'), true);
  assert.deepStrictEqual(fs.readdirSync(C.containersDir(files)), []);
  assert.strictEqual(await C.remove(files, 'demo'), false);
});

// --- install ---------------------------------------------------------------

function mockResponse(buf, status = 200, headers = {}) {
  const r = Readable.from([buf]);
  r.statusCode = status;
  r.headers = { 'content-length': String(buf.length), ...headers };
  return r;
}

function containersDirListing(files) {
  try { return fs.readdirSync(C.containersDir(files)); } catch (_) { return []; }
}

test('install a tar container: verify, unpack, configure, atomic rename', async (t) => {
  const files = tmp(t);
  const archive = tgz([
    { name: 'etc/', type: '5' },
    { name: 'etc/os-release', data: 'ID=test\n' },
    { name: 'etc/apt/apt.conf.d/docker-clean', data: 'x' },
    { name: 'bin/sh', data: '#!', mode: 0o755 },
  ]);
  const entry = {
    name: 'demo', label: 'Demo', version: '1', family: 'apt',
    source: { type: 'tar', url: 'https://example.invalid/demo.tar.gz', sha256: sha(archive), size: archive.length },
  };
  const stages = [];
  const dns = { resolvConf: path.join(files, 'dns-resolv'), hosts: path.join(files, 'dns-hosts') };
  fs.writeFileSync(dns.resolvConf, 'nameserver 9.9.9.9\n');
  const meta = await C.installContainer(files, entry, {
    get: async () => mockResponse(archive),
    onProgress: (p) => stages.push(p.stage),
    dns,
  });
  assert.strictEqual(meta.name, 'demo');
  const rootfs = C.rootfsPath(files, 'demo');
  assert.strictEqual(fs.readFileSync(path.join(rootfs, 'etc', 'resolv.conf'), 'utf8'), 'nameserver 9.9.9.9\n');
  assert.match(fs.readFileSync(path.join(rootfs, 'etc', 'hosts'), 'utf8'), /localhost/);
  assert.strictEqual(fs.readFileSync(path.join(rootfs, 'etc', 'hostname'), 'utf8').trim(), 'localhost');
  assert.match(fs.readFileSync(path.join(rootfs, 'etc', 'apt', 'apt.conf.d', '99rscode'), 'utf8'), /APT::Sandbox::User "root"/);
  assert.ok(!fs.existsSync(path.join(rootfs, 'etc', 'apt', 'apt.conf.d', 'docker-clean')));
  for (const d of ['root', 'tmp', 'dev', 'proc', 'sys', 'storage', 'sdcard']) {
    assert.ok(fs.statSync(path.join(rootfs, d)).isDirectory(), d);
  }
  assert.strictEqual(JSON.parse(fs.readFileSync(path.join(C.containerPath(files, 'demo'), 'container.json'), 'utf8')).label, 'Demo');
  assert.ok(stages.includes('download') && stages.includes('verify') && stages.includes('configure'));
  assert.deepStrictEqual(containersDirListing(files), ['demo']);
  assert.deepStrictEqual(C.listInstalled(files).map((c) => c.name), ['demo']);

  // reinstall replaces the previous copy
  fs.writeFileSync(path.join(rootfs, 'leftover'), 'x');
  await C.installContainer(files, entry, { get: async () => mockResponse(archive) });
  assert.ok(!fs.existsSync(path.join(C.rootfsPath(files, 'demo'), 'leftover')));
  assert.deepStrictEqual(containersDirListing(files), ['demo']);
});

test('dangling systemd resolv.conf symlink is replaced', async (t) => {
  if (!canSymlink) return t.skip('symlinks not permitted');
  const files = tmp(t);
  const archive = tgz([
    { name: 'etc/', type: '5' },
    { name: 'etc/resolv.conf', type: '2', link: '../run/systemd/resolve/stub-resolv.conf' },
  ]);
  const entry = {
    name: 'sd', label: 'SD', version: '1', family: 'apt',
    source: { type: 'tar', url: 'https://example.invalid/sd.tar.gz', sha256: sha(archive) },
  };
  await C.installContainer(files, entry, { get: async () => mockResponse(archive) });
  const p = path.join(C.rootfsPath(files, 'sd'), 'etc', 'resolv.conf');
  assert.ok(fs.lstatSync(p).isFile());
  assert.match(fs.readFileSync(p, 'utf8'), /nameserver/);
});

test('sha256 mismatch aborts and leaves nothing behind', async (t) => {
  const files = tmp(t);
  const archive = tgz([{ name: 'f', data: 'x' }]);
  const entry = {
    name: 'bad', label: 'Bad', version: '1', family: 'apk',
    source: { type: 'tar', url: 'https://example.invalid/bad.tar.gz', sha256: '0'.repeat(64) },
  };
  let calls = 0;
  await assert.rejects(
    C.installContainer(files, entry, { get: async () => { calls++; return mockResponse(archive); } }),
    (e) => e.code === 'EHASH',
  );
  assert.strictEqual(calls, 1, 'hash mismatch is not retried');
  assert.deepStrictEqual(containersDirListing(files), []);
});

test('network error is retried once', async (t) => {
  const files = tmp(t);
  const archive = tgz([{ name: 'f', data: 'x' }]);
  const entry = {
    name: 'retry', label: 'Retry', version: '1', family: 'apk',
    source: { type: 'tar', url: 'https://example.invalid/r.tar.gz', sha256: sha(archive) },
  };
  let calls = 0;
  await C.installContainer(files, entry, {
    get: async () => {
      if (++calls === 1) throw new Error('ECONNRESET');
      return mockResponse(archive);
    },
  });
  assert.strictEqual(calls, 2);
  assert.ok(C.isInstalled(files, 'retry'));
});

test('cancelling removes partial files', async (t) => {
  const files = tmp(t);
  const archive = tgz([{ name: 'f', data: 'x' }]);
  const entry = {
    name: 'cancel', label: 'Cancel', version: '1', family: 'apk',
    source: { type: 'tar', url: 'https://example.invalid/c.tar.gz', sha256: sha(archive) },
  };
  const ac = new AbortController();
  await assert.rejects(
    C.installContainer(files, entry, {
      signal: ac.signal,
      get: async () => {
        const r = new Readable({ read() {} });
        r.statusCode = 200;
        r.headers = {};
        r.push(archive.subarray(0, 10));
        setImmediate(() => ac.abort());
        return r;
      },
    }),
  );
  assert.deepStrictEqual(containersDirListing(files), []);
});

test('OCI install: token, redirect drops Authorization, layers applied in order', async (t) => {
  const files = tmp(t);
  const l1 = tgz([
    { name: 'etc/', type: '5' },
    { name: 'etc/pacman.conf', data: '[options]\nHoldPkg = pacman\n\n[core]\n' },
    { name: 'old', data: 'o' },
  ]);
  const l2 = tgz([{ name: '.wh.old', data: '' }, { name: 'new', data: 'n' }]);
  const blobs = {};
  const seen = [];
  const get = async (url, { headers }) => {
    const u = new URL(url);
    seen.push({ host: u.host, auth: headers.Authorization });
    if (u.host === 'auth.docker.io') {
      assert.match(u.search, /scope=repository:ns\/img:pull/);
      return mockResponse(Buffer.from(JSON.stringify({ token: 'TKN' })));
    }
    if (u.host === 'registry.example') {
      assert.strictEqual(headers.Authorization, 'Bearer TKN');
      const digest = u.pathname.split('/').pop();
      return mockResponse(Buffer.alloc(0), 307, { location: `https://cdn.example/${digest}` });
    }
    assert.strictEqual(u.host, 'cdn.example');
    assert.strictEqual(headers.Authorization, undefined);
    return mockResponse(blobs[`${u.pathname.slice(1)}`]);
  };
  const d1 = `sha256:${sha(l1)}`;
  const d2 = `sha256:${sha(l2)}`;
  blobs[d1] = l1;
  blobs[d2] = l2;
  const entry = {
    name: 'oci', label: 'OCI', version: '1', family: 'pacman',
    source: {
      type: 'oci', registry: 'https://registry.example', repository: 'ns/img',
      layers: [{ digest: d1, size: l1.length }, { digest: d2, size: l2.length }],
    },
  };
  let lastTotal = 0;
  await C.installContainer(files, entry, { get, onProgress: (p) => { if (p.stage === 'download') lastTotal = p.total; } });
  const rootfs = C.rootfsPath(files, 'oci');
  assert.ok(!fs.existsSync(path.join(rootfs, 'old')));
  assert.ok(fs.existsSync(path.join(rootfs, 'new')));
  assert.match(fs.readFileSync(path.join(rootfs, 'etc', 'pacman.conf'), 'utf8'), /\[options\]\nDisableSandbox\nHoldPkg/);
  assert.strictEqual(lastTotal, l1.length + l2.length);
  assert.ok(seen.some((s) => s.host === 'cdn.example'));
});

test('catalog is well formed', () => {
  assert.deepStrictEqual(C.CATALOG.map((c) => c.name), ['ubuntu', 'debian', 'alpine', 'archlinux']);
  for (const c of C.CATALOG) {
    assert.ok(C.NAME_RE.test(c.name));
    if (c.source.type === 'tar') assert.match(c.source.sha256, /^[0-9a-f]{64}$/);
    else for (const l of c.source.layers) assert.match(l.digest, /^sha256:[0-9a-f]{64}$/);
  }
});

test('cleanStale removes partial downloads and directories', async (t) => {
  const files = tmp(t);
  const dir = C.containersDir(files);
  fs.mkdirSync(path.join(dir, '.demo.partial-abc', 'rootfs'), { recursive: true });
  fs.mkdirSync(path.join(dir, '.downloads'), { recursive: true });
  fs.mkdirSync(path.join(dir, 'keep', 'rootfs'), { recursive: true });
  await C.cleanStale(files);
  assert.deepStrictEqual(fs.readdirSync(dir), ['keep']);
});
