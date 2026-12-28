// RSCode Android extension exec bridge.
// Extensions run in the Bun extension host on Android. Their bundled Linux binaries
// live in shared storage (noexec) or app-private storage (targetSdk 35 blocks direct
// execve). When a proot backend is selected, route those launches through proot so
// they execute inside the installed Linux rootfs with the right loader/libs.
import * as __rscodeExecBridgeModule from "module";

(() => {
  const requireBuiltin = __rscodeExecBridgeModule.createRequire(import.meta.url);
  const fs = requireBuiltin("fs");
  const path = requireBuiltin("path");
  const crypto = requireBuiltin("crypto");
  const util = requireBuiltin("util");
  const cp = requireBuiltin("child_process");
  let cpNode = cp;
  try {
    cpNode = requireBuiltin("node:child_process");
  } catch {
    cpNode = cp;
  }

  const filesDir = process.env.RSCODE_PROOT_BASE
    ? path.dirname(process.env.RSCODE_PROOT_BASE)
    : (process.env.HOME || "");
  if (!filesDir || !path.isAbsolute(filesDir)) return;

  const prootBase = process.env.RSCODE_PROOT_BASE || path.join(filesDir, "proot");
  const backendFile = process.env.RSCODE_BACKEND_FILE || path.join(filesDir, "linux-backend.conf");
  let backend = "";
  try {
    backend = fs.readFileSync(backendFile, "utf8").trim();
  } catch {
  }
  let distro = "";
  if (backend.startsWith("proot:")) {
    const selected = backend.slice("proot:".length).trim();
    if (/^[A-Za-z0-9_-]+$/.test(selected)) distro = selected;
  } else {
    // Android cannot exec Linux ELF files from shared or app-private storage. If a
    // proot container is installed, use it for extension binaries even when the shell
    // backend is Termux (Termux itself cannot provide a glibc userland).
    for (const candidate of ["ubuntu", "gentoo", "manjaro", "fedora", "debian", "alpine", "arch"]) {
      if (fs.existsSync(path.join(prootBase, candidate, "rootfs")) && fs.existsSync(path.join(prootBase, candidate, ".rscode-ready"))) {
        distro = candidate;
        break;
      }
    }
  }
  if (!distro) return;

  let nativeDir = "";
  if (process.env.RSCODE_BUN) nativeDir = path.dirname(process.env.RSCODE_BUN);
  if (!nativeDir && process.env.RSCODE_PROOT_BIN) nativeDir = path.dirname(process.env.RSCODE_PROOT_BIN);
  if (!nativeDir && process.execPath) nativeDir = path.dirname(process.execPath);

  const prootBin = process.env.RSCODE_PROOT_BIN || path.join(nativeDir, "libproot.so");
  const prootLoader = process.env.RSCODE_PROOT_LOADER || path.join(nativeDir, "libproot_loader.so");
  const prootLib = process.env.RSCODE_PROOT_LIB || path.join(prootBase, "lib");
  const prootTmp = process.env.RSCODE_PROOT_TMP || path.join(prootBase, "tmp");
  const rootfs = path.join(prootBase, distro, "rootfs");
  if (!fs.existsSync(rootfs) || !fs.existsSync(prootBin) || !fs.existsSync(prootLoader)) return;
  // /linkerconfig and /system_dlkm are root-only on Android; binding them only
  // makes proot warn (the Android linker falls back to the default namespace).
  const androidHostDirs = ["/system", "/apex", "/system_ext", "/product", "/vendor", "/odm"]
    .filter((directory) => {
      try {
        return fs.existsSync(directory);
      } catch {
        return false;
      }
    });

  function rootfsFile(guestPath) {
    if (!guestPath || !guestPath.startsWith("/")) return false;
    try {
      return fs.statSync(path.join(rootfs, guestPath.replace(/^\/+/, ""))).isFile();
    } catch {
      return false;
    }
  }

  const altFiles = filesDir.startsWith("/data/user/0/")
    ? "/data/data/" + filesDir.slice(13)
    : (filesDir.startsWith("/data/data/") ? "/data/user/0/" + filesDir.slice(11) : "");
  const sharedRoots = ["/storage/emulated/0", "/sdcard", "/storage/self/primary", "/mnt/sdcard"];

  function under(value, root) {
    if (!value || !root) return false;
    if (root.length > 1 && root.endsWith("/")) root = root.slice(0, -1);
    return value === root || value.startsWith(root + "/");
  }

  function isSharedPath(value) {
    return sharedRoots.some((root) => under(value, root));
  }

  function isAppDataPath(value) {
    return under(value, filesDir) || (altFiles && under(value, altFiles));
  }

  function safeCwd() {
    try {
      return process.cwd();
    } catch {
      return filesDir;
    }
  }

  function guestCwdFor(hostCwd) {
    if (!hostCwd) return "/home/rscode";
    return (isSharedPath(hostCwd) || isAppDataPath(hostCwd)) ? hostCwd : "/home/rscode";
  }

  function cacheSharedBinary(source) {
    try {
      const info = fs.statSync(source);
      const cacheDir = path.join(filesDir, "exec-cache");
      fs.mkdirSync(cacheDir, { recursive: true });
      const key = crypto.createHash("sha1")
        .update(source)
        .update("\0")
        .update(String(info.size))
        .update("\0")
        .update(String(info.mtimeMs))
        .digest("hex");
      const baseName = path.basename(source).replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 48) || "binary";
      const destination = path.join(cacheDir, key + "-" + baseName);
      let valid = false;
      try {
        const cached = fs.statSync(destination);
        valid = cached.isFile() && cached.size === info.size;
      } catch {
      }
      if (!valid) {
        const temporary = destination + ".tmp-" + process.pid + "-" + Date.now();
        fs.copyFileSync(source, temporary);
        fs.chmodSync(temporary, 0o755);
        try {
          fs.unlinkSync(destination);
        } catch {
        }
        fs.renameSync(temporary, destination);
      }
      return destination;
    } catch (error) {
      try {
        console.error("[rscode-exec] cache copy failed for " + source + ": " + (error && error.message || error));
      } catch {
      }
      return null;
    }
  }

  function resolveTarget(command, options) {
    if (Buffer.isBuffer(command)) command = command.toString();
    if (typeof command !== "string" || !command) return null;
    const cwd = options && options.cwd ? path.resolve(String(options.cwd)) : safeCwd();
    let candidate = null;
    if (command.includes("/")) {
      const absolute = path.isAbsolute(command) ? path.normalize(command) : path.resolve(cwd, command);
      if (!fs.existsSync(absolute)) {
        // Linux tools invoked by absolute path (e.g. /usr/bin/env, /bin/bash or a tool
        // installed inside the container) exist only in the rootfs.
        if (rootfsFile(absolute)) {
          return { guestExe: absolute, binds: [], hostFile: path.join(rootfs, absolute.replace(/^\/+/, "")) };
        }
        return null;
      }
      candidate = absolute;
    } else {
      const pathValue = options && options.env && options.env.PATH != null
        ? String(options.env.PATH)
        : (process.env.PATH || "");
      for (const directory of pathValue.split(path.delimiter)) {
        if (!directory) continue;
        const entry = path.resolve(directory, command);
        try {
          if (fs.statSync(entry).isFile()) {
            candidate = entry;
            break;
          }
        } catch {
        }
      }
      if (!candidate) {
        // A Linux tool without an Android binary (bash, coreutils, ...) lives in the
        // container only: invoke it there instead of failing with ENOENT on the host.
        for (const directory of ["/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"]) {
          const guestTool = directory + "/" + command;
          if (rootfsFile(guestTool)) {
            return { guestExe: guestTool, binds: [], hostFile: path.join(rootfs, guestTool.replace(/^\/+/, "")) };
          }
        }
        return null;
      }
    }

    let real = candidate;
    try {
      real = fs.realpathSync.native ? fs.realpathSync.native(candidate) : fs.realpathSync(candidate);
      if (!fs.statSync(real).isFile()) return null;
    } catch {
      return null;
    }
    if (under(real, rootfs)) {
      const guestExe = real.slice(rootfs.length) || "/";
      return { guestExe, binds: [], hostFile: real };
    }
    if (isSharedPath(real)) {
      const cached = cacheSharedBinary(real);
      if (!cached) return null;
      return { guestExe: real, binds: [[cached, real]], hostFile: cached };
    }
    if (isAppDataPath(real)) {
      let mode = 0;
      try {
        mode = fs.statSync(real).mode & 0o7777;
        if ((mode & 0o111) === 0) fs.chmodSync(real, mode | 0o111);
      } catch {
      }
      return { guestExe: real, binds: [], hostFile: real };
    }
    return null;
  }

  function buildGuestEnv(optionsEnv, guestCwd) {
    const provided = optionsEnv && typeof optionsEnv === "object";
    const source = provided ? optionsEnv : process.env;
    const env = {};
    for (const key of Object.keys(source)) {
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;
      if (/^(?:LD_|PROOT_|RSCODE_|ANDROID_|BOOTCLASSPATH|ASAN_|HWASAN_)/.test(key)) continue;
      if (key === "PATH" || key === "PWD" || key === "OLDPWD" || key === "SHLVL" || key === "_") continue;
      const value = source[key];
      if (value === undefined || value === null) continue;
      const text = String(value);
      if (text.includes("\0")) continue;
      env[key] = text;
    }
    if (!env.HOME) {
      env.HOME = provided ? "/home/rscode" : (process.env.HOME || filesDir || "/home/rscode");
    }
    const hostPath = String(provided && optionsEnv.PATH != null ? optionsEnv.PATH : (process.env.PATH || ""));
    const extraPaths = [];
    for (const directory of hostPath.split(path.delimiter)) {
      if (!directory) continue;
      if (isSharedPath(directory) || isAppDataPath(directory)) extraPaths.push(directory);
    }
    const parts = [
      "/home/rscode/.local/bin",
      "/usr/local/sbin",
      "/usr/local/bin",
      "/usr/sbin",
      "/usr/bin",
      "/sbin",
      "/bin",
    ];
    if (env.HOME) {
      parts.push(path.join(env.HOME, ".local/bin"));
      parts.push(path.join(env.HOME, ".npm-global/bin"));
      parts.push(path.join(env.HOME, ".cargo/bin"));
    }
    for (const directory of extraPaths) parts.push(directory);
    const seen = new Set();
    env.PATH = parts.filter((entry) => {
      if (!entry || seen.has(entry)) return false;
      seen.add(entry);
      return true;
    }).join(":");
    env.PWD = guestCwd;
    return env;
  }

  function hostEnvironment() {
    const env = Object.assign({}, process.env);
    const existing = env.LD_LIBRARY_PATH;
    env.LD_LIBRARY_PATH = prootLib + (existing ? ":" + existing : "");
    env.PROOT_LOADER = prootLoader;
    env.PROOT_TMP_DIR = prootTmp;
    env.PROOT_NO_SECCOMP = "1";
    return env;
  }

  const logged = new Set();
  function logRedirect(command) {
    const text = String(command);
    if (logged.has(text)) return;
    logged.add(text);
    try {
      console.log("[rscode-exec] running " + text + " via proot:" + distro);
    } catch {
    }
  }

  function ensureGuestBindTarget(guest, isDir) {
    if (!guest || !guest.startsWith("/")) return;
    const target = path.join(rootfs, guest.replace(/^\/+/, ""));
    try {
      if (isDir) {
        fs.mkdirSync(target, { recursive: true });
      } else {
        fs.mkdirSync(path.dirname(target), { recursive: true });
        if (!fs.existsSync(target)) fs.writeFileSync(target, "");
      }
    } catch (error) {
      try {
        console.error("[rscode-exec] bind target failed for " + guest + ": " + (error && error.message || error));
      } catch {
      }
    }
  }

  function readElfInterpreter(hostFile) {
    if (!hostFile) return "";
    let fd;
    try {
      fd = fs.openSync(hostFile, "r");
      const header = Buffer.alloc(64);
      if (fs.readSync(fd, header, 0, 64, 0) < 64) return "";
      if (header[0] !== 0x7f || header[1] !== 0x45 || header[2] !== 0x4c || header[3] !== 0x46) return "";
      if (header[4] !== 2 || header[5] !== 1) return "";
      const phoff = Number(header.readBigUInt64LE(32));
      const phentsize = header.readUInt16LE(54);
      const phnum = header.readUInt16LE(56);
      if (!phoff || phentsize < 56 || phnum <= 0 || phnum > 256) return "";
      const table = Buffer.alloc(phentsize * phnum);
      if (fs.readSync(fd, table, 0, table.length, phoff) < phentsize) return "";
      for (let index = 0; index < phnum; index++) {
        const offset = index * phentsize;
        if (table.readUInt32LE(offset) !== 3) continue; // PT_INTERP
        const fileOffset = Number(table.readBigUInt64LE(offset + 8));
        const fileSize = Number(table.readBigUInt64LE(offset + 32));
        if (!fileOffset || !fileSize || fileSize > 1024) return "";
        const data = Buffer.alloc(fileSize);
        fs.readSync(fd, data, 0, fileSize, fileOffset);
        return data.toString("utf8").replace(/\0+$/, "").trim();
      }
    } catch {
    } finally {
      if (fd !== undefined) {
        try {
          fs.closeSync(fd);
        } catch {
        }
      }
    }
    return "";
  }

  function isAndroidInterpreter(interpreter) {
    return interpreter.startsWith("/system/") || interpreter.startsWith("/apex/");
  }

  const loggedAndroid = new Set();
  function prepareElfExecution(hostFile) {
    const result = { binds: [], android: false };
    const interpreter = readElfInterpreter(hostFile);
    if (!interpreter) return result;
    if (isAndroidInterpreter(interpreter)) {
      result.android = true;
      // Some extensions ship Android-native helpers (PT_INTERP /system/bin/linker64
      // -> /apex/...). The host Android runtime directories are bound into every
      // proot invocation below so those ELFs work even from shell command strings.
      if (!loggedAndroid.has(interpreter)) {
        loggedAndroid.add(interpreter);
        try {
          console.log("[rscode-exec] Android ELF interpreter " + interpreter + " bound into proot");
        } catch {
        }
      }
      return result;
    }
    if (!interpreter.startsWith("/")) return result;
    const target = path.join(rootfs, interpreter.replace(/^\/+/, ""));
    try {
      if (fs.existsSync(target)) return result;
    } catch {
    }
    // Linux ELF binaries from different distributions expect different loader paths
    // (for example /lib64/ld-linux-aarch64.so.1 vs /lib/ld-linux-aarch64.so.1).
    // Map a missing interpreter path to the loader actually present in this rootfs.
    const base = path.basename(interpreter);
    if (!base) return result;
    const candidates = [];
    for (const directory of [
      "/lib",
      "/usr/lib",
      "/lib64",
      "/usr/lib64",
      "/lib/aarch64-linux-gnu",
      "/usr/lib/aarch64-linux-gnu",
      "/lib/x86_64-linux-gnu",
      "/usr/lib/x86_64-linux-gnu",
    ]) {
      candidates.push(directory + "/" + base);
    }
    for (const candidate of candidates) {
      const candidateHost = path.join(rootfs, candidate.replace(/^\/+/, ""));
      try {
        if (!fs.statSync(candidateHost).isFile()) continue;
        const targetDir = path.dirname(target);
        fs.mkdirSync(targetDir, { recursive: true });
        let realTargetDir = targetDir;
        let realCandidate = candidateHost;
        try {
          realTargetDir = fs.realpathSync(targetDir);
        } catch {
        }
        try {
          realCandidate = fs.realpathSync(candidateHost);
        } catch {
        }
        try {
          const info = fs.lstatSync(target);
          if (info.isSymbolicLink()) fs.unlinkSync(target);
        } catch {
        }
        const relative = path.relative(realTargetDir, realCandidate);
        if (!relative) break;
        try {
          fs.symlinkSync(relative, target);
          console.log("[rscode-exec] linked ELF interpreter " + interpreter + " to " + candidate);
        } catch {
        }
        break;
      } catch {
      }
    }
    return result;
  }

  function buildInvocation(guestExe, guestArgs, options, binds, hostFile) {
    const baseOptions = options && typeof options === "object" ? options : {};
    let hostCwd = safeCwd();
    if (baseOptions.cwd != null) {
      try {
        hostCwd = path.resolve(String(baseOptions.cwd));
      } catch {
      }
    }
    const guestCwd = guestCwdFor(hostCwd);
    const env = buildGuestEnv(baseOptions.env, guestCwd);
    const resolvedHostFile = hostFile || (typeof guestExe === "string" && guestExe.startsWith("/")
      ? path.join(rootfs, guestExe.replace(/^\/+/, ""))
      : "");
    const runtime = prepareElfExecution(resolvedHostFile);
    if (runtime.android) {
      const defaults = {
        ANDROID_ROOT: "/system",
        ANDROID_DATA: "/data",
        ANDROID_ART_ROOT: "/apex/com.android.art",
        ANDROID_I18N_ROOT: "/apex/com.android.i18n",
        ANDROID_TZDATA_ROOT: "/apex/com.android.tzdata",
      };
      for (const key of Object.keys(defaults)) {
        if (!env[key]) env[key] = defaults[key];
      }
      // Go binaries built for Android default to bionic's netd DNS proxy, which does not
      // resolve from inside proot. Pure-Go DNS reads the bind-mounted /etc/resolv.conf.
      if (!env.GODEBUG) env.GODEBUG = "netdns=go";
    }
    const allBinds = (Array.isArray(binds) ? binds : [])
      .concat(androidHostDirs.map((directory) => [directory, directory]))
      .concat(runtime.binds);
    // Proot only maps bind points that exist in the rootfs, and Android paths such
    // as /data/data/<pkg>/files and /storage/emulated/0 do not exist in a Linux
    // rootfs. Create the mount points inside the container before starting proot.
    ensureGuestBindTarget(guestCwd, true);
    ensureGuestBindTarget(filesDir, true);
    if (altFiles) ensureGuestBindTarget(altFiles, true);
    ensureGuestBindTarget("/storage/emulated/0", true);
    ensureGuestBindTarget("/sdcard", true);
    ensureGuestBindTarget("/etc/resolv.conf", false);
    // The python/pip launchers the shim writes for this distro (write_container_launchers) are
    // shown at <files>/bin, where the Python extension's tools (pet, ...) look for them. Same
    // folder and mount points as the shim; the per-project .venv binds are not needed here.
    const launchers = path.join(prootBase, distro, "launchers");
    let launchersFound = false;
    try {
      launchersFound = fs.statSync(launchers).isDirectory();
    } catch {
    }
    if (launchersFound) {
      ensureGuestBindTarget(filesDir + "/bin", true);
      if (altFiles) ensureGuestBindTarget(altFiles + "/bin", true);
    }
    for (const pair of allBinds) {
      if (!pair || !pair[0] || !pair[1]) continue;
      let sourceIsDir = false;
      try {
        sourceIsDir = fs.statSync(pair[0]).isDirectory();
      } catch {
      }
      ensureGuestBindTarget(pair[1], sourceIsDir);
    }
    const args = [
      "-L",
      "--kernel-release=6.2.1-PRoot-Distro",
      "--link2symlink",
      "--kill-on-exit",
      "--sysvipc",
      "--rootfs=" + rootfs,
      "--change-id=1000:1000",
      "--cwd=" + guestCwd,
      "--bind=/dev",
      "--bind=/dev/urandom:/dev/random",
      "--bind=/proc",
      "--bind=/proc/self/fd:/dev/fd",
      "--bind=/proc/self/fd/0:/dev/stdin",
      "--bind=/proc/self/fd/1:/dev/stdout",
      "--bind=/proc/self/fd/2:/dev/stderr",
      "--bind=/sys",
    ];
    const resolv = path.join(prootBase, "resolv.conf");
    if (fs.existsSync(resolv)) args.push("--bind=" + resolv + ":/etc/resolv.conf");
    if (fs.existsSync("/storage/emulated/0")) {
      args.push("--bind=/storage/emulated/0:/storage/emulated/0");
      args.push("--bind=/storage/emulated/0:/sdcard");
    }
    args.push("--bind=" + filesDir + ":" + filesDir);
    if (altFiles) args.push("--bind=" + altFiles + ":" + altFiles);
    // Nested in the files binds above, so it comes after them.
    if (launchersFound) {
      args.push("--bind=" + launchers + ":" + filesDir + "/bin");
      if (altFiles) args.push("--bind=" + launchers + ":" + altFiles + "/bin");
    }
    for (const pair of allBinds) {
      if (pair && pair[0] && pair[1]) args.push("--bind=" + pair[0] + ":" + pair[1]);
    }
    args.push("/usr/bin/env", "-i");
    for (const key of Object.keys(env)) args.push(key + "=" + env[key]);
    args.push(guestExe);
    for (const arg of guestArgs || []) args.push(String(arg));
    const hostOptions = Object.assign({}, baseOptions, { env: hostEnvironment(), shell: false });
    delete hostOptions.argv0;
    return { file: prootBin, args, options: hostOptions };
  }

  function transformCommand(command, args, options) {
    const baseOptions = options && typeof options === "object" ? options : {};
    const target = resolveTarget(command, baseOptions);
    if (!target) return null;
    let guestExe = target.guestExe;
    let guestArgs = Array.isArray(args) ? args.slice() : [];
    if (baseOptions.shell) {
      const quote = (value) => "'" + String(value).replace(/'/g, "'\\''") + "'";
      const commandLine = [guestExe].concat(guestArgs.map(String)).map(quote).join(" ");
      let shellExe = "/bin/sh";
      if (typeof baseOptions.shell === "string" && baseOptions.shell) {
        if (baseOptions.shell.startsWith("/") && rootfsFile(baseOptions.shell)) shellExe = baseOptions.shell;
      }
      guestExe = shellExe;
      guestArgs = ["-c", commandLine];
    }
    return buildInvocation(guestExe, guestArgs, baseOptions, target.binds, target.hostFile);
  }

  function readSpawnArgs(argsLike) {
    let args = [];
    let options = {};
    if (Array.isArray(argsLike[1])) {
      args = argsLike[1];
      if (argsLike[2] && typeof argsLike[2] === "object") options = argsLike[2];
    } else if (argsLike[1] && typeof argsLike[1] === "object") {
      options = argsLike[1];
    } else if (argsLike[2] && typeof argsLike[2] === "object") {
      options = argsLike[2];
    }
    return { command: argsLike[0], args, options };
  }

  function readExecFileArgs(argsLike) {
    const command = argsLike[0];
    let args = [];
    let options = {};
    let callback = null;
    let index = 1;
    if (Array.isArray(argsLike[index])) {
      args = argsLike[index];
      index++;
    }
    if (argsLike[index] && typeof argsLike[index] === "object" && typeof argsLike[index] !== "function") {
      options = argsLike[index];
      index++;
    }
    if (typeof argsLike[index] === "function") callback = argsLike[index];
    return { command, args, options, callback };
  }

  function readExecArgs(argsLike) {
    let options = {};
    let callback = null;
    if (argsLike[1] && typeof argsLike[1] === "object") {
      options = argsLike[1];
      if (typeof argsLike[2] === "function") callback = argsLike[2];
    } else if (typeof argsLike[1] === "function") {
      callback = argsLike[1];
    }
    return { command: argsLike[0], options, callback };
  }

  function copyFunctionProperties(from, to) {
    try {
      for (const key of Reflect.ownKeys(from)) {
        if (key === "length" || key === "name" || key === "prototype" || key === "arguments" || key === "caller") continue;
        try {
          to[key] = from[key];
        } catch {
        }
      }
    } catch {
    }
  }

  function installBridge(target) {
    if (!target || target.__rscodeExecBridgeInstalled) return;
    try {
      Object.defineProperty(target, "__rscodeExecBridgeInstalled", {
        value: true,
        enumerable: false,
        configurable: true,
      });
    } catch {
      return;
    }

    const originalSpawn = target.spawn;
    const originalSpawnSync = target.spawnSync;
    const originalExecFile = target.execFile;
    const originalExecFileSync = target.execFileSync;
    const originalExec = target.exec;
    const originalExecSync = target.execSync;

    const wrappedSpawn = function () {
      try {
        const parsed = readSpawnArgs(arguments);
        const invocation = transformCommand(parsed.command, parsed.args, parsed.options);
        if (invocation) {
          logRedirect(parsed.command);
          return originalSpawn.call(target, invocation.file, invocation.args, invocation.options);
        }
      } catch (error) {
        try {
          console.error("[rscode-exec] spawn bridge failed: " + (error && error.stack || error));
        } catch {
        }
      }
      return originalSpawn.apply(target, arguments);
    };
    copyFunctionProperties(originalSpawn, wrappedSpawn);

    const wrappedSpawnSync = function () {
      try {
        const parsed = readSpawnArgs(arguments);
        const invocation = transformCommand(parsed.command, parsed.args, parsed.options);
        if (invocation) {
          logRedirect(parsed.command);
          return originalSpawnSync.call(target, invocation.file, invocation.args, invocation.options);
        }
      } catch (error) {
        try {
          console.error("[rscode-exec] spawnSync bridge failed: " + (error && error.stack || error));
        } catch {
        }
      }
      return originalSpawnSync.apply(target, arguments);
    };
    copyFunctionProperties(originalSpawnSync, wrappedSpawnSync);

    const wrappedExecFile = function () {
      try {
        const parsed = readExecFileArgs(arguments);
        const invocation = transformCommand(parsed.command, parsed.args, parsed.options);
        if (invocation) {
          logRedirect(parsed.command);
          if (parsed.callback) {
            return originalExecFile.call(target, invocation.file, invocation.args, invocation.options, parsed.callback);
          }
          return originalExecFile.call(target, invocation.file, invocation.args, invocation.options);
        }
      } catch (error) {
        try {
          console.error("[rscode-exec] execFile bridge failed: " + (error && error.stack || error));
        } catch {
        }
      }
      return originalExecFile.apply(target, arguments);
    };
    copyFunctionProperties(originalExecFile, wrappedExecFile);

    const wrappedExecFileSync = function () {
      try {
        const parsed = readExecFileArgs(arguments);
        const invocation = transformCommand(parsed.command, parsed.args, parsed.options);
        if (invocation) {
          logRedirect(parsed.command);
          return originalExecFileSync.call(target, invocation.file, invocation.args, invocation.options);
        }
      } catch (error) {
        try {
          console.error("[rscode-exec] execFileSync bridge failed: " + (error && error.stack || error));
        } catch {
        }
      }
      return originalExecFileSync.apply(target, arguments);
    };
    copyFunctionProperties(originalExecFileSync, wrappedExecFileSync);

    const wrappedExec = function () {
      try {
        const parsed = readExecArgs(arguments);
        if (typeof parsed.command === "string" || Buffer.isBuffer(parsed.command)) {
          const invocation = buildInvocation("/bin/sh", ["-c", String(parsed.command)], parsed.options, []);
          logRedirect(parsed.command);
          if (parsed.callback) {
            return originalExecFile.call(target, invocation.file, invocation.args, invocation.options, parsed.callback);
          }
          return originalExecFile.call(target, invocation.file, invocation.args, invocation.options);
        }
      } catch (error) {
        try {
          console.error("[rscode-exec] exec bridge failed: " + (error && error.stack || error));
        } catch {
        }
      }
      return originalExec.apply(target, arguments);
    };
    copyFunctionProperties(originalExec, wrappedExec);

    const wrappedExecSync = function () {
      try {
        const parsed = readExecArgs(arguments);
        if (typeof parsed.command === "string" || Buffer.isBuffer(parsed.command)) {
          const invocation = buildInvocation("/bin/sh", ["-c", String(parsed.command)], parsed.options, []);
          logRedirect(parsed.command);
          return originalExecFileSync.call(target, invocation.file, invocation.args, invocation.options);
        }
      } catch (error) {
        try {
          console.error("[rscode-exec] execSync bridge failed: " + (error && error.stack || error));
        } catch {
        }
      }
      return originalExecSync.apply(target, arguments);
    };
    copyFunctionProperties(originalExecSync, wrappedExecSync);

    const promisifyCustom = util && util.promisify && util.promisify.custom;
    if (promisifyCustom) {
      try {
        wrappedExec[promisifyCustom] = (command, options) => new Promise((resolve, reject) => {
          wrappedExec(command, options || {}, (error, stdout, stderr) => {
            if (error) {
              error.stdout = stdout;
              error.stderr = stderr;
              reject(error);
            } else {
              resolve({ stdout, stderr });
            }
          });
        });
        wrappedExecFile[promisifyCustom] = (file, args, options) => new Promise((resolve, reject) => {
          if (typeof args === "function") {
            options = {};
            args = [];
          } else if (!Array.isArray(args)) {
            options = args || {};
            args = [];
          }
          wrappedExecFile.call(target, file, args, options || {}, (error, stdout, stderr) => {
            if (error) {
              error.stdout = stdout;
              error.stderr = stderr;
              reject(error);
            } else {
              resolve({ stdout, stderr });
            }
          });
        });
      } catch {
      }
    }

    target.spawn = wrappedSpawn;
    target.spawnSync = wrappedSpawnSync;
    target.execFile = wrappedExecFile;
    target.execFileSync = wrappedExecFileSync;
    target.exec = wrappedExec;
    target.execSync = wrappedExecSync;
  }

  installBridge(cp);
  if (cpNode && cpNode !== cp) installBridge(cpNode);
  try {
    const builtinModule = requireBuiltin("module");
    if (typeof builtinModule.syncBuiltinESMExports === "function") {
      builtinModule.syncBuiltinESMExports();
    }
  } catch {
  }
})();
