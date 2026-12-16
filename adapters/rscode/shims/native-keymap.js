// Android shim for native-keymap.
//
// Upstream index.js is require-safe (it lazily loads the native binding and
// swallows failures), but every first access retries the missing .node builds
// and logs the error to the console. On Android there is no X11/Wayland/macOS
// keyboard backend to query: key events reach VS Code through the Android
// view/IME layer instead of the desktop layout service, which is an
// electron-main service that does not run in the extension host anyway.
//
// This shim keeps the exact upstream export surface and reports the same
// empty results the upstream fallback returns, without the failed loads:
// empty key map, no current layout, no layouts/backends, never fires the
// change callback.
'use strict';

exports.getKeyMap = function (backend) {
	void backend;
	return {};
};

exports.getCurrentKeyboardLayout = function (backend) {
	void backend;
	return null;
};

exports.onDidChangeKeyboardLayout = function (callback) {
	void callback;
};

exports.isISOKeyboard = function () {
	return false;
};

exports.getKeyboardBackends = function () {
	return undefined;
};

exports.getKeyboardLayouts = function (backend) {
	void backend;
	return [];
};
