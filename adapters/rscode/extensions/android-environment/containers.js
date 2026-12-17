'use strict';
// Linux container management for RSCode on Android.
// Pure Node (no vscode dependency): catalog, paths, environment file, download,
// hash verification, streaming tar/gzip/OCI-layer extraction, post-install, removal.

const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const zlib = require('zlib');
const crypto = require('crypto');
const { Writable, Transform } = require('stream');
const { pipeline } = require('stream/promises');

// ---------------------------------------------------------------------------
// Catalog
// ---------------------------------------------------------------------------

const REGISTRY = 'https://registry-1.docker.io';

const CATALOG = [
  {
    name: 'ubuntu',
    label: 'Ubuntu 26.04 LTS',
    description: 'ubuntu-base 26.04.1',
    version: '26.04.1',
    family: 'apt',
    hint: 'apt install',
    size: null,
    source: {
      type: 'tar',
      url: 'https://cdimage.ubuntu.com/ubuntu-base/releases/26.04/release/ubuntu-base-26.04.1-base-arm64.tar.gz',
      sha256: '5a1906794ced63a71a8119c3f211ef5f0bbe0a243001b4bbd41fdf80c5b219fd',
      size: null,
    },
  },
  {
    name: 'debian',
    label: 'Debian 13 (trixie)',
    description: 'Docker Hub library/debian',
    version: '13',
    family: 'apt',
    hint: 'apt install',
    size: 30198034,
    source: {
      type: 'oci',
      registry: REGISTRY,
      repository: 'library/debian',
      layers: [
        { digest: 'sha256:48fb00926fe468d83ca04ee6775f36350d17e0f328dfcb03aadb5de0c52ae3f6', size: 30198034 },
      ],
    },
  },
  {
    name: 'alpine',
    label: 'Alpine Linux 3.25',
    description: 'Smallest',
    version: '3.25.1',
    family: 'apk',
    hint: 'apk add',
    size: 4048131,
    source: {
      type: 'tar',
      url: 'https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/aarch64/alpine-minirootfs-3.25.1-aarch64.tar.gz',
      sha256: 'ec3045bc27d4fdb0a6f4405f7f8a71058477832225c03f853f062e949d442964',
      size: 4048131,
    },
  },
  {
    name: 'archlinux',
    label: 'Arch Linux ARM',
    description: 'community image menci/archlinuxarm',
    version: 'latest',
    family: 'pacman',
    hint: 'pacman -S',
    size: 200951576 + 1240545,
    source: {
      type: 'oci',
      registry: REGISTRY,
      repository: 'menci/archlinuxarm',
      layers: [
        { digest: 'sha256:ccc3f7378f0e8e37b5eda3f83b32968509a7ac59ae2223657eafba6bcd62b7ff', size: 200951576 },
        { digest: 'sha256:295d3b9ec01498a1d485c2bfec581b74556b536179510e53e72dfcb611095781', size: 1240545 },
      ],
    },
  },
];

function findCatalog(name) {
  return CATALOG.find((c) => c.name === name) || null;
}

// ---------------------------------------------------------------------------
// Paths and environment file
// ---------------------------------------------------------------------------

const NAME_RE = /^[a-z0-9][a-z0-9_.-]{0,63}$/;

function assertName(name) {
  if (typeof name !== 'string' || !NAME_RE.test(name)) {
    throw new Error(`Invalid container name: ${name}`);
  }
  return name;
}

/** The app's private files dir, or null when not running inside RSCode on Android. */
function getFilesDir(env = process.env) {
  if (env.RSCODE_TERMUX_REQ) return path.dirname(env.RSCODE_TERMUX_REQ);
  if (env.RSCODE_APP_ROOT) return path.dirname(path.dirname(env.RSCODE_APP_ROOT));
  return null;
}

const containersDir = (files) => path.join(files, 'containers');
const containerPath = (files, name) => path.join(containersDir(files), assertName(name));
const rootfsPath = (files, name) => path.join(containerPath(files, name), 'rootfs');
const environmentFile = (files) => path.join(files, 'rscode-environment');
const appDnsFiles = (files) => ({
  resolvConf: path.join(path.dirname(files), 'glib', 'etc', 'resolv.conf'),
  hosts: path.join(path.dirname(files), 'glib', 'etc', 'hosts'),
});

const randomId = () => crypto.randomBytes(4).toString('hex');

function formatEnvironment(env) {
  if (env && env.kind === 'android') return 'android';
  return env && env.kind === 'container' && env.name ? `container ${env.name}` : 'termux';
}

function parseEnvironment(text) {
  const line = String(text || '').split(/\r?\n/)[0].trim();
  if (line === 'android') return { kind: 'android' };
  const m = /^container\s+(\S+)$/.exec(line);
  if (m && NAME_RE.test(m[1])) return { kind: 'container', name: m[1] };
  return { kind: 'termux' };
}

function readEnvironment(files) {
  try {
    return parseEnvironment(fs.readFileSync(environmentFile(files), 'utf8'));
  } catch (_) {
    return { kind: 'termux' };
  }
}

/** Atomically writes the environment file. Returns false when nothing changed. */
function writeEnvironment(files, env) {
  const target = environmentFile(files);
  const text = formatEnvironment(env);
  try {
    if (fs.readFileSync(target, 'utf8') === text) return false;
  } catch (_) { /* missing */ }
  fs.mkdirSync(files, { recursive: true });
  const tmp = path.join(files, `.rscode-environment.${randomId()}.tmp`);
  fs.writeFileSync(tmp, text);
  try {
    fs.renameSync(tmp, target);
  } catch (e) {
    try { fs.unlinkSync(tmp); } catch (_) { /* ignore */ }
    throw e;
  }
  return true;
}

// ---------------------------------------------------------------------------
// Filesystem helpers (never follow symlinks)
// ---------------------------------------------------------------------------

function lstatOrNull(p) {
  try {
    return fs.lstatSync(p);
  } catch (e) {
    if (e.code === 'ENOENT' || e.code === 'ENOTDIR') return null;
    throw e;
  }
}

function tryChmod(p, mode) {
  try { fs.chmodSync(p, mode); } catch (_) { /* ignore */ }
}

function unlinkForced(p) {
  try {
    fs.unlinkSync(p);
  } catch (e) {
    if (e.code === 'ENOENT') return;
    tryChmod(p, 0o666);
    fs.unlinkSync(p);
  }
}

function removeTreeSync(p) {
  const st = lstatOrNull(p);
  if (!st) return;
  if (st.isDirectory()) {
    tryChmod(p, 0o700);
    for (const n of fs.readdirSync(p)) removeTreeSync(path.join(p, n));
    fs.rmdirSync(p);
  } else {
    unlinkForced(p);
  }
}

/** Async recursive delete; chmods directories u+rwx first so read-only dirs never block it. */
async function removeTree(p) {
  const fsp = fs.promises;
  let st;
  try {
    st = await fsp.lstat(p);
  } catch (e) {
    if (e.code === 'ENOENT') return;
    throw e;
  }
  if (st.isDirectory()) {
    try { await fsp.chmod(p, 0o700); } catch (_) { /* ignore */ }
    for (const n of await fsp.readdir(p)) await removeTree(path.join(p, n));
    await fsp.rmdir(p);
  } else {
    try {
      await fsp.unlink(p);
    } catch (e) {
      if (e.code === 'ENOENT') return;
      try { await fsp.chmod(p, 0o666); } catch (_) { /* ignore */ }
      await fsp.unlink(p);
    }
  }
}

/** Total size in bytes, or null if it takes longer than the time budget. */
async function dirSize(p, budgetMs = 2000) {
  const fsp = fs.promises;
  const deadline = Date.now() + budgetMs;
  let total = 0;
  const stack = [p];
  while (stack.length) {
    if (Date.now() > deadline) return null;
    const cur = stack.pop();
    let st;
    try { st = await fsp.lstat(cur); } catch (_) { continue; }
    if (st.isDirectory()) {
      let names = [];
      try { names = await fsp.readdir(cur); } catch (_) { /* ignore */ }
      for (const n of names) stack.push(path.join(cur, n));
    } else {
      total += st.size;
    }
  }
  return total;
}

/**
 * Splits an archive path into safe components relative to the rootfs.
 * Absolute paths are made relative; returns null when `..` would escape.
 */
function normalizeEntryPath(name) {
  const out = [];
  for (const part of String(name).split('/')) {
    if (part === '' || part === '.') continue;
    if (part === '..') {
      if (!out.length) return null;
      out.pop();
      continue;
    }
    if (part.indexOf('\0') >= 0) return null;
    if (path.sep === '\\' && /[\\:]/.test(part)) return null;
    out.push(part);
  }
  return out;
}

/**
 * Walks `comps` below `root` without ever following a symlink.
 * create=true makes missing directories. Returns {path}, {missing:true} or {unsafe:true}.
 */
function walk(root, comps, create, onCreate) {
  let cur = root;
  for (const c of comps) {
    cur = path.join(cur, c);
    const st = lstatOrNull(cur);
    if (!st) {
      if (!create) return { missing: true };
      fs.mkdirSync(cur);
      tryChmod(cur, 0o700);
      if (onCreate) onCreate(cur);
      continue;
    }
    if (st.isSymbolicLink() || !st.isDirectory()) return { unsafe: true };
  }
  return { path: cur };
}

// ---------------------------------------------------------------------------
// Tar extraction
// ---------------------------------------------------------------------------

const BLOCK = 512;
const MAX_META = 1 << 20;

function cstr(buf, start, len) {
  const stop = start + len;
  let end = start;
  while (end < stop && buf[end] !== 0) end++;
  return buf.toString('utf8', start, end);
}

function parseOctal(buf, start, len) {
  const s = cstr(buf, start, len).trim();
  if (!s) return 0;
  const n = parseInt(s, 8);
  if (Number.isNaN(n)) throw new Error('Invalid tar header');
  return n;
}

function parseNumeric(buf, start, len) {
  if (buf[start] & 0x80) {
    if (buf[start] & 0x40) return 0; // negative: not meaningful here
    let v = buf[start] & 0x3f;
    for (let i = 1; i < len; i++) v = v * 256 + buf[start + i];
    return v;
  }
  return parseOctal(buf, start, len);
}

function parsePax(buf) {
  const out = {};
  let pos = 0;
  while (pos < buf.length) {
    const sp = buf.indexOf(0x20, pos);
    if (sp < 0) break;
    const len = parseInt(buf.toString('latin1', pos, sp), 10);
    if (!(len > 0) || pos + len > buf.length) break;
    const rec = buf.toString('utf8', sp + 1, pos + len - 1);
    const eq = rec.indexOf('=');
    if (eq > 0) out[rec.slice(0, eq)] = rec.slice(eq + 1);
    pos += len;
  }
  return out;
}

/** Shared extraction state; one per rootfs, reused across OCI layers. */
function createContext(root, opts = {}) {
  fs.mkdirSync(root, { recursive: true });
  const ctx = {
    root,
    link: opts.link || fs.linkSync,
    onProgress: opts.onProgress || null,
    files: 0,
    skipped: 0,
    warnings: [],
    dirModes: new Map(),
    pendingLinks: [],
    warn(msg) {
      ctx.skipped++;
      if (ctx.warnings.length < 20) ctx.warnings.push(msg);
    },
    ensureParents(comps) {
      const r = walk(root, comps, true, (p) => ctx.dirModes.set(p, { mode: 0o755, mtime: null }));
      return r.path || null;
    },
  };
  return ctx;
}

class TarExtractor {
  constructor(ctx, layer) {
    this.ctx = ctx;
    this.layer = layer; // { oci, written:Set }
    this.state = 'header';
    this.hbuf = Buffer.alloc(BLOCK);
    this.hlen = 0;
    this.remaining = 0;
    this.pad = 0;
    this.sink = null;
    this.onEnd = null;
    this.cur = null;
    this.longName = null;
    this.longLink = null;
    this.pax = {};
  }

  abort() {
    if (this.cur) {
      try { fs.closeSync(this.cur.fd); } catch (_) { /* ignore */ }
      this.cur = null;
    }
  }

  end() {
    if (this.state === 'data' || this.hlen > 0) {
      throw new Error('Unexpected end of archive');
    }
  }

  push(buf) {
    let off = 0;
    while (off < buf.length) {
      if (this.state === 'header') {
        const n = Math.min(BLOCK - this.hlen, buf.length - off);
        buf.copy(this.hbuf, this.hlen, off, off + n);
        this.hlen += n;
        off += n;
        if (this.hlen === BLOCK) {
          this.hlen = 0;
          this.onHeader(this.hbuf);
        }
      } else if (this.state === 'data') {
        const n = Math.min(this.remaining, buf.length - off);
        if (n > 0 && this.sink) this.sink(buf.subarray(off, off + n));
        this.remaining -= n;
        off += n;
        if (this.remaining === 0) this.finishData();
      } else {
        const n = Math.min(this.pad, buf.length - off);
        this.pad -= n;
        off += n;
        if (this.pad === 0) this.state = 'header';
      }
    }
  }

  finishData() {
    const done = this.onEnd;
    this.sink = null;
    this.onEnd = null;
    if (done) done();
    this.state = this.pad > 0 ? 'pad' : 'header';
  }

  onHeader(h) {
    let zero = true;
    for (let i = 0; i < BLOCK; i++) {
      if (h[i] !== 0) { zero = false; break; }
    }
    if (zero) return;

    let sum = 0;
    for (let i = 0; i < BLOCK; i++) sum += i >= 148 && i < 156 ? 0x20 : h[i];
    if (sum !== parseOctal(h, 148, 8)) throw new Error('Invalid tar header (checksum mismatch)');

    const type = h[156];
    let size = parseNumeric(h, 124, 12);
    const mode = parseNumeric(h, 100, 8);
    const mtime = parseNumeric(h, 136, 12);
    let name = cstr(h, 0, 100);
    const linkname = cstr(h, 157, 100);
    if (h.toString('latin1', 257, 263) === 'ustar\0') {
      const prefix = cstr(h, 345, 155);
      if (prefix) name = `${prefix}/${name}`;
    }

    const chr = type === 0 ? '0' : String.fromCharCode(type);

    if (chr === 'L' || chr === 'K' || chr === 'x' || chr === 'g') {
      if (size > MAX_META) throw new Error('Invalid tar header (metadata too large)');
      const parts = [];
      this.sink = (c) => parts.push(Buffer.from(c));
      this.onEnd = () => {
        const data = Buffer.concat(parts);
        if (chr === 'L') this.longName = cstr(data, 0, data.length);
        else if (chr === 'K') this.longLink = cstr(data, 0, data.length);
        else if (chr === 'x') Object.assign(this.pax, parsePax(data));
        // 'g' (global PAX) is ignored
      };
      this.beginData(size);
      return;
    }

    if (this.longName !== null) name = this.longName;
    else if (this.pax.path !== undefined) name = this.pax.path;
    let link = linkname;
    if (this.longLink !== null) link = this.longLink;
    else if (this.pax.linkpath !== undefined) link = this.pax.linkpath;
    if (this.pax.size !== undefined && /^\d+$/.test(this.pax.size)) size = parseInt(this.pax.size, 10);
    this.longName = null;
    this.longLink = null;
    this.pax = {};

    const ctx = this.ctx;
    ctx.files++;
    if (ctx.onProgress && ctx.files % 200 === 0) ctx.onProgress(ctx.files);

    let kind = null;
    if (chr === '0' || chr === '7') kind = name.endsWith('/') ? 'dir' : 'file';
    else if (chr === '5') kind = 'dir';
    else if (chr === '2') kind = 'symlink';
    else if (chr === '1') kind = 'hardlink';
    // '3','4','6' and anything else: skipped silently

    if (kind && !this.layerSpecial(kind, name)) {
      const comps = normalizeEntryPath(name);
      if (comps === null) {
        ctx.warn(`Skipped unsafe path: ${name}`);
      } else if (comps.length === 0) {
        // the root itself: nothing to do
      } else {
        const mtimeDate = mtime ? new Date(mtime * 1000) : null;
        if (kind === 'file') this.startFile(comps, mode, mtimeDate);
        else if (kind === 'dir') this.doDir(comps, mode, mtimeDate);
        else if (kind === 'symlink') this.doSymlink(comps, link);
        else this.doHardlink(comps, link, mode);
      }
    }
    this.beginData(size);
  }

  beginData(size) {
    this.remaining = size;
    this.pad = (BLOCK - (size % BLOCK)) % BLOCK;
    if (size === 0) {
      this.finishData();
    } else {
      this.state = 'data';
    }
  }

  /** OCI whiteouts. Returns true when the entry was consumed as a whiteout. */
  layerSpecial(kind, name) {
    if (!this.layer.oci) return false;
    const comps = normalizeEntryPath(name);
    if (!comps || !comps.length) return false;
    const base = comps[comps.length - 1];
    if (!base.startsWith('.wh.')) return false;
    const parentComps = comps.slice(0, -1);
    const parent = walk(this.ctx.root, parentComps, false);
    if (base === '.wh..wh..opq') {
      if (parent.path) {
        const prefix = parentComps.length ? `${parentComps.join('/')}/` : '';
        for (const n of fs.readdirSync(parent.path)) {
          if (!this.layer.written.has(prefix + n)) removeTreeSync(path.join(parent.path, n));
        }
      }
    } else if (base.startsWith('.wh..wh.')) {
      // other aufs/overlay bookkeeping entries: ignore
    } else if (parent.path) {
      removeTreeSync(path.join(parent.path, base.slice(4)));
    }
    return true;
  }

  noteWritten(comps) {
    for (let i = 1; i <= comps.length; i++) this.layer.written.add(comps.slice(0, i).join('/'));
  }

  startFile(comps, mode, mtime) {
    const ctx = this.ctx;
    const parent = ctx.ensureParents(comps.slice(0, -1));
    if (parent === null) {
      ctx.warn(`Skipped entry below a symlink: ${comps.join('/')}`);
      return;
    }
    const target = path.join(parent, comps[comps.length - 1]);
    if (lstatOrNull(target)) removeTreeSync(target);
    const fd = fs.openSync(target, 'wx', 0o600);
    this.cur = { fd, target, mode: (mode & 0o777) | 0o600, mtime };
    this.noteWritten(comps);
    this.sink = (chunk) => {
      let o = 0;
      while (o < chunk.length) o += fs.writeSync(fd, chunk, o, chunk.length - o);
    };
    this.onEnd = () => {
      const c = this.cur;
      this.cur = null;
      fs.closeSync(c.fd);
      fs.chmodSync(c.target, c.mode);
      if (c.mtime) {
        try { fs.utimesSync(c.target, c.mtime, c.mtime); } catch (_) { /* ignore */ }
      }
    };
  }

  doDir(comps, mode, mtime) {
    const ctx = this.ctx;
    const parent = ctx.ensureParents(comps.slice(0, -1));
    if (parent === null) {
      ctx.warn(`Skipped entry below a symlink: ${comps.join('/')}`);
      return;
    }
    const target = path.join(parent, comps[comps.length - 1]);
    const st = lstatOrNull(target);
    if (st && !st.isDirectory()) removeTreeSync(target);
    if (!st || !st.isDirectory()) fs.mkdirSync(target);
    tryChmod(target, 0o700);
    ctx.dirModes.set(target, { mode: ((mode & 0o777) | 0o700), mtime });
    this.noteWritten(comps);
  }

  doSymlink(comps, linkTarget) {
    const ctx = this.ctx;
    const parent = ctx.ensureParents(comps.slice(0, -1));
    if (parent === null) {
      ctx.warn(`Skipped entry below a symlink: ${comps.join('/')}`);
      return;
    }
    const target = path.join(parent, comps[comps.length - 1]);
    if (lstatOrNull(target)) removeTreeSync(target);
    fs.symlinkSync(linkTarget, target);
    this.noteWritten(comps);
  }

  doHardlink(comps, linkName, mode) {
    const ctx = this.ctx;
    const targetComps = normalizeEntryPath(linkName);
    if (!targetComps || !targetComps.length) {
      ctx.warn(`Skipped unsafe hardlink target: ${linkName}`);
      return;
    }
    const res = makeHardlink(ctx, comps, targetComps);
    if (res === 'pending') ctx.pendingLinks.push({ comps, targetComps });
    this.noteWritten(comps);
  }
}

/** Returns 'done', 'pending' (target missing) or 'skipped'. */
function makeHardlink(ctx, comps, targetComps, final) {
  const src = walk(ctx.root, targetComps.slice(0, -1), false);
  if (src.unsafe) {
    ctx.warn(`Skipped hardlink through a symlink: ${comps.join('/')}`);
    return 'skipped';
  }
  const srcPath = src.path ? path.join(src.path, targetComps[targetComps.length - 1]) : null;
  const srcStat = srcPath ? lstatOrNull(srcPath) : null;
  if (!srcStat) {
    if (final) {
      ctx.warn(`Hardlink target missing: ${targetComps.join('/')}`);
      return 'skipped';
    }
    return 'pending';
  }
  if (srcStat.isDirectory()) {
    ctx.warn(`Hardlink to a directory: ${comps.join('/')}`);
    return 'skipped';
  }
  const parent = ctx.ensureParents(comps.slice(0, -1));
  if (parent === null) {
    ctx.warn(`Skipped entry below a symlink: ${comps.join('/')}`);
    return 'skipped';
  }
  const dest = path.join(parent, comps[comps.length - 1]);
  if (lstatOrNull(dest)) removeTreeSync(dest);
  try {
    ctx.link(srcPath, dest);
  } catch (_) {
    if (srcStat.isSymbolicLink()) {
      fs.symlinkSync(fs.readlinkSync(srcPath), dest);
    } else {
      fs.copyFileSync(srcPath, dest);
      tryChmod(dest, (srcStat.mode & 0o777) | 0o600);
    }
  }
  return 'done';
}

/** Applies pending hardlinks and final directory modes. Returns {files, skipped, warnings}. */
function finishContext(ctx) {
  for (const l of ctx.pendingLinks) makeHardlink(ctx, l.comps, l.targetComps, true);
  ctx.pendingLinks = [];
  const dirs = [...ctx.dirModes.entries()].sort(
    (a, b) => b[0].split(path.sep).length - a[0].split(path.sep).length,
  );
  for (const [p, info] of dirs) {
    const st = lstatOrNull(p);
    if (!st || !st.isDirectory()) continue;
    tryChmod(p, (info.mode & 0o777) | 0o700);
    if (info.mtime) {
      try { fs.utimesSync(p, info.mtime, info.mtime); } catch (_) { /* ignore */ }
    }
  }
  ctx.dirModes.clear();
  return { files: ctx.files, skipped: ctx.skipped, warnings: ctx.warnings.slice() };
}

/** Extracts a gzipped tar stream into ctx.root. `oci` enables whiteout handling. */
async function extractStream(ctx, readable, opts = {}) {
  const layer = { oci: !!opts.oci, written: new Set() };
  const ex = new TarExtractor(ctx, layer);
  const sink = new Writable({
    write(chunk, _enc, cb) {
      try { ex.push(chunk); cb(); } catch (e) { cb(e); }
    },
    final(cb) {
      try { ex.end(); cb(); } catch (e) { cb(e); }
    },
    destroy(err, cb) {
      ex.abort();
      cb(err);
    },
  });
  await pipeline(readable, zlib.createGunzip(), sink, { signal: opts.signal });
}

function extractFile(ctx, file, opts) {
  return extractStream(ctx, fs.createReadStream(file), opts);
}

// ---------------------------------------------------------------------------
// Download
// ---------------------------------------------------------------------------

class HttpError extends Error {
  constructor(status, url) {
    super(`HTTP ${status} for ${new URL(url).host}`);
    this.status = status;
    this.noRetry = status >= 400 && status < 500 && status !== 408 && status !== 429;
  }
}

/** Default HTTP getter: resolves with the IncomingMessage (redirects handled by the caller). */
function defaultGet(url, { headers, signal } = {}) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const lib = u.protocol === 'http:' ? http : https;
    const req = lib.get(
      u,
      { headers: { 'User-Agent': 'rscode-android', ...(headers || {}) }, signal, timeout: 30000 },
      (res) => {
        res.setTimeout(60000, () => res.destroy(new Error('Download stalled')));
        resolve(res);
      },
    );
    req.on('timeout', () => req.destroy(new Error('Connection timed out')));
    req.on('error', reject);
  });
}

/** GET following up to 5 redirects; drops Authorization when the host changes. */
async function openUrl(get, url, headers, signal) {
  const hdrs = { ...(headers || {}) };
  let current = url;
  for (let i = 0; i <= 5; i++) {
    const res = await get(current, { headers: hdrs, signal });
    const s = res.statusCode;
    if ([301, 302, 303, 307, 308].includes(s) && res.headers && res.headers.location) {
      res.resume();
      const next = new URL(res.headers.location, current);
      if (next.host !== new URL(current).host) {
        delete hdrs.Authorization;
        delete hdrs.authorization;
      }
      current = next.href;
      continue;
    }
    if (s !== 200) {
      res.resume();
      throw new HttpError(s, current);
    }
    return res;
  }
  throw new Error('Too many redirects');
}

async function readAll(res, limit = 1 << 20) {
  const parts = [];
  let n = 0;
  for await (const c of res) {
    n += c.length;
    if (n > limit) throw new Error('Response too large');
    parts.push(c);
  }
  return Buffer.concat(parts).toString('utf8');
}

async function fetchOciToken(get, repository, signal) {
  const url = `https://auth.docker.io/token?service=registry.docker.io&scope=repository:${repository}:pull`;
  const res = await openUrl(get, url, {}, signal);
  const j = JSON.parse(await readAll(res));
  const token = j.token || j.access_token;
  if (!token) throw new Error('Registry did not return a token');
  return token;
}

function safeUnlink(p) {
  try { fs.unlinkSync(p); } catch (_) { /* ignore */ }
}

/**
 * Streams `url` to `dest`, hashing while streaming. Verifies sha256 (hex) when given.
 * `headers` may be an object or an async function. Retries once on network errors.
 * On any failure the partial file is deleted.
 */
async function downloadFile(opts) {
  const { get = defaultGet, url, dest, sha256, headers, signal, onProgress } = opts;
  const attempt = async () => {
    const hdrs = typeof headers === 'function' ? await headers() : headers || {};
    const res = await openUrl(get, url, hdrs, signal);
    const total = Number(res.headers && res.headers['content-length']) || 0;
    const hash = crypto.createHash('sha256');
    let received = 0;
    const meter = new Transform({
      transform(chunk, _enc, cb) {
        hash.update(chunk);
        received += chunk.length;
        if (onProgress) onProgress(received, total);
        cb(null, chunk);
      },
    });
    try {
      await pipeline(res, meter, fs.createWriteStream(dest), { signal });
    } catch (e) {
      res.destroy();
      throw e;
    }
    if (total && received !== total) throw new Error('Download incomplete');
    const digest = hash.digest('hex');
    if (sha256 && digest !== String(sha256).toLowerCase()) {
      const e = new Error('Downloaded file does not match its expected checksum');
      e.code = 'EHASH';
      e.noRetry = true;
      throw e;
    }
    return { size: received, sha256: digest };
  };
  for (let n = 0; ; n++) {
    try {
      return await attempt();
    } catch (e) {
      safeUnlink(dest);
      if ((signal && signal.aborted) || e.noRetry || n >= 1) throw e;
    }
  }
}

// ---------------------------------------------------------------------------
// Post-install configuration
// ---------------------------------------------------------------------------

function rootFile(rootfs, rel, create) {
  const comps = normalizeEntryPath(rel);
  if (!comps || !comps.length) return null;
  const r = walk(rootfs, comps.slice(0, -1), create, (p) => tryChmod(p, 0o755));
  return r.path ? path.join(r.path, comps[comps.length - 1]) : null;
}

function writeInRoot(rootfs, rel, data, mode = 0o644) {
  const p = rootFile(rootfs, rel, true);
  if (!p) return false;
  if (lstatOrNull(p)) removeTreeSync(p);
  fs.writeFileSync(p, data, { mode: 0o600 });
  tryChmod(p, mode);
  return true;
}

function ensureDirInRoot(rootfs, rel, mode) {
  const p = rootFile(rootfs, rel, true);
  if (!p) return;
  const st = lstatOrNull(p);
  if (st && !st.isDirectory()) removeTreeSync(p);
  if (!st || !st.isDirectory()) fs.mkdirSync(p);
  tryChmod(p, mode);
}

function readRegularInRoot(rootfs, rel) {
  const p = rootFile(rootfs, rel, false);
  if (!p) return null;
  const st = lstatOrNull(p);
  if (!st || !st.isFile()) return null;
  return fs.readFileSync(p, 'utf8');
}

const DEFAULT_RESOLV = 'nameserver 8.8.8.8\nnameserver 1.1.1.1\n';
const DEFAULT_HOSTS = '127.0.0.1 localhost\n::1 localhost ip6-localhost ip6-loopback\n';

function readIfExists(file, fallback) {
  try {
    if (file) return fs.readFileSync(file, 'utf8');
  } catch (_) { /* fall through */ }
  return fallback;
}

function postInstall(rootfs, entry, opts = {}) {
  writeInRoot(rootfs, 'etc/resolv.conf', readIfExists(opts.resolvConf, DEFAULT_RESOLV));
  writeInRoot(rootfs, 'etc/hosts', readIfExists(opts.hosts, DEFAULT_HOSTS));
  writeInRoot(rootfs, 'etc/hostname', 'localhost\n');

  if (entry.family === 'apt') {
    writeInRoot(rootfs, 'etc/apt/apt.conf.d/99rscode', 'APT::Sandbox::User "root";\n');
    const clean = rootFile(rootfs, 'etc/apt/apt.conf.d/docker-clean', false);
    if (clean && lstatOrNull(clean)) removeTreeSync(clean);
  }

  if (entry.family === 'pacman') {
    const conf = readRegularInRoot(rootfs, 'etc/pacman.conf');
    if (conf !== null && !/^\s*DisableSandbox\b/m.test(conf)) {
      const next = conf.replace(/^\[options\][ \t]*(\r?\n|$)/m, (m, nl) => `[options]${nl || '\n'}DisableSandbox${nl || '\n'}`);
      if (next !== conf) writeInRoot(rootfs, 'etc/pacman.conf', next);
    }
  }

  ensureDirInRoot(rootfs, 'root', 0o700);
  ensureDirInRoot(rootfs, 'tmp', 0o777);
  for (const d of ['dev', 'proc', 'sys', 'storage', 'sdcard']) ensureDirInRoot(rootfs, d, 0o755);
}

// ---------------------------------------------------------------------------
// Install / list / remove
// ---------------------------------------------------------------------------

function listInstalled(files) {
  const dir = containersDir(files);
  let names = [];
  try { names = fs.readdirSync(dir); } catch (_) { return []; }
  const out = [];
  for (const n of names.sort()) {
    if (!NAME_RE.test(n)) continue;
    const base = path.join(dir, n);
    const st = lstatOrNull(path.join(base, 'rootfs'));
    if (!st || !st.isDirectory()) continue;
    let meta = {};
    try { meta = JSON.parse(fs.readFileSync(path.join(base, 'container.json'), 'utf8')); } catch (_) { /* ignore */ }
    const cat = findCatalog(n);
    out.push({
      name: n,
      label: meta.label || (cat && cat.label) || n,
      version: meta.version || (cat && cat.version) || '',
      source: meta.source || '',
      installedAt: meta.installedAt || '',
    });
  }
  return out;
}

function isInstalled(files, name) {
  if (!NAME_RE.test(name || '')) return false;
  const st = lstatOrNull(rootfsPath(files, name));
  return !!(st && st.isDirectory());
}

/** Removes leftovers of interrupted installs/removals. Safe to call without awaiting. */
async function cleanStale(files) {
  const dir = containersDir(files);
  let names = [];
  try { names = await fs.promises.readdir(dir); } catch (_) { return; }
  for (const n of names) {
    if (n === '.downloads' || /^\..+\.(partial|old|removing)-/.test(n)) {
      try { await removeTree(path.join(dir, n)); } catch (_) { /* ignore */ }
    }
  }
}

function sourceDescription(entry) {
  const s = entry.source;
  return s.type === 'oci' ? `docker.io/${s.repository}` : s.url;
}

function planArtifacts(entry) {
  const s = entry.source;
  if (s.type === 'tar') {
    return [{ url: s.url, sha256: s.sha256, size: s.size || null, oci: false, headers: null }];
  }
  return s.layers.map((l) => ({
    url: `${s.registry}/v2/${s.repository}/blobs/${l.digest}`,
    sha256: l.digest.replace(/^sha256:/, ''),
    size: l.size || null,
    oci: true,
    repository: s.repository,
  }));
}

/**
 * Downloads, verifies, unpacks and configures a container, then renames it into place.
 * onProgress receives {stage:'download', received, total} | {stage:'verify'} |
 * {stage:'unpack', files} | {stage:'configure'}.
 */
async function installContainer(files, entry, opts = {}) {
  const get = opts.get || defaultGet;
  const signal = opts.signal;
  const emit = opts.onProgress || (() => {});
  assertName(entry.name);

  const cdir = containersDir(files);
  const dlDir = path.join(cdir, '.downloads');
  fs.mkdirSync(dlDir, { recursive: true });
  const partial = path.join(cdir, `.${entry.name}.partial-${randomId()}`);
  const rootfs = path.join(partial, 'rootfs');
  const downloads = [];
  let aside = null;

  try {
    fs.mkdirSync(rootfs, { recursive: true });
    const ctx = createContext(rootfs, { link: opts.link, onProgress: (n) => emit({ stage: 'unpack', files: n }) });
    const artifacts = planArtifacts(entry);
    const allKnown = artifacts.every((a) => a.size);
    const declaredTotal = artifacts.reduce((n, a) => n + (a.size || 0), 0);
    let done = 0;

    for (let i = 0; i < artifacts.length; i++) {
      const a = artifacts[i];
      const dest = path.join(dlDir, `${entry.name}-${randomId()}-${i}.tar.gz`);
      downloads.push(dest);
      const headers = a.oci
        ? async () => ({ Authorization: `Bearer ${await fetchOciToken(get, a.repository, signal)}` })
        : undefined;
      const base = done;
      const result = await downloadFile({
        get,
        url: a.url,
        dest,
        sha256: a.sha256,
        headers,
        signal,
        onProgress: (received, cl) => {
          emit({
            stage: 'download',
            received: base + received,
            total: allKnown ? declaredTotal : cl ? base + cl : null,
          });
        },
      });
      done += result.size;
      emit({ stage: 'verify' });
      emit({ stage: 'unpack', files: ctx.files });
      await extractFile(ctx, dest, { oci: a.oci, signal });
      safeUnlink(dest);
    }

    emit({ stage: 'configure' });
    const stats = finishContext(ctx);
    postInstall(rootfs, entry, opts.dns || {});
    const meta = {
      name: entry.name,
      label: entry.label,
      version: entry.version,
      source: sourceDescription(entry),
      installedAt: new Date().toISOString(),
    };
    fs.writeFileSync(path.join(partial, 'container.json'), `${JSON.stringify(meta, null, 2)}\n`);

    const finalDir = containerPath(files, entry.name);
    if (lstatOrNull(finalDir)) {
      aside = path.join(cdir, `.${entry.name}.old-${randomId()}`);
      fs.renameSync(finalDir, aside);
    }
    try {
      fs.renameSync(partial, finalDir);
    } catch (e) {
      if (aside) {
        try { fs.renameSync(aside, finalDir); aside = null; } catch (_) { /* ignore */ }
      }
      throw e;
    }
    if (aside) {
      try { await removeTree(aside); } catch (_) { /* cleaned on next start */ }
    }
    return { ...meta, files: stats.files, skipped: stats.skipped, warnings: stats.warnings };
  } catch (e) {
    for (const d of downloads) safeUnlink(d);
    try { await removeTree(partial); } catch (_) { /* ignore */ }
    throw e;
  } finally {
    try { fs.rmdirSync(dlDir); } catch (_) { /* not empty or gone */ }
  }
}

/** Removes a container. Renames it away first so it disappears at once, then deletes. */
async function remove(files, name) {
  const dir = containerPath(files, name);
  if (!lstatOrNull(dir)) return false;
  const gone = path.join(containersDir(files), `.${name}.removing-${randomId()}`);
  fs.renameSync(dir, gone);
  await removeTree(gone);
  return true;
}

module.exports = {
  CATALOG,
  findCatalog,
  NAME_RE,
  getFilesDir,
  containersDir,
  containerPath,
  rootfsPath,
  environmentFile,
  appDnsFiles,
  formatEnvironment,
  parseEnvironment,
  readEnvironment,
  writeEnvironment,
  normalizeEntryPath,
  createContext,
  finishContext,
  extractStream,
  extractFile,
  downloadFile,
  fetchOciToken,
  HttpError,
  postInstall,
  listInstalled,
  isInstalled,
  cleanStale,
  installContainer,
  remove,
  removeTree,
  removeTreeSync,
  dirSize,
};
