// Electron main process: transparent always-on-top overlay + tiny local web server + Python backend launcher.
const { app, BrowserWindow, ipcMain, Menu, screen } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const { spawn } = require('child_process');

const ROOT = __dirname;
const DEFAULTS = {
  ui_port: 47315, ws_port: 47316, vrm_path: 'avatar/My_Shorekeeper_2.vrm',
  autostart_backend: true, python_cmd: 'python',
  window: { width: 440, sleep_height: 480, hide_from_capture: true, always_on_top: true },
};

function loadConfig() {
  const cfg = JSON.parse(JSON.stringify(DEFAULTS));
  for (const f of ['config.json']) {
    try {
      const j = JSON.parse(fs.readFileSync(path.join(ROOT, f), 'utf8'));
      for (const k of Object.keys(j)) cfg[k] = (typeof j[k] === 'object' && !Array.isArray(j[k]) && cfg[k]) ? { ...cfg[k], ...j[k] } : j[k];
    } catch (e) { if (e.code !== 'ENOENT') console.error('config.json problem:', e.message); }
  }
  return cfg;
}
const cfg = loadConfig();
const vrmFile = path.isAbsolute(cfg.vrm_path) ? cfg.vrm_path : path.join(ROOT, cfg.vrm_path);

// ---- Chromium flags: the avatar speaks without a user gesture
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');
// GPU workarounds (start.bat picks one automatically if the graphics process keeps crashing; or set "gpu_mode" in config.json)
const GPU_MODE = process.env.SHOREKEEPER_GPU_MODE || cfg.gpu_mode || '';
// Your PC blocks DLL loading inside Chromium's sandboxed processes (error 0xC0000135), so in workaround mode the sandbox is
// switched off for the graphics AND page processes. Acceptable here: the window only ever loads this app's own local files.
const NO_SANDBOX = GPU_MODE === 'nosandbox' || GPU_MODE === 'inprocess';
if (NO_SANDBOX) { app.commandLine.appendSwitch('disable-gpu-sandbox'); app.commandLine.appendSwitch('no-sandbox'); }
if (GPU_MODE === 'inprocess') app.commandLine.appendSwitch('in-process-gpu');
if (GPU_MODE) console.log('[gpu] workaround mode:', GPU_MODE);
if (!app.requestSingleInstanceLock()) { app.quit(); }

// ---------------------------------------------------------------- static server (ES modules + fetch() do not work from file://)
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.vrm': 'model/gltf-binary', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.svg': 'image/svg+xml', '.wasm': 'application/wasm' };

function safeJoin(base, rel) {
  const p = path.resolve(base, '.' + path.sep + rel);
  return (p === base || p.startsWith(base + path.sep)) ? p : null;
}

function startServer() {
  const server = http.createServer((req, res) => {
    let file = null;
    try {
      const u = decodeURIComponent(new URL(req.url, 'http://x').pathname);
      if (u === '/avatar/model.vrm') file = vrmFile;
      else if (u === '/runtime-config.json') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ ws_port: cfg.ws_port, hide_from_capture: cfg.window.hide_from_capture }));
      }
      else if (u.startsWith('/node_modules/')) file = safeJoin(path.join(ROOT, 'node_modules'), u.slice('/node_modules/'.length));
      else file = safeJoin(path.join(ROOT, 'renderer'), u === '/' ? 'index.html' : u.slice(1));
    } catch (_) { /* fall through to 404 */ }
    if (!file) { res.writeHead(403); return res.end('forbidden'); }
    fs.stat(file, (err, st) => {
      if (err || !st.isFile()) { res.writeHead(404); return res.end('not found: ' + path.basename(file)); }
      res.writeHead(200, { 'Content-Type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
                           'Content-Length': st.size, 'Cache-Control': 'no-cache' });
      fs.createReadStream(file).pipe(res);
    });
  });
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(cfg.ui_port, '127.0.0.1', () => resolve(server));   // loopback only
  });
}

// ---------------------------------------------------------------- Python backend
let backend = null;
let backendProblem = null;                 // last error, re-sent to the page whenever it (re)loads
function tellPage(msg) {
  backendProblem = msg;
  console.error('[backend]', msg.text);
  if (win && !win.isDestroyed()) win.webContents.send('backend', msg);
}
// Started ONCE, as soon as the window exists. (It used to wait for the page's "did-finish-load" event but subscribed after
// the page had already loaded, so the backend never started.)
function startBackend(cmd = cfg.python_cmd, triedPy = false) {
  if (!cfg.autostart_backend || backend) return;
  const log = fs.createWriteStream(path.join(ROOT, 'backend.log'), { flags: 'a' });
  const pump = (d) => { log.write(d); process.stdout.write(d); };
  console.log(`[backend] starting: ${cmd} backend/shorekeeper_core.py`);
  const child = spawn(cmd, [path.join(ROOT, 'backend', 'shorekeeper_core.py')], {
    cwd: ROOT, env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' }, windowsHide: true,
  });
  backend = child;
  child.stdout.on('data', pump);
  child.stderr.on('data', pump);
  child.on('error', (e) => {
    backend = null;
    if (e.code === 'ENOENT' && !triedPy && process.platform === 'win32' && cmd !== 'py') return startBackend('py', true);
    tellPage({ ok: false, text: `Could not start Python ("${cmd}"): ${e.message}. Set "python_cmd" in config.json.` });
  });
  child.on('exit', (code) => {
    if (backend === child) backend = null;
    if (code !== 0 && code !== null) tellPage({ ok: false, text: `Backend stopped (exit ${code}). The black window / backend.log shows why.` });
  });
}

// ---------------------------------------------------------------- window
let win = null;
// Window shapes (the renderer picks one; see renderer/winplan.js). All sit on the bottom of the work area:
//   stand  - narrow, full height, docked on the right edge (awake)
//   square - as wide as the screen is tall: room to lie down / get up at the same size as standing
//   sleep  - the square's width, but low (sleep_height): she lies horizontally along the bottom
// Changing shape keeps the window's bottom-right corner where it is, so the renderer can keep her exactly in place.
const MODES = ['stand', 'square', 'sleep'];
let mode = 'stand';
function sizeOf(m, wa) {
  const side = Math.min(wa.height, wa.width);
  if (m === 'square') return { width: side, height: wa.height };
  if (m === 'sleep') return { width: side, height: Math.min(cfg.window.sleep_height || 480, wa.height) };
  return { width: Math.min(cfg.window.width || 440, wa.width), height: wa.height };
}
function dock(x, m = mode) {
  const wa = screen.getPrimaryDisplay().workArea, { width, height } = sizeOf(m, wa);
  const minX = wa.x, maxX = wa.x + wa.width - width;
  return { x: Math.round(x === undefined ? maxX : Math.min(maxX, Math.max(minX, x))), y: wa.y + wa.height - height, width, height };
}
function rectFor(m) {                         // window `m`, with the same right edge as the window now
  const b = win.getBounds();
  return dock(b.x + b.width - sizeOf(m, screen.getPrimaryDisplay().workArea).width, m);
}
function applyBounds(b) {                     // the window is not user-resizable, so allow the size change for a moment
  win.setResizable(true); win.setBounds(b); win.setResizable(false);
}
let hideFromCapture = cfg.window.hide_from_capture !== false;
let onTop = cfg.window.always_on_top !== false;

async function createWindow() {
  await startServer().catch((e) => { console.error('UI server failed:', e.message); app.quit(); throw e; });
  const d = dock();
  win = new BrowserWindow({
    ...d,
    transparent: true, frame: false, hasShadow: false, resizable: false, maximizable: false,
    alwaysOnTop: onTop, skipTaskbar: false, title: 'Shorekeeper', backgroundColor: '#00000000',
    webPreferences: { preload: path.join(ROOT, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: !NO_SANDBOX },
  });
  if (onTop) win.setAlwaysOnTop(true, 'screen-saver');
  win.setContentProtection(hideFromCapture);          // she will not see herself in screenshots (Windows 10 2004+)
  win.setIgnoreMouseEvents(true, { forward: true });  // the renderer turns this off over her body and the UI
  win.setMenuBarVisibility(false);
  startBackend();
  win.webContents.on('did-finish-load', () => { if (backendProblem) win.webContents.send('backend', backendProblem); });
  // say exactly why, if the page or one of Chromium's helper processes fails
  win.webContents.on('render-process-gone', (_e, d) => console.error('[ui] page process gone:', d.reason, 'exit', d.exitCode));
  win.webContents.on('did-fail-load', (_e, code, desc, url) => console.error('[ui] load failed:', code, desc, url));
  app.on('child-process-gone', (_e, d) => console.error('[ui] helper process gone:', d.type, d.reason, 'exit', d.exitCode));
  const url = `http://127.0.0.1:${cfg.ui_port}/`;
  for (let attempt = 1; ; attempt++) {
    try { await win.loadURL(url); break; }
    catch (e) {
      console.error(`[ui] could not load the page (attempt ${attempt}):`, e.code || e.message);
      if (attempt >= 3) {
        const { dialog } = require('electron');
        dialog.showErrorBox('Shorekeeper', `The window could not load (${e.code || e.message}).\nSee start.log and send it to Claude.`);
        return app.quit();
      }
      await new Promise((r) => setTimeout(r, 1500));
    }
  }
  if (process.argv.includes('--devtools')) win.webContents.openDevTools({ mode: 'detach' });
  // resolution / taskbar changes: stay docked top to bottom
  screen.on('display-metrics-changed', () => { if (win && !win.isDestroyed()) applyBounds(dock(win.getBounds().x)); });

  // cursor position relative to the window, so she can follow the mouse anywhere on screen
  setInterval(() => {
    if (!win || win.isDestroyed()) return;
    const p = screen.getCursorScreenPoint(), b = win.getBounds();
    win.webContents.send('cursor', { x: p.x - b.x, y: p.y - b.y, w: b.width, h: b.height });
  }, 33);
}

ipcMain.handle('get-config', () => ({ ws_port: cfg.ws_port, hide_from_capture: hideFromCapture }));
ipcMain.on('ignore-mouse', (_e, ignore) => { if (win && !win.isDestroyed()) win.setIgnoreMouseEvents(!!ignore, { forward: true }); });
ipcMain.on('move-by', (_e, dx, dy) => {
  if (!win || win.isDestroyed()) return;
  // horizontal only: she stays docked top to bottom. setBounds (not setPosition) avoids the Windows high-DPI size drift.
  applyBounds(dock(win.getBounds().x + dx));
});
// where window `m` would be (no mode: where the window is now) - the renderer moves her there before the window shrinks
ipcMain.handle('window-rect', (_e, m) => {
  if (!win || win.isDestroyed()) return null;
  return MODES.includes(m) ? rectFor(m) : win.getBounds();
});
ipcMain.handle('window-mode', (_e, m) => {
  if (!win || win.isDestroyed() || !MODES.includes(m)) return null;
  const from = win.getBounds();
  if (m !== mode) { const to = rectFor(m); mode = m; applyBounds(to); }
  return { from, to: win.getBounds() };
});
ipcMain.on('quit', () => app.quit());
ipcMain.on('show-menu', (_e, st) => {
  const send = (a) => win.webContents.send('menu', a);
  Menu.buildFromTemplate([
    { label: 'Look at my screen now', click: () => send('look') },
    { label: st.watch ? 'Stop watching my screen' : 'Watch my screen (she comments on her own)', click: () => send('toggle-watch') },
    { type: 'separator' },
    { label: 'Hide her from screen capture', type: 'checkbox', checked: hideFromCapture,
      click: (i) => { hideFromCapture = i.checked; win.setContentProtection(hideFromCapture); } },
    { label: 'Always on top', type: 'checkbox', checked: onTop,
      click: (i) => { onTop = i.checked; win.setAlwaysOnTop(onTop, onTop ? 'screen-saver' : 'normal'); } },
    { label: 'Dock to the right edge', click: () => applyBounds(dock()) },
    { label: 'Reset zoom', click: () => send('reset-zoom') },
    { label: 'Connect phone…', click: () => send('phone') },
    { label: 'Settings…', click: () => send('settings') },
    { label: 'Developer tools', click: () => win.webContents.openDevTools({ mode: 'detach' }) },
    { type: 'separator' },
    { label: 'Quit', click: () => app.quit() },
  ]).popup({ window: win });
});

app.whenReady().then(createWindow).catch((e) => console.error(e));
app.on('window-all-closed', () => app.quit());
app.on('will-quit', () => { if (backend && !backend.killed) backend.kill(); });
