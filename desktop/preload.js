// Bridge between the dashboard page and the desktop app. The page looks for
// window.ccpDesktop; when it is there, portfolios are kept in a file in the
// user's Documents folder instead of the browser's localStorage.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('ccpDesktop', {
  load: () => ipcRenderer.sendSync('ccp:load'),          // file text, or null when there is no file yet
  save: (text) => ipcRenderer.sendSync('ccp:save', String(text)), // true when written
  info: () => ipcRenderer.sendSync('ccp:info'),          // {appVersion, filePath, fileName, dataDir, build}
  reveal: () => ipcRenderer.send('ccp:reveal'),          // show the data file in File Explorer
});
