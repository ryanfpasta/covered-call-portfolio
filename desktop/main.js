// Covered Call Portfolio — Windows desktop app.
//
// - Shows the dashboard (app/dashboard.html in the repo, served at
//   coveredcallportfolio.com/app/dashboard.html; the site's home page is a download page).
// - Portfolios are saved to Documents\Covered Call Portfolio\My Portfolios.json,
//   with a dated copy in the Backups folder each day (newest 30 kept).
// - v1.0.6: the investor can pick another folder for that file (File > Choose data folder,
//   or the dashboard's Settings), e.g. one that OneDrive, Dropbox, Google Drive or iCloud keeps
//   in step between computers. The app watches the file, reloads when another computer saves
//   it, and asks which copy to keep when both changed. Backups always stay on this computer.
// - v1.0.7: on start-up the Microsoft Store copy also checks version.json's "storeApp" (the version the
//   Store has published) and, when it is newer, offers to open the Store page to update.
// - On start-up it reads the website's app/version.json. When the website has a
//   newer build it downloads app/dashboard.html, checks it, and keeps it in the app's
//   own folder. Offline, it uses the newest copy it already has (the one that
//   came with the installer, or the last download).
const { app, BrowserWindow, ipcMain, shell, Menu, dialog, net, safeStorage } = require('electron');
const os = require('os');
const path = require('path');
const fs = require('fs');
const crypto = require('crypto');
const { makeYahoo } = require('./yahoo');
const { makeBrokers } = require('./brokers');

const SITE = process.env.CCP_SITE || 'https://coveredcallportfolio.com/'; // CCP_SITE: tests only
const VERSION_URL = SITE + 'app/version.json', DASHBOARD_URL = SITE + 'app/dashboard.html';
const RELEASES = 'https://apps.microsoft.com/detail/9MZWH4NM1393'; // where to get the app: the Microsoft Store page
const FILE_NAME = 'My Portfolios.json';
// Microsoft Store copy: the Store updates the app itself, so it never offers an installer.
// (The dashboard page still updates from the website, as in the installer copy.)
const STORE = !!process.windowsStore;

let DEFAULT_DIR, DATA_DIR, DATA_FILE, BACKUP_DIR, CACHE_DIR, CACHE_FILE, SETTINGS_FILE, BUNDLED;
let win = null;
let currentBuild = '';

function initPaths() {
  DEFAULT_DIR = path.join(app.getPath('documents'), 'Covered Call Portfolio');
  BACKUP_DIR = path.join(DEFAULT_DIR, 'Backups');   // always on this computer, wherever the data file is
  CACHE_DIR = path.join(app.getPath('userData'), 'dashboard');
  CACHE_FILE = path.join(CACHE_DIR, 'index.html');
  SETTINGS_FILE = path.join(app.getPath('userData'), 'settings.json');
  BUNDLED = app.isPackaged
    ? path.join(process.resourcesPath, 'dashboard', 'index.html')
    : path.join(__dirname, '..', 'app', 'dashboard.html');
  setDataDir(settings().dataDir || DEFAULT_DIR);
}
function setDataDir(dir) {
  DATA_DIR = dir;
  DATA_FILE = path.join(DATA_DIR, FILE_NAME);
}
const customFolder = () => path.resolve(DATA_DIR).toLowerCase() !== path.resolve(DEFAULT_DIR).toLowerCase();

/* ---------------- small file helpers ---------------- */
function writeAtomic(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = file + '.tmp';
  fs.writeFileSync(tmp, text, 'utf8');
  fs.renameSync(tmp, file);
}
function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { return fallback; }
}
const settings = () => readJson(SETTINGS_FILE, {});
function setSetting(k, v) { const s = settings(); s[k] = v; try { writeAtomic(SETTINGS_FILE, JSON.stringify(s, null, 2)); } catch (e) {} }
const stamp = () => new Date().toISOString().slice(0, 19).replace(/:/g, '-');
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };

/* ---------------- dashboard copies & updates ---------------- */
const BUILD_RE = /<meta name="ccp-build" content="(\d{4}-\d\d-\d\dT[\d:]+Z)">/;
function buildOf(html) { const m = BUILD_RE.exec(html.slice(0, 4000)); return m ? m[1] : ''; }
function looksValid(html) { return !!buildOf(html) && html.length > 100000 && /const DATA = \{/.test(html) && /<\/html>\s*$/.test(html); }
function localCopy(file) {
  try { const html = fs.readFileSync(file, 'utf8'); return looksValid(html) ? { file, build: buildOf(html) } : null; } catch (e) { return null; }
}
// newest valid copy on this computer
function bestLocal() {
  const c = [localCopy(BUNDLED), localCopy(CACHE_FILE)].filter(Boolean);
  c.sort((a, b) => (a.build < b.build ? 1 : -1));
  return c[0] || null;
}

async function fetchText(url, ms) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await net.fetch(url, { signal: ctl.signal, cache: 'no-store', headers: { 'Cache-Control': 'no-cache' } });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return await r.text();
  } finally { clearTimeout(t); }
}

// Returns {file, build, info} when a newer dashboard was downloaded, {info} when
// already up to date, or throws when the website can't be reached.
async function checkWebsite(haveBuild) {
  const info = JSON.parse(await fetchText(VERSION_URL + '?t=' + Date.now(), 5000));
  if (!info || typeof info.build !== 'string' || !(info.build > (haveBuild || ''))) return { info };
  const html = await fetchText(DASHBOARD_URL + '?t=' + Date.now(), 30000);
  const sha = crypto.createHash('sha256').update(Buffer.from(html, 'utf8')).digest('hex');
  if (!looksValid(html) || buildOf(html) !== info.build || (info.sha256 && sha !== info.sha256)) {
    // the website is mid-update (page and version.json not in step yet): try again next time
    return { info };
  }
  writeAtomic(CACHE_FILE, html);
  return { file: CACHE_FILE, build: info.build, info };
}

function semverGt(a, b) {
  const p = s => String(s || '').split('.').map(n => parseInt(n, 10) || 0);
  const x = p(a), y = p(b);
  for (let i = 0; i < 3; i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); }
  return false;
}
// Store page in the Microsoft Store app itself (it shows an Update button when there is one);
// the web listing is the fallback if the Store app can't be opened.
const STORE_APP_LINK = 'ms-windows-store://pdp/?productid=9MZWH4NM1393';
async function maybeOfferStoreUpdate(info, manual) {
  // info.storeApp = the version the Microsoft Store has published (store/live-version.json, via build.py).
  // Windows also updates Store apps in the background, but that can take days or be turned off.
  const latest = info && info.storeApp;
  if (!latest || !semverGt(latest, app.getVersion())) {
    if (manual) dialog.showMessageBox(win, { type: 'info', message: 'You have the latest version.', detail: `Desktop app v${app.getVersion()} (Microsoft Store) · dashboard ${currentBuild || 'unknown'}` });
    return;
  }
  if (!manual && settings().skipApp === latest) return;
  const r = await dialog.showMessageBox(win, {
    type: 'info', buttons: ['Update in Microsoft Store', 'Later', 'Skip this version'], defaultId: 0, cancelId: 1,
    message: `Version ${latest} of Covered Call Portfolio is available.`,
    detail: `You have v${app.getVersion()}. The Microsoft Store page opens; click Update there, then start the app again. Your portfolios are not affected.`,
  });
  if (r.response === 0) shell.openExternal(STORE_APP_LINK).catch(() => shell.openExternal(RELEASES));
  if (r.response === 2) setSetting('skipApp', latest);
}
async function maybeOfferAppUpdate(info, manual) {
  if (STORE) return maybeOfferStoreUpdate(info, manual);
  if (!info || !info.app || !semverGt(info.app, app.getVersion())) {
    if (manual) dialog.showMessageBox(win, { type: 'info', message: 'You have the latest version.', detail: `Desktop app v${app.getVersion()} · dashboard ${currentBuild || 'unknown'}` });
    return;
  }
  if (!manual && settings().skipApp === info.app) return;
  const r = await dialog.showMessageBox(win, {
    type: 'info', buttons: ['Download', 'Later', 'Skip this version'], defaultId: 0, cancelId: 1,
    message: `Version ${info.app} of the desktop app is available.`,
    detail: `You have v${app.getVersion()}. The dashboard itself updates automatically; this is a new installer for the app around it. Your portfolios file is not affected.`,
  });
  if (r.response === 0) shell.openExternal(info.appUrl || RELEASES);
  if (r.response === 2) setSetting('skipApp', info.app);
}

/* ---------------- portfolios file ---------------- */
function backupToday() {
  if (!fs.existsSync(DATA_FILE)) return;
  const target = path.join(BACKUP_DIR, `My Portfolios ${today()}.json`);
  if (fs.existsSync(target)) return;
  fs.mkdirSync(BACKUP_DIR, { recursive: true });
  fs.copyFileSync(DATA_FILE, target);
  const old = fs.readdirSync(BACKUP_DIR).filter(f => /^My Portfolios \d{4}-\d\d-\d\d\.json$/.test(f)).sort().reverse().slice(30);
  old.forEach(f => { try { fs.unlinkSync(path.join(BACKUP_DIR, f)); } catch (e) {} });
}

// a named copy in Backups (kept: these are only made when a conflict or a folder change needs one)
function backupCopy(label, text) {
  const target = path.join(BACKUP_DIR, `My Portfolios (${label} ${stamp()}).json`);
  try { writeAtomic(target, text); } catch (e) {}
  return target;
}

/* ---------------- shared folder: watching, conflicts ---------------- */
// What this window last read from or wrote to the data file. If the file holds anything else, another
// computer (through the cloud service) or another program changed it.
const sha = text => crypto.createHash('sha256').update(String(text)).digest('hex');
let known = null;          // sha of the file as this window knows it; null = no file when we looked
let pageWatches = false;   // the page handles 'ccp:changed' (dashboard builds from Dec 2026); else the window reloads
let notified = null;       // sha already reported to the page, so it's told once per change
function readDataFile() {
  try { return fs.readFileSync(DATA_FILE, 'utf8'); } catch (e) { return null; }
}
function validState(text) {
  try { const j = JSON.parse(text); return !!(j && Array.isArray(j.portfolios)); } catch (e) { return false; }
}
function checkForOutsideChange() {
  if (!win || win.isDestroyed()) return;
  const text = readDataFile();
  if (text == null || !validState(text)) return;    // missing, or half-synced: look again later
  const h = sha(text);
  if (h === known || h === notified) return;
  notified = h;
  if (pageWatches) win.webContents.send('ccp:changed');
  else win.webContents.reload();
}
let watcher = null, poll = null, debounce = null;
function startWatching() {
  stopWatching();
  const kick = () => { clearTimeout(debounce); debounce = setTimeout(checkForOutsideChange, 700); };
  try {
    watcher = fs.watch(DATA_DIR, { persistent: false }, (ev, name) => { if (!name || String(name).toLowerCase() === FILE_NAME.toLowerCase()) kick(); });
    watcher.on('error', () => {});
  } catch (e) { watcher = null; }
  // Some cloud drives (Google Drive's G: drive, network folders) don't report changes: also look every few seconds.
  let last = '';
  poll = setInterval(() => {
    let sig = '';
    try { const st = fs.statSync(DATA_FILE); sig = st.mtimeMs + ':' + st.size; } catch (e) {}
    if (sig !== last) { last = sig; kick(); }
    lookForSyncCopies();
  }, 4000);
}
function stopWatching() {
  if (watcher) { try { watcher.close(); } catch (e) {} watcher = null; }
  clearInterval(poll); poll = null;
}
// Cloud services keep both versions when two computers change the file before syncing, as a second file
// next to it (OneDrive: "My Portfolios-PCNAME.json", Dropbox: "My Portfolios (… conflicted copy …).json",
// Google Drive: "My Portfolios (1).json"). Say so once per copy.
let lookingAtCopies = false;
function lookForSyncCopies() {
  if (!customFolder() || lookingAtCopies || !win || win.isDestroyed()) return;
  let names = [];
  try { names = fs.readdirSync(DATA_DIR).filter(f => /^My Portfolios.+\.json$/i.test(f) && f !== FILE_NAME && !/\(unreadable /.test(f)); } catch (e) { return; }
  const seen = settings().seenCopies || [];
  const fresh = names.filter(f => !seen.includes(f));
  if (!fresh.length) return;
  setSetting('seenCopies', seen.concat(fresh).slice(-200));
  lookingAtCopies = true;
  dialog.showMessageBox(win, {
    type: 'warning', buttons: ['Show the folder', 'OK'], defaultId: 0, cancelId: 1,
    message: 'Your cloud service made a second copy of your portfolios.',
    detail: `In ${DATA_DIR} you now have:\n${fresh.join('\n')}\n\nThis happens when two computers change portfolios before the cloud service has synced. The app only uses "${FILE_NAME}". To bring something over from the other copy, use Import on the portfolio page and pick that file (it adds its portfolios), then delete the extra copy.`,
  }).then(r => { lookingAtCopies = false; if (r.response === 0) shell.openPath(DATA_DIR); });
}

function fromOurPage(e) {
  try { return e.senderFrame && e.senderFrame.parent === null && e.senderFrame.url.startsWith('file:'); } catch (err) { return false; }
}

ipcMain.on('ccp:load', e => {
  if (!fromOurPage(e)) { e.returnValue = null; return; }
  try {
    if (!fs.existsSync(DATA_FILE)) { known = null; e.returnValue = null; return; }
    const text = fs.readFileSync(DATA_FILE, 'utf8');
    const j = JSON.parse(text);
    if (!j || !Array.isArray(j.portfolios)) throw new Error('no portfolios in file');
    known = notified = sha(text);
    e.returnValue = text;
  } catch (err) {
    // Don't let the app overwrite a file it can't read: move it aside and say so.
    const aside = path.join(DATA_DIR, `My Portfolios (unreadable ${stamp()}).json`);
    try { fs.renameSync(DATA_FILE, aside); } catch (e2) {}
    known = null;
    dialog.showMessageBoxSync({ type: 'warning', message: 'Your portfolios file could not be read.',
      detail: `It was moved to:\n${aside}\n\nThe app starts fresh. Earlier copies are in:\n${BACKUP_DIR}\nUse Edit portfolio > Import to load one.` });
    e.returnValue = null;
  }
});

ipcMain.on('ccp:save', (e, text) => {
  if (!fromOurPage(e)) { e.returnValue = false; return; }
  try {
    const j = JSON.parse(text);
    if (!j || !Array.isArray(j.portfolios)) throw new Error('not a portfolios state');
    const onDisk = readDataFile();
    const diskSha = onDisk == null ? null : sha(onDisk);
    if (diskSha === sha(text)) { known = diskSha; e.returnValue = true; return; }
    if (onDisk != null && diskSha !== known && validState(onDisk)) {
      // Changed somewhere else since this window read it, and changed here too: ask which to keep.
      const r = dialog.showMessageBoxSync(win, {
        type: 'warning', buttons: ['Keep this computer’s change', 'Use the other version'], defaultId: 0, cancelId: 1, noLink: true,
        message: 'Your portfolios were changed somewhere else too.',
        detail: `"${FILE_NAME}" was changed by another computer (or another program) after this window loaded it, and you just made a change here.\n\n` +
          'Keep this computer’s change: your portfolios as shown here are saved, replacing the other version.\n' +
          'Use the other version: the app switches to the other version and your last change here is not applied.\n\n' +
          `Either way, the version not kept is saved in:\n${BACKUP_DIR}`,
      });
      if (r === 1) {
        backupCopy('not kept, this computer', text);
        setImmediate(() => { notified = null; checkForOutsideChange(); });
        e.returnValue = true; return;
      }
      backupCopy('not kept, other version', onDisk);
    }
    backupToday();
    writeAtomic(DATA_FILE, text);
    known = notified = sha(text);
    e.returnValue = true;
  } catch (err) { console.error('save failed', err); e.returnValue = false; }
});

ipcMain.on('ccp:info', e => {
  e.returnValue = { appVersion: app.getVersion(), store: STORE, filePath: DATA_FILE, fileName: FILE_NAME, dataDir: DATA_DIR, build: currentBuild,
    defaultDir: DEFAULT_DIR, backupDir: BACKUP_DIR, custom: customFolder(), canChooseFolder: true };
});
ipcMain.on('ccp:reveal', e => {
  if (!fromOurPage(e)) return;
  if (fs.existsSync(DATA_FILE)) shell.showItemInFolder(DATA_FILE); else { fs.mkdirSync(DATA_DIR, { recursive: true }); shell.openPath(DATA_DIR); }
});

ipcMain.on('ccp:watching', e => { if (fromOurPage(e)) pageWatches = true; });
ipcMain.handle('ccp:chooseFolder', e => { if (!fromOurPage(e)) throw new Error('not allowed'); return chooseFolder(); });
ipcMain.handle('ccp:useDefaultFolder', e => { if (!fromOurPage(e)) throw new Error('not allowed'); return useDefaultFolder(); });

/* ---------------- choosing the data folder ---------------- */
const same = (a, b) => path.resolve(a).toLowerCase() === path.resolve(b).toLowerCase();
// likely cloud folders on this computer, to start the folder picker in
function cloudGuess() {
  const home = os.homedir();
  const c = [process.env.OneDriveConsumer, process.env.OneDrive, process.env.OneDriveCommercial,
    path.join(home, 'Dropbox'), path.join(home, 'Google Drive'), 'G:\\My Drive', path.join(home, 'iCloudDrive')];
  return c.find(d => { try { return d && fs.statSync(d).isDirectory(); } catch (e) { return false; } }) || app.getPath('documents');
}
const when = ms => new Date(ms).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' });

// Move this computer's file to dir, or switch to the file already there. Returns true when the folder changed.
async function switchTo(dir, { toDefault } = {}) {
  if (same(dir, DATA_DIR)) {
    await dialog.showMessageBox(win, { type: 'info', message: 'Your portfolios are already saved in that folder.', detail: dir });
    return false;
  }
  try { fs.mkdirSync(dir, { recursive: true }); fs.accessSync(dir, fs.constants.W_OK); }
  catch (e) { await dialog.showMessageBox(win, { type: 'error', message: 'The app can’t save in that folder.', detail: `${dir}\n\nPick a folder you can save files in.` }); return false; }
  const target = path.join(dir, FILE_NAME);
  const mine = readDataFile();
  let theirs = null; try { theirs = fs.readFileSync(target, 'utf8'); } catch (e) {}
  if (theirs != null && !validState(theirs)) {
    await dialog.showMessageBox(win, { type: 'error', message: `That folder has a "${FILE_NAME}" the app can’t read.`,
      detail: 'If a cloud service is still downloading it, wait until it has finished and try again. Otherwise rename or delete that file first.' });
    return false;
  }
  let useTheirs = false;
  if (theirs != null) {
    let changed = ''; try { changed = when(fs.statSync(target).mtimeMs); } catch (e) {}
    const r = await dialog.showMessageBox(win, {
      type: 'question', noLink: true, cancelId: 2, defaultId: 0,
      buttons: ['Use the portfolios already there', 'Replace them with this computer’s', 'Cancel'],
      message: 'That folder already has portfolios in it.',
      detail: `"${FILE_NAME}" there was last changed ${changed || 'at an unknown time'}. This is what you want on a second computer: the portfolios saved by your first one.\n\n` +
        'Use the portfolios already there: this computer switches to them. A copy of what this computer has now is kept in Backups.\n' +
        'Replace them with this computer’s: the file there is overwritten with this computer’s portfolios. A copy of the one replaced is kept in Backups.',
    });
    if (r.response === 2) return false;
    useTheirs = r.response === 0;
  } else {
    const r = await dialog.showMessageBox(win, {
      type: 'question', noLink: true, cancelId: 1, defaultId: 0, buttons: ['Move', 'Cancel'],
      message: toDefault ? 'Move your portfolios back to this computer’s Documents folder?' : 'Move your portfolios to this folder?',
      detail: `${dir}\n\n"${FILE_NAME}" will be saved there and removed from:\n${DATA_DIR}\n\nDaily backups stay on this computer, in:\n${BACKUP_DIR}`,
    });
    if (r.response === 1) return false;
  }
  try {
    if (useTheirs) { if (mine != null) { backupCopy('this computer before switching folders', mine); try { fs.unlinkSync(DATA_FILE); } catch (e) {} } }
    else {
      if (theirs != null) backupCopy('replaced in shared folder', theirs);
      if (mine != null) writeAtomic(target, mine);
      if (mine != null) { backupCopy('before moving', mine); try { fs.unlinkSync(DATA_FILE); } catch (e) {} }
    }
  } catch (e) {
    await dialog.showMessageBox(win, { type: 'error', message: 'The portfolios could not be moved.', detail: String(e && e.message || e) });
    return false;
  }
  setDataDir(dir);
  setSetting('dataDir', same(dir, DEFAULT_DIR) ? undefined : dir);
  known = notified = null;
  startWatching();
  win.webContents.reload();   // the page reads the file in its new place
  return true;
}
async function chooseFolder() {
  const r = await dialog.showOpenDialog(win, {
    title: 'Choose a folder for your portfolios', buttonLabel: 'Use this folder', defaultPath: cloudGuess(),
    properties: ['openDirectory', 'createDirectory', 'promptToCreate'],
  });
  if (r.canceled || !r.filePaths[0]) return false;
  return switchTo(r.filePaths[0]);
}
function useDefaultFolder() { return switchTo(DEFAULT_DIR, { toDefault: true }); }

// On start-up, a chosen folder that isn't there (cloud app not running yet, drive unplugged): ask, never start an empty file there.
async function checkFolderThere() {
  while (customFolder() && !fs.existsSync(DATA_DIR)) {
    const r = await dialog.showMessageBox(win, {
      type: 'warning', noLink: true, defaultId: 0, cancelId: 3,
      buttons: ['Try again', 'Choose another folder…', 'Use this computer’s Documents folder', 'Exit'],
      message: 'The folder with your portfolios can’t be found.',
      detail: `${DATA_DIR}\n\nIf it’s in OneDrive, Dropbox, Google Drive or iCloud, check that the cloud app is running and signed in, then press Try again. If the folder is on a drive that’s unplugged, plug it in.`,
    });
    if (r.response === 1) {
      const p = await dialog.showOpenDialog(win, { title: 'Choose the folder with your portfolios', defaultPath: cloudGuess(), properties: ['openDirectory', 'createDirectory'] });
      if (!p.canceled && p.filePaths[0]) { setDataDir(p.filePaths[0]); setSetting('dataDir', same(p.filePaths[0], DEFAULT_DIR) ? undefined : p.filePaths[0]); }
    } else if (r.response === 2) { setDataDir(DEFAULT_DIR); setSetting('dataDir', undefined); }
    else if (r.response === 3) { app.quit(); return false; }
  }
  return true;
}

/* ---------------- Yahoo Finance for the page ---------------- */
// Delayed intraday quotes, price history, dividends and ticker search (see yahoo.js for what's allowed).
// The page can't call Yahoo itself (no CORS), so it asks here.
let yahoo = null;
/* ---------------- broker connections (read-only, see brokers.js) ---------------- */
let brokers = null, connectWin = null;
const brokerStore = () => path.join(app.getPath('userData'), 'brokers.json');   // this computer only, never the synced folder
const getBrokers = () => brokers || (brokers = makeBrokers({
  fetch: (url, opts) => net.fetch(url, { ...opts, cache: 'no-store', signal: AbortSignal.timeout(20000) }),
  read: () => readJson(brokerStore(), {}),
  write: all => writeAtomic(brokerStore(), JSON.stringify(all)),
  crypt: {
    available: () => safeStorage.isEncryptionAvailable(),
    encrypt: text => safeStorage.encryptString(text).toString('base64'),
    decrypt: data => safeStorage.decryptString(Buffer.from(data, 'base64')),
  },
}));
const answer = async fn => { try { return { ok: true, ...(await fn()) }; } catch (e) { return { ok: false, code: e.code || 'error', message: e.code ? e.message : 'Something went wrong.' }; } };
const guard = e => { if (!fromOurPage(e)) throw new Error('not allowed'); };
ipcMain.handle('ccp:broker:status', e => { guard(e); return answer(() => getBrokers().status()); });
const which = id => id === 'ibkr' ? 'ibkr' : 'questrade';
ipcMain.handle('ccp:broker:positions', (e, id) => { guard(e); return answer(() => which(id) === 'ibkr' ? getBrokers().positionsIbkr() : getBrokers().positions()); });
ipcMain.handle('ccp:broker:activities', (e, id, months) => { guard(e); return answer(() => {
  if (which(id) === 'ibkr') { const err = new Error('Reading payouts from Interactive Brokers isn’t available yet.'); err.code = 'unsupported'; throw err; }
  return getBrokers().activities(months);
}); });
ipcMain.handle('ccp:broker:disconnect', (e, id) => { guard(e); return answer(() => which(id) === 'ibkr' ? getBrokers().disconnectIbkr() : getBrokers().disconnect()); });
// the token is typed into the app's own window, so the downloaded dashboard page never sees it
ipcMain.handle('ccp:broker:connect', (e, id) => {
  guard(e);
  const broker = which(id);
  if (connectWin) { connectWin.focus(); return answer(() => getBrokers().status()); }
  connectWin = new BrowserWindow({ parent: win, modal: true, width: 480, height: broker === 'ibkr' ? 440 : 370, useContentSize: true, resizable: false,
    minimizable: false, maximizable: false, title: broker === 'ibkr' ? 'Connect Interactive Brokers' : 'Connect Questrade', icon: path.join(__dirname, 'build', 'icon.ico'),
    webPreferences: { preload: path.join(__dirname, 'connect-preload.js'), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: false } });
  connectWin.setMenu(null);
  connectWin.loadFile(path.join(__dirname, 'connect.html'), { query: { broker } });
  return new Promise(resolve => connectWin.on('closed', () => { connectWin = null; resolve(answer(() => getBrokers().status())); }));
});
ipcMain.handle('ccp:broker:token', (e, id, token, query) => {
  if (!connectWin || e.sender !== connectWin.webContents) throw new Error('not allowed');
  return answer(() => which(id) === 'ibkr' ? getBrokers().connectIbkr(token, query) : getBrokers().connect(token));
});

ipcMain.handle('ccp:yahoo', async (e, p) => {
  if (!fromOurPage(e)) throw new Error('not allowed');
  if (!yahoo) yahoo = makeYahoo((url, init) => net.fetch(url, init), 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) CoveredCallPortfolio/' + app.getVersion());
  return yahoo(String(p));
});

/* ---------------- window ---------------- */
function loadDashboard(copy) {
  currentBuild = copy.build;
  return win.loadFile(copy.file);
}

async function checkNow(manual) {
  try {
    const r = await checkWebsite(currentBuild);
    if (r.file) {
      if (manual) await dialog.showMessageBox(win, { type: 'info', message: 'A newer dashboard was downloaded.', detail: 'It opens now. Your portfolios are kept.' });
      await loadDashboard(r);
    }
    await maybeOfferAppUpdate(r.info, manual);
  } catch (err) {
    if (manual) dialog.showMessageBox(win, { type: 'warning', message: 'Couldn’t reach the website.', detail: 'You can keep using the copy on this computer. It checks again next time the app starts.' });
  }
}

function buildMenu() {
  const tpl = [
    { label: 'File', submenu: [
      { label: 'Show portfolios file', click: () => { if (fs.existsSync(DATA_FILE)) shell.showItemInFolder(DATA_FILE); else shell.openPath(DATA_DIR); } },
      { label: 'Open backups folder', click: () => { fs.mkdirSync(BACKUP_DIR, { recursive: true }); shell.openPath(BACKUP_DIR); } },
      { type: 'separator' },
      { label: 'Choose data folder…', click: () => chooseFolder() },
      { label: 'Use on more than one computer (how to)', click: () => { if (win) win.webContents.send('ccp:syncHelp'); } },
      { type: 'separator' },
      { role: 'quit', label: 'Exit' },
    ] },
    { label: 'View', submenu: [
      { role: 'reload' }, { type: 'separator' },
      { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { type: 'separator' },
      { role: 'togglefullscreen' }, { role: 'toggleDevTools' },
    ] },
    { label: 'Help', submenu: [
      { label: 'Check for updates', click: () => checkNow(true) },
      { label: 'Open the website', click: () => shell.openExternal(SITE) },
      ...(STORE ? [] : [{ label: 'Download page for the app', click: () => shell.openExternal(RELEASES) }]),
      { type: 'separator' },
      { label: 'About', click: () => dialog.showMessageBox(win, { type: 'info', message: 'Covered Call Portfolio',
        detail: `Desktop app v${app.getVersion()}${STORE ? ' (Microsoft Store)' : ''}\nDashboard build ${currentBuild || 'unknown'}\n\nPortfolios file:\n${DATA_FILE}\nBackups:\n${BACKUP_DIR}\n\nFund data from Yahoo Finance and fund providers. Figures are indicative and for information only. Not investment advice.` }) },
    ] },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(tpl));
}

async function createWindow() {
  win = new BrowserWindow({
    width: 1360, height: 900, minWidth: 420, minHeight: 500,
    backgroundColor: '#F5F0E6', title: 'Covered Call Portfolio', show: true,
    icon: path.join(__dirname, 'build', 'icon.ico'),
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: false },
  });
  win.on('page-title-updated', e => e.preventDefault());

  // Links leave the app and open in the default browser; the window only shows the dashboard.
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/i.test(url)) shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => {
    if (url.startsWith('file:')) return;
    e.preventDefault(); if (/^https?:/i.test(url)) shell.openExternal(url);
  });
  // Export: ask where to save, starting in the Documents folder.
  win.webContents.session.on('will-download', (e, item) => {
    item.setSaveDialogOptions({ defaultPath: path.join(app.getPath('documents'), item.getFilename()) });
  });

  await win.loadFile(path.join(__dirname, 'splash.html'));
  const local = bestLocal();
  let info = null, copy = local;
  try {
    const r = await checkWebsite(local ? local.build : '');
    info = r.info; if (r.file) copy = r;
  } catch (err) { /* offline: use the copy on this computer */ }
  if (!copy) {
    dialog.showMessageBoxSync({ type: 'error', message: 'The dashboard could not be loaded.', detail: 'Connect to the internet and start the app again.' });
    app.quit(); return;
  }
  if (!(await checkFolderThere())) return;
  win.webContents.on('did-start-loading', () => { pageWatches = false; });
  await loadDashboard(copy);
  startWatching();
  getBrokers().keepAlive().catch(() => {});
  if (info) maybeOfferAppUpdate(info, false);
}

if (!app.requestSingleInstanceLock()) {
  app.quit(); // one window at a time, so two copies never write the file at once
} else {
  app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.whenReady().then(() => {
    if (process.env.CCP_DOCS) app.setPath('documents', process.env.CCP_DOCS); // tests only
    initPaths();
    buildMenu();
    createWindow();
  });
  app.on('window-all-closed', () => app.quit());
}
