'use strict';
/* window.zhiyeDesktop: the few things a page may ask of the client. The start-up screen (file://)
   follows the start-up; the workspace page may restart its service after saving model settings,
   shows a long job's progress on the taskbar icon and asks for a system notice when the job ends
   while the window is in the background. Neither has a system title bar, so both work the window
   themselves (window), and the workspace page also offers the application menu (menu). */
const {contextBridge, ipcRenderer} = require('electron');

const api = {
  info: () => ipcRenderer.invoke('desktop:info'),
  openLogs: () => ipcRenderer.invoke('desktop:open-logs'),
  openDataDir: () => ipcRenderer.invoke('desktop:open-data'),
  window: Object.freeze({
    minimize: () => ipcRenderer.invoke('window:minimize'),
    toggleMaximize: () => ipcRenderer.invoke('window:toggle-maximize'),
    close: () => ipcRenderer.invoke('window:close'),
    state: () => ipcRenderer.invoke('window:state'),
    onState(callback) { ipcRenderer.on('window:changed', (_event, state) => callback(state)); },
  }),
};

if (location.protocol === 'file:') {
  Object.assign(api, {
    state: () => ipcRenderer.invoke('launcher:state'),
    onState(callback) {
      const listener = (_event, state) => callback(state);
      ipcRenderer.on('launcher:state', listener);
      return () => ipcRenderer.removeListener('launcher:state', listener);
    },
    retry: () => ipcRenderer.invoke('launcher:retry'),
    chooseDataDir: () => ipcRenderer.invoke('launcher:choose-data'),
    backup: () => ipcRenderer.invoke('launcher:backup'),
    restore: () => ipcRenderer.invoke('launcher:restore'),
  });
} else {
  api.restartBackend = () => ipcRenderer.invoke('desktop:restart-service');
  api.menu = Object.freeze({
    run: action => ipcRenderer.invoke('desktop:menu', action),
    state: () => ipcRenderer.invoke('desktop:menu-state'),
    appearance: (accent, theme) => ipcRenderer.invoke('desktop:appearance', accent, theme),
  });
  api.setProgress = value => ipcRenderer.invoke('desktop:progress', value);
  api.notify = (title, body) => ipcRenderer.invoke('desktop:notify', title, body);
}

contextBridge.exposeInMainWorld('zhiyeDesktop', Object.freeze(api));
