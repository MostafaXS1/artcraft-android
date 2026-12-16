// Android shim for node-pty (installed over node_modules/node-pty/lib/index.js,
// which is the package "main" entry).
//
// Upstream lib/index.js loads lib/unixTerminal.js on non-Windows platforms,
// which loads the native pty .node addon at require time. No Android build is
// shipped (only darwin/linux/win32 prebuilds), so require('node-pty') throws
// and kills anything that imports it (e.g. the terminal pty host).
//
// This shim implements the IPty surface VS Code's terminal expects in pure
// JavaScript on top of child_process.spawn(). When the staged PTY helper
// (libptyrun.so, beside libnode_bin.so in nativeLibraryDir) is present, the
// program runs under a real pseudo-terminal and this shim relays bytes over
// pipes to it, so terminals see a TTY (colours, job control, Ctrl-C, window
// size). Without the helper it falls back to plain pipes (see
// TERMINAL-ANDROID.md for the limits that imposes). stdout and stderr
// are merged into onData as UTF-8 strings, write() forwards to the child's
// stdin, kill() forwards the signal, and the child's close is reported once
// as onExit({ exitCode, signal }).
//
// pid is reported as the child's pid; only when no child could be started at
// all does it fall back to our own pid, because VS Code treats pid 0 as
// "shell not started yet" and would hang waiting for a first data event.
'use strict';

const childProcess = require('child_process');
const fs = require('fs');

// Android ships mksh at /system/bin/sh and has no /bin/bash, which is what
// VS Code's default Linux terminal profile asks for.
function systemShell() {
	return fs.existsSync('/system/bin/sh') ? '/system/bin/sh' : '/bin/sh';
}

// The PTY helper is built into the APK's native library directory beside
// libnode_bin.so, whose path the app exports as RSCODE_NODE_BIN. Returns null
// when it is not staged (pipe fallback).
function findPtyRun() {
	const path = require('path');
	const nodeBin = process.env.RSCODE_NODE_BIN;
	if (typeof nodeBin === 'string' && nodeBin) {
		const candidate = path.join(path.dirname(nodeBin), 'libptyrun.so');
		try {
			fs.accessSync(candidate, fs.constants.X_OK);
			return candidate;
		} catch (e) {}
	}
	const dirs = String(process.env.PATH || '').split(':');
	for (const dir of dirs) {
		if (!dir) {
			continue;
		}
		const candidate = path.join(dir, 'pty-run');
		try {
			fs.accessSync(candidate, fs.constants.X_OK);
			return candidate;
		} catch (e) {}
	}
	return null;
}
const StringDecoder = require('string_decoder').StringDecoder;
const osConstants = (() => {
	try {
		return require('os').constants.signals || {};
	} catch (e) {
		return {};
	}
})();

function pickPositiveInt(values, fallback) {
	for (const value of values) {
		const n = typeof value === 'number' ? value : parseInt(value, 10);
		if (Number.isFinite(n) && n > 0) {
			return Math.floor(n);
		}
	}
	return fallback;
}

function signalExitCode(signal) {
	const num = signal ? osConstants[signal] : undefined;
	return typeof num === 'number' ? 128 + num : 1;
}

class ShimPty {
	constructor(file, args, options, internal) {
		const opts = options || {};
		const noSpawn = !!(internal && internal.noSpawn);

		this._dataListeners = new Set();
		this._exitListeners = new Set();
		this._child = null;
		this._env = null;
		this._paused = false;
		this._exited = false;
		this._exitEmitted = false;
		this._spawnFailed = false;
		this._closeCode = null;
		this._closeSignal = null;
		this._control = null;

		// Environment: an explicit options.env replaces process.env (node-pty
		// semantics), except that a missing PATH is inherited so a bare
		// "sh" can still be resolved. options.name is the $TERM value in
		// node-pty's API.
		let env;
		if (opts.env && typeof opts.env === 'object') {
			env = {};
			for (const key of Object.keys(opts.env)) {
				const value = opts.env[key];
				if (value !== undefined && value !== null) {
					env[key] = String(value);
				}
			}
		} else {
			env = Object.assign({}, process.env);
		}
		if (typeof opts.name === 'string' && opts.name) {
			env.TERM = opts.name;
		}
		if (!env.PATH && process.env.PATH) {
			env.PATH = process.env.PATH;
		}

		this.cols = pickPositiveInt(
			[opts.cols, opts.columns, opts.terminalWidth, env.COLUMNS],
			80
		);
		this.rows = pickPositiveInt(
			[opts.rows, opts.lines, opts.terminalHeight, env.LINES],
			24
		);
		env.COLUMNS = String(this.cols);
		env.LINES = String(this.rows);
		this._env = env;

		this.process = typeof file === 'string' ? file : '';
		this.handleFlowControl = !!opts.handleFlowControl;
		this.pid = typeof process.pid === 'number' ? process.pid : 0;

		const self = this;
		this.onData = function (listener) {
			self._dataListeners.add(listener);
			return {
				dispose: function () {
					self._dataListeners.delete(listener);
				},
			};
		};
		this.onExit = function (listener) {
			self._exitListeners.add(listener);
			return {
				dispose: function () {
					self._exitListeners.delete(listener);
				},
			};
		};

		if (noSpawn) {
			return;
		}
		this._spawn(file, args, opts);
	}

	_spawn(file, args, opts) {
		const argv = Array.isArray(args)
			? args
			: args === undefined || args === null
				? []
				: [args];

		let child;
		try {
			if (typeof file !== 'string' || !file) {
				throw new Error('no executable file given to spawn()');
			}
			// VS Code asks for /bin/bash (or the user's shell), and Android
			// has neither that path nor /bin. Fall back to the system shell
			// so a terminal still opens instead of failing with ENOENT.
			const executable = fs.existsSync(file) ? file : systemShell();
			if (executable !== file) {
				this._announce(
					`[rscode node-pty shim] ${file} is not on this device; using ${executable}`,
				);
			}
			// Run under the PTY helper when staged: it gives the program a
			// real terminal (fd 3 is a control pipe for window resizes).
			const ptyRun = findPtyRun();
			let spawnFile = executable;
			let spawnArgs = argv;
			if (ptyRun) {
				spawnFile = ptyRun;
				spawnArgs = [executable].concat(argv);
				this._env.PTYRUN_CONTROL = '1';
			}
			const spawnOpts = {
				env: this._env,
				stdio: ptyRun
					? ['pipe', 'pipe', 'pipe', 'pipe']
					: ['pipe', 'pipe', 'pipe'],
				detached: false,
				windowsHide: true,
			};
			if (typeof opts.cwd === 'string' && opts.cwd) {
				spawnOpts.cwd = opts.cwd;
			}
			child = childProcess.spawn(spawnFile, spawnArgs, spawnOpts);
			this._control =
				ptyRun && child.stdio && child.stdio[3] ? child.stdio[3] : null;
			if (this._control) {
				this._control.on('error', () => {});
			}
		} catch (err) {
			this._failSoft(err, file);
			return;
		}
		this._child = child;
		if (typeof child.pid === 'number') {
			this.pid = child.pid;
		}

		const stdoutDecoder = new StringDecoder('utf8');
		const stderrDecoder = new StringDecoder('utf8');
		const flushStdout = () => {
			const text = stdoutDecoder.end();
			if (text) {
				this._emitData(text);
			}
		};
		const flushStderr = () => {
			const text = stderrDecoder.end();
			if (text) {
				this._emitData(text);
			}
		};

		if (child.stdout) {
			child.stdout.on('data', (chunk) => {
				const text = stdoutDecoder.write(chunk);
				if (text) {
					this._emitData(text);
				}
			});
			child.stdout.on('end', flushStdout);
			child.stdout.on('error', () => {});
		}
		if (child.stderr) {
			child.stderr.on('data', (chunk) => {
				const text = stderrDecoder.write(chunk);
				if (text) {
					this._emitData(text);
				}
			});
			child.stderr.on('end', flushStderr);
			child.stderr.on('error', () => {});
		}
		if (child.stdin) {
			// EPIPE here just means the shell already exited; never throw.
			child.stdin.on('error', () => {});
		}

		child.on('error', (err) => {
			// Spawn-level failure (ENOENT for the shell/cwd, ...). Output
			// already received stays delivered; _failSoft is idempotent
			// against the 'close' event Node also emits after 'error'.
			flushStdout();
			flushStderr();
			this._failSoft(err, file);
		});
		child.on('exit', (code, signal) => {
			this._exited = true;
			this._closeCode = code;
			this._closeSignal = signal;
		});
		child.on('close', (code, signal) => {
			this._exited = true;
			flushStdout();
			flushStderr();
			if (this._spawnFailed) {
				this._finish(1, null);
				return;
			}
			const exitCode =
				typeof code === 'number' && code >= 0
					? code
					: signal
						? signalExitCode(signal)
						: 1;
			this._finish(exitCode, signal || null);
		});

		if (this._paused) {
			this.pause();
		}
	}

	/** Writes a notice into the terminal output without ending the session. */
	_announce(text) {
		const line = String(text) + '\r\n';
		if (this._exitEmitted) {
			return;
		}
		// Deferred like _failSoft so a listener attached just after spawn()
		// still sees the line.
		setTimeout(() => this._emitData(line), 0);
	}

	_failSoft(err, file) {
		if (this._spawnFailed || this._exitEmitted) {
			return;
		}
		this._spawnFailed = true;
		const message =
			err && err.message ? err.message : String(err || 'unknown error');
		const line =
			'[rscode node-pty shim] failed to spawn "' +
			String(file || '') +
			'": ' +
			message +
			'\r\n';
		// Defer a tick so listeners registered right after spawn() returns
		// still receive the error line and the exit event.
		const emit = () => {
			this._emitData(line);
			this._finish(1, null);
		};
		if (typeof queueMicrotask === 'function') {
			queueMicrotask(emit);
		} else {
			process.nextTick(emit);
		}
	}

	_emitData(text) {
		if (!text) {
			return;
		}
		for (const listener of Array.from(this._dataListeners)) {
			try {
				listener(text);
			} catch (e) {
				// A throwing consumer must not break the terminal stream.
			}
		}
	}

	_finish(exitCode, signal) {
		if (this._exitEmitted) {
			return;
		}
		this._exitEmitted = true;
		this._exited = true;
		const event = { exitCode: exitCode, signal: signal || null };
		for (const listener of Array.from(this._exitListeners)) {
			try {
				listener(event);
			} catch (e) {
				// See _emitData.
			}
		}
	}

	// Minimal EventEmitter-style alias used by some node-pty consumers.
	on(event, listener) {
		if (event === 'data') {
			return this.onData(listener);
		}
		if (event === 'exit') {
			return this.onExit(listener);
		}
		return {
			dispose: function () {},
		};
	}

	write(data) {
		if (data === undefined || data === null || !this._child) {
			return;
		}
		const stdin = this._child.stdin;
		if (!stdin || stdin.destroyed || stdin.writableEnded) {
			return;
		}
		try {
			stdin.write(data);
		} catch (e) {
			// Shell already gone; swallow like the stdin 'error' handler.
		}
	}

	kill(signal) {
		if (!this._child || this._exited) {
			return false;
		}
		try {
			// No signal given: ChildProcess.kill() defaults to SIGTERM.
			return signal === undefined || signal === null
				? this._child.kill()
				: this._child.kill(signal);
		} catch (e) {
			return false;
		}
	}

	pause() {
		this._paused = true;
		try {
			if (this._child && this._child.stdout) {
				this._child.stdout.pause();
			}
			if (this._child && this._child.stderr) {
				this._child.stderr.pause();
			}
		} catch (e) {}
	}

	resume() {
		this._paused = false;
		try {
			if (this._child && this._child.stdout) {
				this._child.stdout.resume();
			}
			if (this._child && this._child.stderr) {
				this._child.stderr.resume();
			}
		} catch (e) {}
	}

	clear() {}

	resize(cols, rows, pixelSize) {
		void pixelSize;
		if (typeof cols === 'number' && Number.isFinite(cols) && cols > 0) {
			this.cols = Math.floor(cols);
		}
		if (typeof rows === 'number' && Number.isFinite(rows) && rows > 0) {
			this.rows = Math.floor(rows);
		}
		// With the PTY helper the new size goes over the control pipe and the
		// pty line discipline sends SIGWINCH to the foreground process group.
		// Without it the child already copied its environment, so COLUMNS/LINES
		// only take effect for shells/programs that re-read them.
		try {
			process.env.COLUMNS = String(this.cols);
			process.env.LINES = String(this.rows);
		} catch (e) {}
		if (this._env) {
			this._env.COLUMNS = String(this.cols);
			this._env.LINES = String(this.rows);
		}
		if (this._control && !this._control.destroyed) {
			try {
				this._control.write(this.cols + ' ' + this.rows + '\n');
			} catch (e) {}
		}
		if (this._child && !this._exited) {
			try {
				this._child.kill('SIGWINCH');
			} catch (e) {}
		}
	}

	setParentWindow(handle) {
		void handle;
		return false;
	}
}

function spawn(file, args, options) {
	return new ShimPty(file, args, options);
}

exports.spawn = spawn;
exports.fork = spawn;
exports.createTerminal = spawn;
exports.open = function (options) {
	// Upstream open() hands back a PTY pair with no process attached yet.
	// Keep that shape (no child, no exit event) so property access is safe.
	return new ShimPty('', [], options || {}, { noSpawn: true });
};
// Upstream exposes the native binding here (null on Windows). An empty object
// keeps property access from throwing on Android.
exports.native = {};
