// Android shim for keytar: in-memory secret storage only.
//
// The upstream keytar package needs a native OS keychain addon, which has no
// Android build here. The copy shipped in node_modules is already a stub that
// resolves undefined for every call, which makes set-then-get flows lose the
// value within the same process (e.g. extension secret storage).
//
// This shim keeps the standard keytar promise API but stores credentials in a
// process-local Map only: nothing is written to disk, nothing survives a
// restart, and no credential is ever fabricated for a service/account that was
// not set through this API in this process. Missing entries resolve to null
// (real keytar) / false / [] as appropriate.
'use strict';

const store = new Map();

function storageKey(service, account) {
	return String(service) + '\0' + String(account);
}

exports.setPassword = async function (service, account, password) {
	store.set(storageKey(service, account), String(password));
};

exports.getPassword = async function (service, account) {
	const value = store.get(storageKey(service, account));
	return value === undefined ? null : value;
};

exports.deletePassword = async function (service, account) {
	return store.delete(storageKey(service, account));
};

exports.findPassword = async function (service) {
	const prefix = String(service) + '\0';
	for (const [key, value] of store) {
		if (key.startsWith(prefix)) {
			return value;
		}
	}
	return null;
};

exports.findCredentials = async function (service) {
	const prefix = String(service) + '\0';
	const credentials = [];
	for (const [key, value] of store) {
		if (key.startsWith(prefix)) {
			credentials.push({ account: key.slice(prefix.length), password: value });
		}
	}
	return credentials;
};
