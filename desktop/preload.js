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
});
