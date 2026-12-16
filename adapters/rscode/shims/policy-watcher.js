// Android shim for @vscode/policy-watcher.
//
// Upstream index.js loads the native binding via `bindings` at require time,
// and no Android build is shipped, so require/import of the package throws.
// (Its only VS Code caller, NativePolicyService, catches that today; this
// shim keeps the same outward result -- no enterprise policies -- without a
// failed native load.)
//
// Exports mirror upstream index.d.ts: createWatcher(productName, policies,
// onDidChange, options?) -> { dispose() }. The first callback is significant:
// NativePolicyService only completes its throttled policy update when
// onDidChange fires, so report an empty update ({}, i.e. no policies set on
// this device) asynchronously, exactly once. No further updates ever fire.
'use strict';

exports.createWatcher = function (productName, policies, onDidChange, options) {
	void productName; void policies; void options;
	if (typeof onDidChange === 'function') {
		queueMicrotask(function () {
			try {
				onDidChange({});
			} catch (err) {
				void err;
			}
		});
	}
	return {
		dispose: function () {}
	};
};
