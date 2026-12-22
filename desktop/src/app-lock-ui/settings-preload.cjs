'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('xwechatLockSettings', Object.freeze({
  getStatus: () => ipcRenderer.invoke('appLockSettings:status'),
  submit: (action, fields) => ipcRenderer.invoke('appLockSettings:submit', action, fields),
  close: () => ipcRenderer.invoke('appLockSettings:close'),
}));
