'use strict';
// Android Linux Environment: chooses where RSCode on Android runs terminals and tools
// (Termux, a bundled-proot Linux container, or Android's built-in shell) and manages the containers.
// The settings are the source of truth; the native shim reads FILES/rscode-environment.

const fs = require('fs');
const path = require('path');
const vscode = require('vscode');
const C = require('./containers');

const CHOSEN_KEY = 'android.environmentChosen';
const NOT_ANDROID = 'Linux environments are only available in RSCode on Android.';
const ANDROID_DETAIL =
  'Needs nothing installed. Git, search and fastfetch work; other tools need Termux or a Linux container.';

let files = null;
let statusItem = null;
let activeInstall = null;
let lastWarnKey = null;

const config = () => vscode.workspace.getConfiguration('android');
const mb = (n) => (n / 1048576).toFixed(1);

function readSettings() {
  const c = config();
  return {
    env: c.get('linuxEnvironment', 'termux'),
    def: String(c.get('defaultContainer', '') || '').trim(),
  };
}

function requireAndroid() {
  if (files) return true;
  vscode.window.showErrorMessage(NOT_ANDROID);
  return false;
}

function sizeText(entry) {
  return entry.size ? `${mb(entry.size)} MB download` : '';
}

// ---------------------------------------------------------------------------
// Settings <-> environment file
// ---------------------------------------------------------------------------

function updateStatus() {
  if (!statusItem) return;
  const { env, def } = readSettings();
  let text = '$(vm) Termux';
  if (env === 'android') {
    text = '$(vm) Android Shell';
  } else if (env === 'container') {
    const found = C.listInstalled(files).find((c) => c.name === def);
    text = `$(vm) ${found ? found.label : def || 'No container'}`;
  }
  statusItem.text = text;
  statusItem.tooltip = 'Linux environment for terminals and tools';
}

function syncEnvironment(opts = {}) {
  if (!files) return;
  const { env, def } = readSettings();
  let target = { kind: 'termux' };
  if (env === 'android') target = { kind: 'android' };
  else if (env === 'container' && def) target = { kind: 'container', name: def };
  try {
    C.writeEnvironment(files, target);
  } catch (e) {
    vscode.window.showErrorMessage(`Could not update the Linux environment: ${e.message}`);
  }
  updateStatus();

  if (env === 'container' && (!def || !C.isInstalled(files, def))) {
    const key = `${env}:${def}`;
    if (opts.warn && key !== lastWarnKey) {
      lastWarnKey = key;
      const msg = def
        ? `The Linux container "${def}" is not installed.`
        : 'No default Linux container is set.';
      vscode.window.showWarningMessage(msg, 'Install Container').then((pick) => {
        if (pick) vscode.commands.executeCommand('rscode.android.installContainer');
      });
    }
  } else {
    lastWarnKey = null;
  }
}

/**
 * Asks the app to open its Termux setup checklist (TermuxBroker watches this file): "show"
 * always opens it, "if-needed" only when a step is still missing.
 */
function requestTermuxSetup(mode) {
  if (!files) return;
  try {
    fs.writeFileSync(path.join(files, 'rscode-termux-setup'), mode);
  } catch (e) {
    console.error('[android-environment] could not request the Termux setup', e);
  }
}

async function setUpTermuxCommand() {
  if (!requireAndroid()) return;
  requestTermuxSetup('show');
}

/** Writes both settings (container name first), then refreshes the environment file. */
async function applySettings(env, container) {
  const c = config();
  try {
    if (container !== undefined) {
      await c.update('defaultContainer', container, vscode.ConfigurationTarget.Global);
    }
    await c.update('linuxEnvironment', env, vscode.ConfigurationTarget.Global);
  } catch (e) {
    vscode.window.showErrorMessage(`Could not save the setting: ${e.message}`);
  }
  syncEnvironment({ warn: false });
  // Choosing Termux walks the user through whatever Termux still needs.
  if (env === 'termux') requestTermuxSetup('if-needed');
}

// ---------------------------------------------------------------------------
// Install
// ---------------------------------------------------------------------------

/** Installs a catalog entry. Returns true on success. `useNow` skips the follow-up question. */
async function install(entry, opts = {}) {
  if (activeInstall) {
    vscode.window.showInformationMessage(`${activeInstall} is already being installed.`);
    return false;
  }
  activeInstall = entry.label;
  let result = null;
  try {
    result = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `Installing ${entry.label}`, cancellable: true },
      async (progress, token) => {
        const ac = new AbortController();
        token.onCancellationRequested(() => ac.abort());
        let lastStage = '';
        let lastAt = 0;
        const report = (stage, message) => {
          const now = Date.now();
          if (stage === lastStage && now - lastAt < 250) return;
          lastStage = stage;
          lastAt = now;
          progress.report({ message });
        };
        progress.report({ message: 'Starting' });
        try {
          return await C.installContainer(files, entry, {
            signal: ac.signal,
            dns: C.appDnsFiles(files),
            onProgress: (p) => {
              if (p.stage === 'download') {
                report('download', `Downloading ${mb(p.received)}${p.total ? ` / ${mb(p.total)}` : ''} MB`);
              } else if (p.stage === 'verify') {
                report('verify', 'Verifying');
              } else if (p.stage === 'unpack') {
                report('unpack', `Unpacking (${p.files} files)`);
              } else if (p.stage === 'configure') {
                report('configure', 'Configuring');
              }
            },
          });
        } catch (e) {
          if (ac.signal.aborted) return null;
          throw e;
        }
      },
    );
  } catch (e) {
    vscode.window.showErrorMessage(`Could not install ${entry.label}: ${e.message}`);
    return false;
  } finally {
    activeInstall = null;
  }

  if (!result) {
    vscode.window.showInformationMessage('Installation cancelled.');
    return false;
  }
  if (result.skipped) console.warn(`[android-environment] ${result.skipped} archive entries skipped`, result.warnings);

  if (opts.useNow) {
    await applySettings('container', entry.name);
    vscode.window.showInformationMessage(`${entry.label} installed. Install packages with "${entry.hint}".`);
  } else {
    const pick = await vscode.window.showInformationMessage(
      `${entry.label} installed. Use ${entry.label} for terminals and tools now?`,
      'Use It',
      'Not Now',
    );
    if (pick === 'Use It') await applySettings('container', entry.name);
    else syncEnvironment({ warn: false });
  }
  return true;
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

async function selectEnvironment() {
  if (!requireAndroid()) return;
  const { env, def } = readSettings();
  const installed = C.listInstalled(files);
  const installedNames = new Set(installed.map((c) => c.name));
  const items = [
    {
      label: 'Termux',
      description: env === 'termux' ? 'Current' : '',
      detail: 'Run terminals and tools in the Termux app',
      id: 'termux',
    },
    {
      label: 'Android Shell (Built-In)',
      description: env === 'android' ? 'Current' : '',
      detail: ANDROID_DETAIL,
      id: 'android',
    },
  ];
  for (const c of installed) {
    items.push({
      label: `${c.label}  (installed)`,
      description: env === 'container' && def === c.name ? 'Current' : '',
      detail: 'Run terminals and tools in this container',
      id: `use:${c.name}`,
    });
  }
  for (const entry of C.CATALOG) {
    if (installedNames.has(entry.name)) continue;
    items.push({ label: `Install ${entry.label}…`, description: sizeText(entry), detail: entry.description, id: `install:${entry.name}` });
  }
  const pick = await vscode.window.showQuickPick(items, {
    title: 'Select Linux Environment',
    placeHolder: 'Where should terminals and tools run?',
  });
  if (!pick) return;
  if (pick.id === 'termux') {
    await applySettings('termux');
  } else if (pick.id === 'android') {
    await applySettings('android');
  } else if (pick.id.startsWith('use:')) {
    await applySettings('container', pick.id.slice(4));
  } else {
    const entry = C.findCatalog(pick.id.slice(8));
    if (entry) await install(entry, { useNow: true });
  }
}

async function installCommand() {
  if (!requireAndroid()) return;
  const installedNames = new Set(C.listInstalled(files).map((c) => c.name));
  const items = C.CATALOG.map((entry) => ({
    label: entry.label,
    description: installedNames.has(entry.name) ? 'Installed (choose to reinstall)' : sizeText(entry),
    detail: `${entry.description}. Add packages with "${entry.hint}".`,
    entry,
  }));
  const pick = await vscode.window.showQuickPick(items, {
    title: 'Install Linux Container',
    placeHolder: 'Choose a Linux distribution',
  });
  if (!pick) return;
  if (installedNames.has(pick.entry.name)) {
    const ok = await vscode.window.showWarningMessage(
      `Reinstall ${pick.entry.label}? Everything installed in the current container is replaced.`,
      { modal: true },
      'Reinstall',
    );
    if (ok !== 'Reinstall') return;
  }
  await install(pick.entry, { useNow: false });
}

async function removeCommand() {
  if (!requireAndroid()) return;
  const installed = C.listInstalled(files);
  if (!installed.length) {
    vscode.window.showInformationMessage('No Linux containers are installed.');
    return;
  }
  const pick = await vscode.window.showQuickPick(
    installed.map((c) => ({ label: c.label, description: c.name, c })),
    { title: 'Remove Linux Container', placeHolder: 'Choose a container to remove' },
  );
  if (!pick) return;
  const { name, label } = pick.c;
  if (activeInstall) {
    vscode.window.showInformationMessage('Wait for the running installation to finish first.');
    return;
  }
  const size = await C.dirSize(C.containerPath(files, name), 2000);
  const ok = await vscode.window.showWarningMessage(
    `Remove the ${label} container and everything installed in it?${size !== null ? ` This deletes ${mb(size)} MB.` : ''}`,
    { modal: true },
    'Remove',
  );
  if (ok !== 'Remove') return;

  const wasDefault = readSettings().def === name;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `Removing ${label}` },
      () => C.remove(files, name),
    );
  } catch (e) {
    vscode.window.showErrorMessage(`Could not remove ${label}: ${e.message}`);
    syncEnvironment({ warn: false });
    return;
  }
  if (wasDefault) {
    await applySettings('termux', '');
    vscode.window.showInformationMessage(`${label} removed. Terminals and tools now run in Termux.`);
  } else {
    syncEnvironment({ warn: false });
    vscode.window.showInformationMessage(`${label} removed.`);
  }
}

async function setDefaultCommand() {
  if (!requireAndroid()) return;
  const installed = C.listInstalled(files);
  if (!installed.length) {
    const pick = await vscode.window.showInformationMessage('No Linux containers are installed.', 'Install Container');
    if (pick) await installCommand();
    return;
  }
  const { env, def } = readSettings();
  const pick = await vscode.window.showQuickPick(
    installed.map((c) => ({
      label: c.label,
      description: env === 'container' && def === c.name ? 'Current' : '',
      c,
    })),
    { title: 'Set Default Linux Container', placeHolder: 'Choose the container for terminals and tools' },
  );
  if (!pick) return;
  await applySettings('container', pick.c.name);
}

// ---------------------------------------------------------------------------
// First run
// ---------------------------------------------------------------------------

async function firstRun(context) {
  if (context.globalState.get(CHOSEN_KEY) === true) return;
  const inspected = config().inspect('linuxEnvironment');
  if (inspected && inspected.globalValue !== undefined) {
    await context.globalState.update(CHOSEN_KEY, true);
    return;
  }
  const containerItem = (name, label, extra) => {
    const entry = C.findCatalog(name);
    return {
      label,
      detail: `${extra ? `${extra}. ` : ''}${sizeText(entry) ? `${sizeText(entry)}. ` : ''}No Termux needed.`,
      id: name,
    };
  };
  const items = [
    { label: 'Termux', detail: 'Needs the Termux app', id: 'termux' },
    { label: 'Android Shell (Built-In)', detail: ANDROID_DETAIL, id: 'android' },
    containerItem('ubuntu', 'Ubuntu container'),
    containerItem('debian', 'Debian container'),
    containerItem('alpine', 'Alpine container (smallest)'),
    containerItem('archlinux', 'Arch Linux ARM container'),
    { label: 'Decide Later', detail: 'Run "Android: Select Linux Environment" any time', id: 'later' },
  ];
  const pick = await vscode.window.showQuickPick(items, {
    title: 'Where should terminals and tools run?',
    placeHolder: 'Choose a Linux environment',
    ignoreFocusOut: true,
  });
  if (!pick) return;
  await context.globalState.update(CHOSEN_KEY, true);
  if (pick.id === 'later') return;
  if (pick.id === 'termux') {
    await applySettings('termux');
    return;
  }
  if (pick.id === 'android') {
    await applySettings('android');
    return;
  }
  const entry = C.findCatalog(pick.id);
  if (entry) await install(entry, { useNow: true });
}

// ---------------------------------------------------------------------------

/**
 * Earlier RSCode builds shipped their own process wrapper and pointed an extension setting at it
 * (files/.rscode/claude-wrapper). Those builds are gone and so is the wrapper; a value still
 * naming it stops that extension from starting ("its process wrapper can't be found"). Only
 * that exact leftover path is removed; any other value the user chose is left alone.
 */
function clearRemovedWrapperSetting() {
  const section = vscode.workspace.getConfiguration('claudeCode');
  const info = section.inspect('claudeProcessWrapper');
  if (!info) return;
  const leftover = (value) => typeof value === 'string' && /\/files\/\.rscode\/claude-wrapper$/.test(value);
  const targets = [
    [info.globalValue, vscode.ConfigurationTarget.Global],
    [info.workspaceValue, vscode.ConfigurationTarget.Workspace],
  ];
  for (const [value, target] of targets) {
    if (leftover(value)) {
      Promise.resolve(section.update('claudeProcessWrapper', undefined, target)).catch(() => {});
    }
  }
}

/**
 * Android has no Python of its own, and an interpreter inside a container or Termux has a path
 * (/usr/bin/python3) that does not exist for RSCode itself. files/bin/python3 is RSCode's
 * launcher: it runs python3 in the chosen environment, with the project and the extensions'
 * own scripts (the Python extension's helpers, debugpy) visible there. When the user has not
 * chosen an interpreter path, point the Python extension at it. A value the user set is kept.
 */
function defaultPythonInterpreter() {
  if (!files) return;
  const launcher = path.join(files, 'bin', 'python3');
  if (!fs.existsSync(launcher)) return;
  const section = vscode.workspace.getConfiguration('python');
  const info = section.inspect('defaultInterpreterPath');
  if (!info) return;
  const chosen = [info.globalValue, info.workspaceValue, info.workspaceFolderValue]
    .some((value) => typeof value === 'string' && value !== '' && value !== 'python');
  if (chosen) return;
  Promise.resolve(section.update('defaultInterpreterPath', launcher, vscode.ConfigurationTarget.Global))
    .catch(() => {});
}

/**
 * Lists the open workspace folders, one per line, in RSCODE_WORKSPACE_FOLDERS for terminals and
 * for the processes extensions start. The container launcher (termux_shim.c) gives each one in
 * shared storage a working .venv, also when a terminal started elsewhere cds into it.
 */
function publishWorkspaceFolders(context) {
  const folders = (vscode.workspace.workspaceFolders || [])
    .filter((folder) => folder.uri && folder.uri.scheme === 'file')
    .map((folder) => folder.uri.fsPath)
    .filter((folder) => !folder.includes('\n'));
  const value = folders.join('\n');
  if (value) {
    process.env.RSCODE_WORKSPACE_FOLDERS = value;
  } else {
    delete process.env.RSCODE_WORKSPACE_FOLDERS;
  }
  try {
    const collection = context.environmentVariableCollection;
    if (!collection) return;
    if (value) {
      collection.replace('RSCODE_WORKSPACE_FOLDERS', value);
    } else {
      collection.delete('RSCODE_WORKSPACE_FOLDERS');
    }
  } catch (e) {
    console.error('[android-environment] could not list the workspace folders for terminals', e);
  }
}

function activate(context) {
  try {
    publishWorkspaceFolders(context);
    context.subscriptions.push(
      vscode.workspace.onDidChangeWorkspaceFolders(() => publishWorkspaceFolders(context)),
    );
  } catch (e) {
    console.error('[android-environment] could not watch the workspace folders', e);
  }
  try {
    clearRemovedWrapperSetting();
  } catch (e) {
    console.error('[android-environment] could not clear a leftover setting', e);
  }
  files = C.getFilesDir();
  try {
    defaultPythonInterpreter();
  } catch (e) {
    console.error('[android-environment] could not set the default Python interpreter', e);
  }

  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('rscode.android.selectEnvironment', selectEnvironment);
  reg('rscode.android.installContainer', installCommand);
  reg('rscode.android.removeContainer', removeCommand);
  reg('rscode.android.setDefaultContainer', setDefaultCommand);
  reg('rscode.android.setUpTermux', setUpTermuxCommand);

  if (!files) return;

  C.cleanStale(files).catch(() => {});

  statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 0);
  statusItem.command = 'rscode.android.selectEnvironment';
  context.subscriptions.push(statusItem);
  statusItem.show();

  syncEnvironment({ warn: true });

  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration('android')) syncEnvironment({ warn: true });
    }),
  );

  // Do not block activation on the dialog.
  firstRun(context).catch((e) => console.error('[android-environment] first run failed', e));
}

function deactivate() {}

module.exports = { activate, deactivate };
