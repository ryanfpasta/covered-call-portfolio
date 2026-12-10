// Covered Call Portfolio — Windows desktop app.
//
// - Shows the dashboard (app/dashboard.html in the repo, served at
//   coveredcallportfolio.com/app/dashboard.html; the site's home page is a download page).
// - Portfolios are saved to Documents\Covered Call Portfolio\My Portfolios.json,
//   with a dated copy in the Backups folder each day (newest 30 kept).
// - On start-up it reads the website's app/version.json. When the website has a
//   newer build it downloads app/dashboard.html, checks it, and keeps it in the app's
//   own folder. Offline, it uses the newest copy it already has (the one that
//   came with the installer, or the last download).
const { app, BrowserWindow, ipcMain, shell, Menu, dialog, net } = require('electron');
const path = require('path');
const fs = require('fs');
const crypto = require('crypto');
const { makeYahoo } = require('./yahoo');

const SITE = process.env.CCP_SITE || 'https://coveredcallportfolio.com/'; // CCP_SITE: tests only
const VERSION_URL = SITE + 'app/version.json', DASHBOARD_URL = SITE + 'app/dashboard.html';
const RELEASES = 'https://apps.microsoft.com/detail/9MZWH4NM1393'; // where to get the app: the Microsoft Store page
const FILE_NAME = 'My Portfolios.json';
// Microsoft Store copy: the Store updates the app itself, so it never offers an installer.
// (The dashboard page still updates from the website, as in the installer copy.)
const STORE = !!process.windowsStore;

let DATA_DIR, DATA_FILE, BACKUP_DIR, CACHE_DIR, CACHE_FILE, SETTINGS_FILE, BUNDLED;
let win = null;
let currentBuild = '';

function initPaths() {
  DATA_DIR = path.join(app.getPath('documents'), 'Covered Call Portfolio');
  DATA_FILE = path.join(DATA_DIR, FILE_NAME);
  BACKUP_DIR = path.join(DATA_DIR, 'Backups');
  CACHE_DIR = path.join(app.getPath('userData'), 'dashboard');
  CACHE_FILE = path.join(CACHE_DIR, 'index.html');
  SETTINGS_FILE = path.join(app.getPath('userData'), 'settings.json');
  BUNDLED = app.isPackaged
    ? path.join(process.resourcesPath, 'dashboard', 'index.html')
    : path.join(__dirname, '..', 'app', 'dashboard.html');
}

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
async function maybeOfferAppUpdate(info, manual) {
  if (STORE) {
    if (manual) dialog.showMessageBox(win, { type: 'info', message: 'You have the latest dashboard.', detail: `App updates come from the Microsoft Store.\nDesktop app v${app.getVersion()} · dashboard ${currentBuild || 'unknown'}` });
    return;
  }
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

function fromOurPage(e) {
  try { return e.senderFrame && e.senderFrame.parent === null && e.senderFrame.url.startsWith('file:'); } catch (err) { return false; }
}

ipcMain.on('ccp:load', e => {
  if (!fromOurPage(e)) { e.returnValue = null; return; }
  try {
    if (!fs.existsSync(DATA_FILE)) { e.returnValue = null; return; }
    const text = fs.readFileSync(DATA_FILE, 'utf8');
    const j = JSON.parse(text);
    if (!j || !Array.isArray(j.portfolios)) throw new Error('no portfolios in file');
    e.returnValue = text;
  } catch (err) {
    // Don't let the app overwrite a file it can't read: move it aside and say so.
    const aside = path.join(DATA_DIR, `My Portfolios (unreadable ${stamp()}).json`);
    try { fs.renameSync(DATA_FILE, aside); } catch (e2) {}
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
    backupToday();
    writeAtomic(DATA_FILE, text);
    e.returnValue = true;
  } catch (err) { console.error('save failed', err); e.returnValue = false; }
});

ipcMain.on('ccp:info', e => {
  e.returnValue = { appVersion: app.getVersion(), store: STORE, filePath: DATA_FILE, fileName: FILE_NAME, dataDir: DATA_DIR, build: currentBuild };
});
ipcMain.on('ccp:reveal', e => {
  if (!fromOurPage(e)) return;
  if (fs.existsSync(DATA_FILE)) shell.showItemInFolder(DATA_FILE); else { fs.mkdirSync(DATA_DIR, { recursive: true }); shell.openPath(DATA_DIR); }
});

/* ---------------- Yahoo Finance for the page ---------------- */
// Delayed intraday quotes, price history, dividends and ticker search (see yahoo.js for what's allowed).
// The page can't call Yahoo itself (no CORS), so it asks here.
let yahoo = null;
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
        detail: `Desktop app v${app.getVersion()}${STORE ? ' (Microsoft Store)' : ''}\nDashboard build ${currentBuild || 'unknown'}\n\nPortfolios file:\n${DATA_FILE}\n\nData from coveredcalldirectory.com. Figures are indicative and for information only. Not investment advice.` }) },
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
  await loadDashboard(copy);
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
