// Android shim for @vscode/native-watchdog.
//
// Upstream index.js does `require('./build/Release/watchdog')` at load time,
// and no Android .node build is shipped, so the real module throws on
// require() and takes the extension host loader down with it.
//
// The only caller (extensionHostProcess.ts) uses start(parentPid) to exit if
// the parent process dies while the event loop is blocked; it already polls
// the parent pid every second in JS and catches errors from start(), so a
// no-op start() loses nothing critical. exit() in the real module terminates
// the process immediately; here it deliberately does nothing.
//
// Exports mirror upstream index.js / index.d.ts exactly: start(pid), exit(code).
'use strict';

var hasStarted = false;

exports.start = function (pid) {
	if (typeof pid !== 'number' || Math.round(pid) !== pid) {
		throw new Error('Expected integer pid!');
	}
	if (hasStarted) {
		throw new Error('Can only monitor a single process!');
	}
	hasStarted = true;
};

exports.exit = function (code) {
	// No-op on Android: never terminate the extension host from here.
	void code;
};
