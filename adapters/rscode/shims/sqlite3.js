// Android shim for @vscode/sqlite3: a small in-memory key/value store that
// implements the subset used by VS Code's storage service. Nothing is written
// to disk; process restart loses the contents.
const tables = new Map();

function argsFor(sql, values) {
  return values || [];
}

class Statement {
  constructor(db, sql) {
    this.db = db;
    this.sql = sql;
    this.listeners = {};
  }

  on(event, listener) {
    (this.listeners[event] ||= []).push(listener);
    return this;
  }

  removeListener(event, listener) {
    const list = this.listeners[event] || [];
    const i = list.indexOf(listener);
    if (i >= 0) list.splice(i, 1);
    return this;
  }

  run(...values) {
    apply(this.db, this.sql, argsFor(this.sql, values));
    return this;
  }

  get(...values) {
    return select(this.db, this.sql, argsFor(this.sql, values))[0] || null;
  }

  all(...values) {
    return select(this.db, this.sql, argsFor(this.sql, values));
  }

  finalize(callback) {
    if (callback) callback(null);
    return this;
  }
}

function table() {
  if (!tables.has('ItemTable')) tables.set('ItemTable', new Map());
  return tables.get('ItemTable');
}

function apply(db, sql, values) {
  const s = String(sql).replace(/\s+/g, ' ').trim();
  const t = table();
  if (/^INSERT\s+OR\s+REPLACE\s+INTO\s+ItemTable/i.test(s) || /^INSERT\s+INTO\s+ItemTable/i.test(s)) {
    const key = String(values[0]);
    t.set(key, values[1]);
  } else if (/^DELETE\s+FROM\s+ItemTable/i.test(s)) {
    if (/WHERE/i.test(s) && values.length) t.delete(String(values[0]));
    else t.clear();
  } else if (/^UPDATE\s+ItemTable/i.test(s)) {
    if (values.length >= 2) t.set(String(values[1]), values[0]);
  }
}

function select(db, sql, values) {
  const s = String(sql).replace(/\s+/g, ' ').trim();
  const t = table();
  if (/SELECT\s+key\s+FROM\s+ItemTable/i.test(s)) {
    return Array.from(t.keys()).map(key => ({ key }));
  }
  if (/SELECT\s+value\s+FROM\s+ItemTable/i.test(s)) {
    if (/WHERE\s+key/i.test(s) && values.length) {
      const value = t.get(String(values[0]));
      return value === undefined ? [] : [{ value }];
    }
    return Array.from(t.values()).map(value => ({ value }));
  }
  if (/SELECT\s+\*/i.test(s)) {
    return Array.from(t.entries()).map(([key, value]) => ({ key, value }));
  }
  return [];
}

class Database {
  constructor(path, callback) {
    this.filename = path;
    this.listeners = {};
    this.open = true;
    if (callback) setTimeout(() => callback(null), 0);
  }

  on(event, listener) {
    (this.listeners[event] ||= []).push(listener);
    return this;
  }

  prepare(sql, callback) {
    const statement = new Statement(this, sql);
    if (callback) callback(null);
    return statement;
  }

  run(sql, ...rest) {
    const callback = typeof rest[rest.length - 1] === 'function' ? rest.pop() : null;
    apply(this, sql, argsFor(sql, rest));
    if (callback) setTimeout(() => callback.call(this, null), 0);
    return this;
  }

  get(sql, ...rest) {
    const callback = typeof rest[rest.length - 1] === 'function' ? rest.pop() : null;
    const row = select(this, sql, argsFor(sql, rest))[0] || null;
    if (callback) setTimeout(() => callback.call(this, null, row), 0);
    return this;
  }

  all(sql, ...rest) {
    const callback = typeof rest[rest.length - 1] === 'function' ? rest.pop() : null;
    const rows = select(this, sql, argsFor(sql, rest));
    if (callback) setTimeout(() => callback.call(this, null, rows), 0);
    return this;
  }

  exec(sql, callback) {
    if (typeof sql === 'string' && /CREATE\s+TABLE/i.test(sql)) table();
    if (callback) setTimeout(() => callback.call(this, null), 0);
    return this;
  }

  serialize(callback) {
    if (callback) callback();
    return this;
  }

  close(callback) {
    this.open = false;
    if (callback) setTimeout(() => callback.call(this, null), 0);
    return this;
  }
}

const sqlite = {
  Database,
  Statement,
  verbose() { return sqlite; },
  open(path, callback) { return new Database(path, callback); },
};
exports.default = sqlite;
exports.Database = Database;
exports.Statement = Statement;
exports.verbose = sqlite.verbose;
exports.open = sqlite.open;
