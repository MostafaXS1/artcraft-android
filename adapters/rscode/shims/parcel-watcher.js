// Android shim for @parcel/watcher.
//
// Upstream index.js loads a native binding at require time
// (@parcel/watcher-<platform>-<arch>, then ./build/Release/watcher.node) and
// throws "No prebuild or local build found" when none matches. No Android
// prebuild is shipped, so require('@parcel/watcher') aborts the importer
// (VS Code's parcelWatcher.ts statically imports it).
//
// Exports mirror upstream index.js / index.d.ts. Semantics are deliberately
// inert: subscribe() resolves with a subscription that never reports events,
// getEventsSince() always reports no changes, and writeSnapshot() resolves
// with the snapshot path without touching the file system. VS Code's watcher
// then stays loaded and ready but idle; on-disk changes made outside the app
// simply will not be noticed through this backend.
'use strict';

exports.writeSnapshot = async function (dir, snapshot, opts) {
	void dir; void opts;
	return snapshot;
};

exports.getEventsSince = async function (dir, snapshot, opts) {
	void dir; void snapshot; void opts;
	return [];
};

exports.subscribe = async function (dir, callback, opts) {
	void dir; void callback; void opts;
	return {
		unsubscribe: async function () {}
	};
};

exports.unsubscribe = async function (dir, callback, opts) {
	void dir; void callback; void opts;
};
