'use strict';

/*
 * Runs Linux ARM64 glibc executables shipped inside installed extensions.
 *
 * Android forbids execve from app data, but the bundled glibc loader in the
 * APK's native library directory can map and start a glibc PIE from app data
 * (the installed extension's own resources). Node preloads this script into the
 * extension host, so any child_process spawn of such a binary is transparently
 * routed through:
 *
 *   libglibc_ld.so --library-path <glibc lib dir> <original binary> <args>
 *
 * Android's linker64 binaries and everything else are left untouched.
 */

const fs = require('fs');
const path = require('path');
const cp = require('child_process');

const loader = process.env.RSCODE_GLIBC_LOADER;
const libs = process.env.RSCODE_GLIBC_LIBS;

const ELF_HEADER_SIZE = 64;
const PT_LOAD = 1;
const PT_INTERP = 3;
const EM_AARCH64 = 183;

// 'glibc' (dynamic, needs the glibc loader), 'static' (no interpreter: musl or static-pie
// builds such as the Python extension's `pet`), or null (not an AArch64 Linux executable, or
// one Android runs itself: interpreter /system/bin/linker64).
function aarch64ElfKind(file) {
    let fd;
    try {
        if (typeof file !== 'string' || !file) return null;
        fd = fs.openSync(file, 'r');
        const header = Buffer.alloc(ELF_HEADER_SIZE);
        if (fs.readSync(fd, header, 0, ELF_HEADER_SIZE, 0) < ELF_HEADER_SIZE) return null;
        if (header[0] !== 0x7f || header[1] !== 0x45 || header[2] !== 0x4c || header[3] !== 0x46) {
            return null;
        }
        // 64-bit, little-endian, AArch64, an executable or a PIE.
        if (header[4] !== 2 || header[5] !== 1 || header.readUInt16LE(18) !== EM_AARCH64) return null;
        const type = header.readUInt16LE(16);
        if (type !== 2 && type !== 3) return null;
        const phoff = Number(header.readBigUInt64LE(32));
        const phentsize = header.readUInt16LE(54);
        const phnum = header.readUInt16LE(56);
        if (!phoff || phentsize < 56 || phentsize > 1024 || phnum > 4096) return null;
        const program = Buffer.alloc(phentsize);
        let loadable = false;
        for (let i = 0; i < phnum; i++) {
            if (fs.readSync(fd, program, 0, phentsize, phoff + i * phentsize) < phentsize) return null;
            const ptype = program.readUInt32LE(0);
            if (ptype === PT_LOAD) loadable = true;
            if (ptype !== PT_INTERP) continue;
            const offset = Number(program.readBigUInt64LE(8));
            const size = Number(program.readBigUInt64LE(32));
            if (size <= 0 || size > 256) return null;
            const interp = Buffer.alloc(size);
            if (fs.readSync(fd, interp, 0, size, offset) < size) return null;
            const text = interp.toString('utf8').split('\0')[0];
            return text.startsWith('/lib/ld-linux-') && text.includes('aarch64') ? 'glibc' : null;
        }
        // No interpreter: a static executable (a shared library has no entry to run).
        return loadable && (type === 2 || header.readBigUInt64LE(24) !== 0n) ? 'static' : null;
    } catch (_) {
        return null;
    } finally {
        if (fd !== undefined) {
            try { fs.closeSync(fd); } catch (_) {}
        }
    }
}

function isGlibcAarch64Elf(file) {
    return aarch64ElfKind(file) === 'glibc';
}

// The APK's native library directory (beside the glibc loader) is the one app-owned place
// Android lets an app execute from; files there and system binaries run as they are.
const nativeDir = loader ? path.dirname(loader) : null;
const proot = nativeDir ? path.join(nativeDir, 'libproot.so') : null;
const prootLoader = nativeDir ? path.join(nativeDir, 'libproot_loader.so') : null;

// Only app storage and shared storage forbid exec; system paths are left alone. (Overridable
// for tests on a host.)
const noExecRoots = (process.env.RSCODE_NOEXEC_ROOTS || '/data:/storage:/sdcard:/mnt')
    .split(':').filter(Boolean);

function needsProot(resolved) {
    if (!proot || !fs.existsSync(proot) || !fs.existsSync(prootLoader)) return false;
    if (nativeDir && resolved.startsWith(nativeDir + path.sep)) return false;
    return noExecRoots.some((root) => resolved.startsWith(root.replace(/\/$/, '') + '/'));
}

// proot's own temporary directory: beside the Termux request root, as the shim uses it.
function prootTmpDir() {
    const req = process.env.RSCODE_TERMUX_REQ;
    const dir = req ? path.join(path.dirname(req), 'proot-tmp') : null;
    if (dir) {
        try { fs.mkdirSync(dir, { recursive: true }); } catch (_) {}
    }
    return dir;
}

function rewrite(file, args, options) {
    try {
        if (!loader || !libs || typeof file !== 'string' || !file) return null;
        if (options && options.shell) return null;
        let resolved = file;
        if (!path.isAbsolute(resolved)) {
            const cwd = options && options.cwd ? String(options.cwd) : process.cwd();
            resolved = path.resolve(cwd, resolved);
        }
        if (path.resolve(resolved) === path.resolve(loader)) return null;
        const kind = aarch64ElfKind(resolved);
        const rest = Array.isArray(args) ? args : [];
        if (kind === 'glibc') {
            return { file: loader, args: ['--library-path', libs, resolved, ...rest] };
        }
        if (kind === 'static' && needsProot(resolved)) {
            // A static binary has no loader to borrow: the bundled proot's loader maps it from
            // app storage, where execve is refused (EACCES), and runs it on the real root.
            const env = Object.assign({}, (options && options.env) || process.env);
            env.PROOT_LOADER = prootLoader;
            const tmp = prootTmpDir();
            if (tmp) env.PROOT_TMP_DIR = tmp;
            delete env.LD_PRELOAD;
            return { file: proot, args: ['--kill-on-exit', resolved, ...rest], env };
        }
        return null;
    } catch (_) {
        return null;
    }
}

// Options for the rewritten call: the caller's own, with the environment proot needs.
function withEnv(options, rewritten) {
    if (!rewritten.env) return options;
    return Object.assign({}, options || {}, { env: rewritten.env });
}

function normalizeArgs(args) {
    if (Array.isArray(args)) return { args, options: undefined, hadArgs: true };
    if (args === undefined || args === null) return { args: [], options: undefined, hadArgs: false };
    if (typeof args === 'object') return { args: [], options: args, hadArgs: false };
    return { args: [args], options: undefined, hadArgs: true };
}

if (loader && libs && !cp.__rscodeLinuxExecPatched) {
    cp.__rscodeLinuxExecPatched = true;

    const originalSpawn = cp.spawn;
    const originalSpawnSync = cp.spawnSync;
    const originalExecFile = cp.execFile;
    const originalExecFileSync = cp.execFileSync;

    cp.spawn = function spawn(file, args, options) {
        const normalized = normalizeArgs(args);
        const opts = arguments.length >= 3 ? options : normalized.options;
        const realArgs = normalized.args;
        const rewritten = rewrite(file, realArgs, opts);
        if (rewritten) {
            const callOpts = withEnv(opts, rewritten);
            return callOpts === undefined
                ? originalSpawn.call(this, rewritten.file, rewritten.args)
                : originalSpawn.call(this, rewritten.file, rewritten.args, callOpts);
        }
        return originalSpawn.apply(this, arguments);
    };

    cp.spawnSync = function spawnSync(file, args, options) {
        const normalized = normalizeArgs(args);
        const opts = arguments.length >= 3 ? options : normalized.options;
        const realArgs = normalized.args;
        const rewritten = rewrite(file, realArgs, opts);
        if (rewritten) {
            const callOpts = withEnv(opts, rewritten);
            return callOpts === undefined
                ? originalSpawnSync.call(this, rewritten.file, rewritten.args)
                : originalSpawnSync.call(this, rewritten.file, rewritten.args, callOpts);
        }
        return originalSpawnSync.apply(this, arguments);
    };

    cp.execFile = function execFile(file, args, options, callback) {
        let realArgs = args;
        let realOptions = options;
        let realCallback = callback;
        if (typeof args === 'function') {
            realCallback = args;
            realArgs = [];
            realOptions = undefined;
        } else if (args && !Array.isArray(args)) {
            realCallback = typeof options === 'function' ? options : callback;
            realOptions = args;
            realArgs = [];
        } else if (args === undefined || args === null) {
            realArgs = [];
            if (typeof options === 'function') {
                realCallback = options;
                realOptions = undefined;
            }
        } else if (typeof options === 'function') {
            realCallback = options;
            realOptions = undefined;
        }
        const rewritten = rewrite(file, realArgs, typeof realOptions === 'object' ? realOptions : undefined);
        if (rewritten) {
            const callArgs = [rewritten.file, rewritten.args];
            const callOpts = withEnv(realOptions, rewritten);
            if (callOpts !== undefined) callArgs.push(callOpts);
            if (realCallback !== undefined) callArgs.push(realCallback);
            return originalExecFile.apply(this, callArgs);
        }
        return originalExecFile.apply(this, arguments);
    };

    cp.execFileSync = function execFileSync(file, args, options) {
        const normalized = normalizeArgs(args);
        const opts = arguments.length >= 3 ? options : normalized.options;
        const rewritten = rewrite(file, normalized.args, opts);
        if (rewritten) {
            const callOpts = withEnv(opts, rewritten);
            return callOpts === undefined
                ? originalExecFileSync.call(this, rewritten.file, rewritten.args)
                : originalExecFileSync.call(this, rewritten.file, rewritten.args, callOpts);
        }
        return originalExecFileSync.apply(this, arguments);
    };

    try {
        const promisifyCustom = require('util').promisify.custom;
        if (promisifyCustom) {
            Object.defineProperty(cp.execFile, promisifyCustom, {
                value: function execFilePromisified(...callArgs) {
                    return new Promise((resolve, reject) => {
                        cp.execFile(...callArgs, (error, stdout, stderr) => {
                            if (error) {
                                error.stdout = stdout;
                                error.stderr = stderr;
                                reject(error);
                            } else {
                                resolve({ stdout, stderr });
                            }
                        });
                    });
                },
            });
        }
    } catch (_) {}

    try {
        require('module').syncBuiltinESMExports();
    } catch (_) {}
}
