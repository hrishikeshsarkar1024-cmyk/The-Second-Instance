const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('shore', {
  config: () => ipcRenderer.invoke('get-config'),
  setIgnoreMouse: (v) => ipcRenderer.send('ignore-mouse', v),
  moveBy: (dx, dy) => ipcRenderer.send('move-by', dx, dy),
  showMenu: (state) => ipcRenderer.send('show-menu', state),
  quit: () => ipcRenderer.send('quit'),
  windowRect: (mode) => ipcRenderer.invoke('window-rect', mode || null),    // stand | square | sleep (none: current)
  setWindowMode: (mode) => ipcRenderer.invoke('window-mode', mode),        // -> {from, to} bounds
  onCursor: (cb) => ipcRenderer.on('cursor', (_e, d) => cb(d)),
  onMenu: (cb) => ipcRenderer.on('menu', (_e, a) => cb(a)),
  onBackend: (cb) => ipcRenderer.on('backend', (_e, m) => cb(m)),
});
