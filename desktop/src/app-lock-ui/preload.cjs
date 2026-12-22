'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('xwechatUnlock', Object.freeze({
  getStatus: () => ipcRenderer.invoke('appUnlock:status'),
  unlock: password => ipcRenderer.invoke('appUnlock:submit', password),
  recover: fields => ipcRenderer.invoke('appUnlock:recover', fields),
}));
