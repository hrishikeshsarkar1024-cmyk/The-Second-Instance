// Runs the real main.js with a fake Electron + fake spawn. Regression test for "backend never starts".
// usage: node tests/test_main.cjs [normal|enoent]
const Module = require('module');
const { EventEmitter } = require('events');
const assert = require('assert');
const path = require('path');
const mode = process.argv[2] || 'normal';
const spawned = [], sentToPage = [];

class FakeWC extends EventEmitter { send(ch, m) { sentToPage.push([ch, m]); } openDevTools() {} }
let theWin = null; const ipc = {};
class FakeWin {
  constructor(o) { this.webContents = new FakeWC(); this.b = { x: o.x, y: o.y, width: o.width, height: o.height }; theWin = this; }
  setAlwaysOnTop() {} setContentProtection() {} setIgnoreMouseEvents() {} setMenuBarVisibility() {} setResizable() {}
  isDestroyed() { return false; } getBounds() { return { ...this.b }; } setBounds(b) { this.b = { ...b }; }
  async loadURL() { this.webContents.emit('did-finish-load'); }      // like Electron: the event fires BEFORE loadURL resolves
}
const app = new EventEmitter();
Object.assign(app, { commandLine: { appendSwitch() {} }, requestSingleInstanceLock: () => true, whenReady: () => Promise.resolve(), quit() {} });
const fakeElectron = {
  app, BrowserWindow: FakeWin, ipcMain: { handle(ch, fn) { ipc[ch] = fn; }, on(ch, fn) { ipc[ch] = fn; } }, Menu: { buildFromTemplate: () => ({ popup() {} }) },
  screen: Object.assign(new EventEmitter(), { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
    getCursorScreenPoint: () => ({ x: 0, y: 0 }) }),
  dialog: { showErrorBox() {} },
};
const realCP = require('child_process');
const fakeCP = { ...realCP, spawn(cmd, args) {
  const c = new EventEmitter(); c.stdout = new EventEmitter(); c.stderr = new EventEmitter(); c.kill = () => {};
  spawned.push([cmd, args]);
  if (mode === 'enoent') setImmediate(() => { const e = new Error(`spawn ${cmd} ENOENT`); e.code = 'ENOENT'; c.emit('error', e); });
  return c;
} };
const origLoad = Module._load;
Module._load = function (req, parent, isMain) {
  if (req === 'electron') return fakeElectron;
  if (req === 'child_process') return fakeCP;
  return origLoad.apply(this, arguments);
};
if (mode === 'enoent') Object.defineProperty(process, 'platform', { value: 'win32' });
process.chdir(path.join(__dirname, '..'));
require('../main.js');

setTimeout(() => {
  try {
    if (mode === 'sleep') {
      const awake = theWin.getBounds(), go = (m) => ipc['window-mode'](null, m);
      assert.deepStrictEqual(awake, { x: 1480, y: 0, width: 440, height: 1040 }, 'awake: right edge, full height');
      assert.deepStrictEqual(ipc['window-rect'](null, 'sleep'), { x: 880, y: 560, width: 1040, height: 480 }, 'dry run: nothing moves');
      assert.deepStrictEqual(theWin.getBounds(), awake);
      let r = go('square');
      assert.deepStrictEqual(r.to, { x: 880, y: 0, width: 1040, height: 1040 }, 'lying down: a 1040x1040 square, same right edge and bottom');
      assert.deepStrictEqual(r.from, awake);
      r = go('sleep');
      assert.deepStrictEqual(r.to, { x: 880, y: 560, width: 1040, height: 480 }, 'asleep: same width, only the height shrinks (bottom stays)');
      ipc['move-by'](null, -5000, 0);
      assert.deepStrictEqual(theWin.getBounds(), { x: 0, y: 560, width: 1040, height: 480 }, 'dragging while asleep stays on screen');
      ipc['move-by'](null, 5000, 0);
      r = go('square'); assert.deepStrictEqual(r.to, { x: 880, y: 0, width: 1040, height: 1040 }, 'getting up: the square again');
      r = go('stand'); assert.deepStrictEqual(r.to, awake, 'awake again: the tall window where it was');
      assert.deepStrictEqual(go('stand').to, awake, 'repeated messages are harmless');
      assert.strictEqual(go('sideways'), null, 'unknown shapes are refused');
      console.log('ok - window: 440x1040 -> square 1040x1040 -> 1040x480 (height only) -> square -> 440x1040, bottom-right fixed');
    } else if (mode === 'normal') {
      assert.strictEqual(spawned.length, 1, `backend should start exactly once, spawned=${JSON.stringify(spawned)}`);
      assert.ok(spawned[0][1][0].endsWith(path.join('backend', 'shorekeeper_core.py')));
      console.log('ok - backend started once when the window opened:', spawned[0][0], path.basename(spawned[0][1][0]));
    } else {
      assert.deepStrictEqual(spawned.map((s) => s[0]), ['python', 'py'], JSON.stringify(spawned));
      const msg = sentToPage.find(([ch]) => ch === 'backend');
      assert.ok(msg && /Could not start Python \("py"\)/.test(msg[1].text), JSON.stringify(sentToPage));
      console.log('ok - "python" missing -> retried with "py" -> clear error sent to the window');
    }
    process.exit(0);
  } catch (e) { console.error('FAIL -', e.message); process.exit(1); }
}, 600);
