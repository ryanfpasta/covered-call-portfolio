// The connect window only: hands the typed token to the app. The dashboard page has no way to call this.
const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('ccpConnect', { submit: (broker, token, query) => ipcRenderer.invoke('ccp:broker:token', String(broker), String(token), String(query || '')) });
