// Bridge between the dashboard page and the desktop app. The page looks for
// window.ccpDesktop; when it is there, portfolios are kept in a file in the
// user's Documents folder instead of the browser's localStorage.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('ccpDesktop', {
  load: () => ipcRenderer.sendSync('ccp:load'),          // file text, or null when there is no file yet
  save: (text) => ipcRenderer.sendSync('ccp:save', String(text)), // true when written
  info: () => ipcRenderer.sendSync('ccp:info'),          // {appVersion, filePath, fileName, dataDir, build}
  reveal: () => ipcRenderer.send('ccp:reveal'),          // show the data file in File Explorer
  // v1.0.5+: a GET to an allowed Yahoo Finance path (see yahoo.js), e.g. '/v8/finance/spark?symbols=ZWC.TO&range=1d&interval=1d'.
  // Resolves to the response's JSON text; rejects when Yahoo can't be reached or the path isn't allowed.
  yahoo: (path) => ipcRenderer.invoke('ccp:yahoo', String(path)),
  // v1.0.8+: read-only broker connections (see brokers.js). Each resolves to {ok, ...} or {ok:false, code, message}.
  broker: {
    status: () => ipcRenderer.invoke('ccp:broker:status'),
    connect: id => ipcRenderer.invoke('ccp:broker:connect', id),       // opens the app's own window to paste the token
    positions: id => ipcRenderer.invoke('ccp:broker:positions', id),
    activities: (id, months) => ipcRenderer.invoke('ccp:broker:activities', id, months),   // v1.0.9+: dividends and trades
    disconnect: id => ipcRenderer.invoke('ccp:broker:disconnect', id),
  },
  // v1.0.6+: keep the data file in a folder the investor picks (e.g. one a cloud service syncs between computers).
  chooseFolder: () => ipcRenderer.invoke('ccp:chooseFolder'),         // folder picker + move / use-existing prompt; true when changed (the page reloads)
  useDefaultFolder: () => ipcRenderer.invoke('ccp:useDefaultFolder'), // back to Documents\Covered Call Portfolio
  // cb() runs when the file was changed outside this window (another computer saved it): call load() again
  onChanged: (cb) => { ipcRenderer.on('ccp:changed', () => cb()); ipcRenderer.send('ccp:watching'); },
  onSyncHelp: (cb) => ipcRenderer.on('ccp:syncHelp', () => cb()),     // File > Use on more than one computer
});
