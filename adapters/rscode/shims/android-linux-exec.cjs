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
const PT_INTERP = 3;
const EM_AARCH64 = 183;

function isGlibcAarch64Elf(file) {
    let fd;
    try {
        if (!loader || !libs || typeof file !== 'string' || !file) return false;
        fd = fs.openSync(file, 'r');
        const header = Buffer.alloc(ELF_HEADER_SIZE);
        if (fs.readSync(fd, header, 0, ELF_HEADER_SIZE, 0) < ELF_HEADER_SIZE) return false;
        if (header[0] !== 0x7f || header[1] !== 0x45 || header[2] !== 0x4c || header[3] !== 0x46) {
            return false;
        }
        // 64-bit, little-endian, AArch64.
        if (header[4] !== 2 || header[5] !== 1 || header.readUInt16LE(18) !== EM_AARCH64) return false;
        const phoff = Number(header.readBigUInt64LE(32));
        const phentsize = header.readUInt16LE(54);
        const phnum = header.readUInt16LE(56);
        if (!phoff || phentsize < 56 || phentsize > 1024 || phnum > 4096) return false;
        const program = Buffer.alloc(phentsize);
        for (let i = 0; i < phnum; i++) {
            if (fs.readSync(fd, program, 0, phentsize, phoff + i * phentsize) < phentsize) return false;
            if (program.readUInt32LE(0) !== PT_INTERP) continue;
            const offset = Number(program.readBigUInt64LE(8));
            const size = Number(program.readBigUInt64LE(32));
            if (size <= 0 || size > 256) return false;
            const interp = Buffer.alloc(size);
            if (fs.readSync(fd, interp, 0, size, offset) < size) return false;
            const text = interp.toString('utf8').split('\0')[0];
            return text.startsWith('/lib/ld-linux-') && text.includes('aarch64');
        }
        return false;
    } catch (_) {
        return false;
    } finally {
        if (fd !== undefined) {
            try { fs.closeSync(fd); } catch (_) {}
        }
    }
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
        if (!isGlibcAarch64Elf(resolved)) return null;
        return {
            file: loader,
            args: ['--library-path', libs, resolved, ...(Array.isArray(args) ? args : [])],
        };
    } catch (_) {
        return null;
    }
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
            return opts === undefined
                ? originalSpawn.call(this, rewritten.file, rewritten.args)
                : originalSpawn.call(this, rewritten.file, rewritten.args, opts);
        }
        return originalSpawn.apply(this, arguments);
    };

    cp.spawnSync = function spawnSync(file, args, options) {
        const normalized = normalizeArgs(args);
        const opts = arguments.length >= 3 ? options : normalized.options;
        const realArgs = normalized.args;
        const rewritten = rewrite(file, realArgs, opts);
        if (rewritten) {
            return opts === undefined
                ? originalSpawnSync.call(this, rewritten.file, rewritten.args)
                : originalSpawnSync.call(this, rewritten.file, rewritten.args, opts);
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
            if (realOptions !== undefined) callArgs.push(realOptions);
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
            return opts === undefined
                ? originalExecFileSync.call(this, rewritten.file, rewritten.args)
                : originalExecFileSync.call(this, rewritten.file, rewritten.args, opts);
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
