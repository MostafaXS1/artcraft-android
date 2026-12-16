// Android has no native @vscode/spdlog addon. Logging is a no-op; the rest of
// the extension host keeps working.
class Logger {
  constructor() {}
  log() {}
  debug() {}
  info() {}
  warn() {}
  error() {}
  critical() {}
  flush() {}
  dispose() {}
  trace() {}
  setLevel() {}
  setFlushOn() {}
  setPattern() {}
  clearFormatters() {}
}
exports.version = '0.0.0-android';
exports.Logger = Logger;
exports.setLevel = function () {};
exports.setFlushOn = function () {};
exports.createRotatingLogger = async function () { return new Logger(); };
exports.createAsyncRotatingLogger = async function () { return new Logger(); };
exports.createSpdLogLogger = async function () { return new Logger(); };
