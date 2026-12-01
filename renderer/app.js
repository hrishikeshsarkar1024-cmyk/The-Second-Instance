// UI glue: WebSocket to the Python backend, audio playback, click-through window behaviour, settings.
import { Avatar } from './avatar.js';
import { drawQr } from './qr.js';
import { WindowPlanner, wantedWindow } from './winplan.js';
import { winkDelay } from './wink.js';

const $ = (id) => document.getElementById(id);
const shore = window.shore;
const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (_) { return d; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (_) {} };

const state = { phone_url: '', watch: false, colab: true, vision: true, connected: false };
let ws = null, avatar = null, actx = null, analyser = null, currentSource = null, bubbleTimer = null;
let pendingBody = {};            // posture/gaze that arrived before the model finished loading
let pendingTurn = null;          // she is turning to the PC to open an app: tell the backend when she faces it (token)

// ------------------------------------------------------------------ websocket
let disconnectedSince = 0;
function send(msg) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg)); }

function connect(port) {
  ws = new WebSocket(`ws://127.0.0.1:${port}`);
  ws.onopen = () => { state.connected = true; disconnectedSince = 0; $('banner').hidden = true; send({ type: 'hello' }); };
  ws.onclose = () => {
    state.connected = false; setStatus('Backend not connected - retrying…');
    disconnectedSince = disconnectedSince || Date.now();
    if (Date.now() - disconnectedSince > 12000 && $('banner').hidden) {
      $('banner').textContent = 'The local backend (Python) is not running. Check the black start.bat window or backend.log for the error.';
      $('banner').hidden = false;
    }
    setTimeout(() => connect(port), 1500);
  };
  ws.onerror = () => {};
  ws.onmessage = (ev) => { try { handle(JSON.parse(ev.data)); } catch (e) { console.error(e); } };
}

function handle(m) {
  switch (m.type) {
    case 'chat': addHistory(m.role, m.text); if (m.role === 'assistant') showBubble(m.text);
      if (m.role === 'user') { $('bubble').hidden = true; avatar && avatar.poke(); } break;
    case 'status': setStatus(m.text); break;
    case 'emotion': avatar && avatar.setEmotion(m.name); break;
    case 'gesture': avatar && avatar.playGesture(m.name); break;
    case 'pose': body({ posture: m.name }); break;
    case 'gaze': body({ gaze: m.mode }); break;
    case 'turn': turnToPc(m.token); break;                       // opening an app: arrives with her voice ("Let me open...")
    case 'wink': avatar && avatar.wink({ delay: winkDelay(lineDuration), side: m.side }); break;   // flirting: as the line lands
    case 'turn_back': pendingTurn = null; avatar && avatar.turnBack(); break;
    case 'speak': playB64(m.audio_b64, m.style || 'casual', m.cues || []); break;
    case 'seeing': $('seeing').hidden = !m.active; break;
    case 'state': Object.assign(state, m); renderState(); body({ posture: m.posture, gaze: m.gaze }); break;
    case 'settings': svc = m; fillSettings(); break;
    case 'service_test': showResults(m.results || {}); break;
    case 'quit': setTimeout(() => shore.quit(), 2500); break;
  }
}

function body({ posture, gaze }) {
  if (!avatar || !avatar.vrm) { pendingBody = { ...pendingBody, ...(posture ? { posture } : {}), ...(gaze ? { gaze } : {}) }; return; }
  if (posture) avatar.setPosture(posture);
  if (gaze) avatar.setGazeMode(gaze);
}

// Opening an app: she turns around to the PC; the backend launches the app once she faces it, and sends turn_back 3 s later.
function turnToPc(token) {
  if (avatar && avatar.vrm && avatar.turnToPc()) pendingTurn = token;
  else send({ type: 'turned', token });          // seated / no turnaround clip / model not loaded: open it right away
}
function watchTurn() {
  if (pendingTurn === null || !avatar) return;
  if (avatar.facingPc || avatar.posture !== 'turned') {            // arrived (or was asked to do something else meanwhile)
    send({ type: 'turned', token: pendingTurn }); pendingTurn = null;
  }
}

// ------------------------------------------------------------------ window shape (see winplan.js)
// Lying down: the window first becomes a square (she keeps her size and place), she lies down in it, the camera moves her down
// into the strip that will remain, and only then does the window lose its height. Getting up is the same in reverse.
const planner = new WindowPlanner();
let winBusy = false, framedFor = null;
async function windowStep() {
  if (winBusy || !avatar || !avatar.anim || !shore.setWindowMode) return;
  const settled = avatar.cameraSettled && framedFor === (planner.prep ? planner.prep.to : null);
  const { frameFor, change } = planner.step(avatar.t, wantedWindow(avatar.anim), settled);
  winBusy = true;
  try {
    if (change) {                                  // (the viewport is NOT reset first: the resize itself takes care of it)
      const [cur, to] = await Promise.all([shore.windowRect(), shore.windowRect(change)]);
      avatar.holdSize(change !== 'stand');         // outside the tall window she keeps the size she has standing in it
      avatar.expectResize(cur, to);
      const r = await shore.setWindowMode(change);
      if (!r || (r.from.width === r.to.width && r.from.height === r.to.height)) { avatar.expectResize(null); avatar.setViewport(null); }
      framedFor = null;
    } else if (frameFor !== framedFor) {
      if (frameFor) {
        const [cur, to] = await Promise.all([shore.windowRect(), shore.windowRect(frameFor)]);
        avatar.setViewport(cur && to ? { x: to.x - cur.x, y: to.y - cur.y, w: to.width, h: to.height } : null);
      } else avatar.setViewport(null);
      framedFor = frameFor;
    }
  } catch (e) { console.warn('window change failed', e); avatar.setViewport(null); framedFor = null; }
  finally { winBusy = false; }
}

// ------------------------------------------------------------------ audio -> speakers + lip-sync
function audio() {
  if (!actx) {
    actx = new AudioContext();
    analyser = actx.createAnalyser(); analyser.fftSize = 1024; analyser.smoothingTimeConstant = 0.25;
    analyser.connect(actx.destination);
    avatar && avatar.attachAudio(analyser);
  }
  return actx;
}

// cues = emotion / gesture / pose / gaze messages that belong to this line: they fire exactly when her voice starts
const applyCues = (cues) => { for (const c of cues) handle(c); };
let lineDuration = 0;                // seconds of the line now playing (a wink is timed against it)
async function playB64(b64, style, cues = []) {
  try {
    const ctx = audio(); if (ctx.state === 'suspended') await ctx.resume();
    if (currentSource) {                                                     // cut off by a new line:
      currentSource.onended = null; try { currentSource.stop(); } catch (_) {}
      if (avatar) avatar.cancelWink();                                       // (its wink, if still to come, goes too)
    }
    const bin = atob(b64), bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const buf = await ctx.decodeAudioData(bytes.buffer);
    const src = ctx.createBufferSource(); src.buffer = buf; src.connect(analyser);
    const talking = style === 'casual';                                       // casual chat -> speak animation
    src.onended = () => { currentSource = null; lineDuration = 0; if (avatar) avatar.setSpeaking(false); send({ type: 'speech_done' }); };
    currentSource = src; src.start();
    lineDuration = buf.duration; applyCues(cues);
    if (avatar && talking) avatar.setSpeaking(true);
  } catch (e) {
    console.error('audio failed', e); lineDuration = 0; applyCues(cues);    // no audio: still show the expression/gesture
    if (avatar) avatar.setSpeaking(false); send({ type: 'speech_done' });   // never leave the backend waiting
  }
}

// ------------------------------------------------------------------ UI helpers
function setStatus(t) { $('status').textContent = t; }
function showBubble(text) {
  const b = $('bubble'); b.textContent = text; b.hidden = false;
  clearTimeout(bubbleTimer); bubbleTimer = setTimeout(() => { b.hidden = true; }, 7000 + text.length * 55);
}
function addHistory(role, text) {
  const p = document.createElement('p');
  p.className = role === 'user' ? 'u' : role === 'assistant' ? 'a' : 's';
  p.textContent = (role === 'user' ? 'You: ' : role === 'assistant' ? 'Shorekeeper: ' : '') + text;
  const h = $('history'); h.appendChild(p); h.scrollTop = h.scrollHeight;
  while (h.children.length > 200) h.removeChild(h.firstChild);
}
function renderState() {
  $('btn-watch').classList.toggle('on', !!state.watch);
  $('btn-look').disabled = !state.vision;
  if (!$('phone').hidden && state.phone_url) openPhone();          // link was reset: redraw
  const ready = state.ready !== undefined ? state.ready : state.colab;          // she has a brain: a cloud LLM or Colab
  if (ready === false && lsGet('seenSettings', '0') === '0') { lsSet('seenSettings', '1'); openSettings(); }
}
function openPhone() {
  $('phone').hidden = false;
  if (!state.phone_url) { $('phone-url').textContent = 'Phone link is off (backend not connected, or "phone.enabled" is false).'; return; }
  drawQr($('phone-qr'), state.phone_url, 6);
  $('phone-url').textContent = state.phone_url;
}
// ------------------------------------------------------------------ settings: cloud brain + voice first, Colab as the fallback
const LLM_HINT = {                 // model name examples (placeholders only: type the model you want from your provider)
  openai: 'e.g. gpt-5.4-mini', anthropic: 'e.g. claude-haiku-5-5', gemini: 'e.g. gemini-3.8-flash',
  openrouter: 'e.g. mistralai/mistral-nemo', custom: 'model name, as your provider lists it',
};
const TTS_HINT = {
  elevenlabs: { voice: 'voice ID from your ElevenLabs voices', model: 'empty = ElevenLabs default' },
  fishaudio: { voice: 'voice model ID (reference_id) from fish.audio', model: 'empty = Fish Audio default' },
  inworld: { voice: 'voice ID, e.g. your cloned voice', model: 'empty = inworld-tts-2' },
};
let svc = { llm: { provider: '', models: {}, base_url: '', keys: {} }, tts: { provider: '', voices: {}, models: {}, keys: {} },
            colab: { url: '', key: '' } };
const keyPlaceholder = (hint) => (hint ? `saved (${hint}): leave empty to keep it` : 'paste your API key');
function fillLlm() {
  const p = $('llm-provider').value, s = svc.llm;
  $('llm-fields').hidden = !p; $('llm-base-row').hidden = p !== 'custom';
  $('llm-model').placeholder = LLM_HINT[p] || ''; $('llm-model').value = (s.models || {})[p] || '';
  $('llm-base').value = s.base_url || '';
  $('llm-key').value = ''; $('llm-key').placeholder = keyPlaceholder((s.keys || {})[p]); $('llm-forget').hidden = !(s.keys || {})[p];
}
function fillTts() {
  const p = $('tts-provider').value, s = svc.tts, h = TTS_HINT[p] || {};
  $('tts-fields').hidden = !p;
  $('tts-voice').placeholder = h.voice || ''; $('tts-voice').value = (s.voices || {})[p] || '';
  $('tts-model').placeholder = h.model || ''; $('tts-model').value = (s.models || {})[p] || '';
  $('tts-key').value = ''; $('tts-key').placeholder = keyPlaceholder((s.keys || {})[p]); $('tts-forget').hidden = !(s.keys || {})[p];
}
function fillSettings() {
  $('llm-provider').value = svc.llm.provider || ''; fillLlm();
  $('tts-provider').value = svc.tts.provider || ''; fillTts();
  $('set-url').value = svc.colab.url || '';
  $('set-key').value = ''; $('set-key').placeholder = svc.colab.key ? `saved (${svc.colab.key}): leave empty to keep it` : 'leave empty if none';
  $('set-forget').hidden = !svc.colab.key;
}
function showResults(res) {
  for (const k of ['llm', 'tts', 'colab']) {
    const el = $('res-' + k), r = res[k];
    el.className = 'result' + (r ? ' ' + r.state : ''); el.textContent = r ? (r.state === 'ok' ? '✓ ' : r.state === 'bad' ? '✗ ' : '') + r.text : '';
  }
}
$('llm-provider').onchange = fillLlm;
$('tts-provider').onchange = fillTts;
$('llm-forget').onclick = () => send({ type: 'forget_key', slot: 'llm.' + $('llm-provider').value });
$('tts-forget').onclick = () => send({ type: 'forget_key', slot: 'tts.' + $('tts-provider').value });
$('set-forget').onclick = () => send({ type: 'forget_key', slot: 'colab' });
function openSettings() { $('settings').hidden = false; ($('llm-provider').value ? $('llm-model') : $('llm-provider')).focus(); }

$('input').addEventListener('keydown', (e) => {
  if (e.key !== 'Enter') return;
  const text = e.target.value.trim(); if (!text) return;
  e.target.value = ''; send({ type: 'user_text', text });
});
$('btn-phone').onclick = () => openPhone();
$('btn-look').onclick = () => send({ type: 'look_now' });
$('btn-watch').onclick = () => send({ type: 'set_watch', enabled: !state.watch });
$('btn-hist').onclick = () => { $('history').hidden = !$('history').hidden; };
$('btn-set').onclick = openSettings;
$('set-cancel').onclick = () => { $('settings').hidden = true; };
$('phone-close').onclick = () => { $('phone').hidden = true; };
$('phone-reset').onclick = () => send({ type: 'phone_reset' });
$('set-save').onclick = () => {
  if (!state.connected) {                         // nothing would receive it: say so instead of pretending to save
    $('banner').textContent = 'Not saved: the local backend (Python) is not running yet. See the black start.bat window or backend.log.';
    $('banner').hidden = false; return;
  }
  send({ type: 'save_services',
    llm: { provider: $('llm-provider').value, key: $('llm-key').value.trim(), model: $('llm-model').value.trim(), base_url: $('llm-base').value.trim() },
    tts: { provider: $('tts-provider').value, key: $('tts-key').value.trim(), voice: $('tts-voice').value.trim(), model: $('tts-model').value.trim() },
    colab: { url: $('set-url').value.trim(), key: $('set-key').value.trim() } });
  for (const id of ['llm-key', 'tts-key', 'set-key']) $(id).value = '';           // keys never linger in the page
  showResults({ llm: { state: 'wait', text: 'Testing…' }, tts: { state: 'wait', text: 'Testing…' }, colab: { state: 'wait', text: 'Testing…' } });
  setStatus('Testing the connections…');
};
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { $('settings').hidden = true; $('history').hidden = true; $('phone').hidden = true; } });

shore.onMenu((a) => {
  if (a === 'toggle-watch') $('btn-watch').click();
  else if (a === 'look') $('btn-look').click();
  else if (a === 'settings') openSettings();
  else if (a === 'phone') openPhone();
  else if (a === 'reset-zoom') { avatar.setZoom(1); lsSet('zoom', '1'); }
});
shore.onBackend((m) => { $('banner').textContent = m.text; $('banner').hidden = false; });

// ------------------------------------------------------------------ click-through window + drag + zoom
let ignoring = true, dragging = false, last = null, hitBusy = false;
function setIgnore(v) { if (v !== ignoring) { ignoring = v; shore.setIgnoreMouse(v); } }

document.addEventListener('mousemove', (e) => {
  if (dragging) { shore.moveBy(e.screenX - last.x, 0); last = { x: e.screenX, y: e.screenY }; return; }   // stays docked top-to-bottom
  if (e.target.closest && e.target.closest('.interactive')) { setIgnore(false); return; }
  if (!avatar || hitBusy) return;
  hitBusy = true;
  avatar.requestHitTest(e.clientX, e.clientY, (hit) => { hitBusy = false; setIgnore(!hit); });
});
document.addEventListener('mousedown', (e) => {
  if (e.button === 0 && !ignoring && e.target.id === 'stage') { dragging = true; last = { x: e.screenX, y: e.screenY }; }
});
document.addEventListener('mouseup', () => { dragging = false; });
document.addEventListener('contextmenu', (e) => { e.preventDefault(); if (!ignoring) shore.showMenu({ watch: state.watch }); });
document.addEventListener('wheel', (e) => {
  if (ignoring || !avatar) return;
  avatar.setZoom(avatar.zoom * (1 - e.deltaY * 0.0008)); lsSet('zoom', String(avatar.zoom));
}, { passive: true });
document.addEventListener('mouseleave', () => { if (!dragging) setIgnore(true); });

shore.onCursor((c) => {                       // used only when you ask her to follow the cursor
  if (avatar) avatar.setCursor((c.x - c.w / 2) / 700, (c.y - c.h * 0.2) / 500);
});

// ------------------------------------------------------------------ boot
(async function boot() {
  const cfg = await shore.config();
  const poses = await (await fetch('/poses.json')).json();
  const clips = {};
  try {                                          // BVH-derived animations (renderer/clips, made by tools/bvh2clip.py)
    const names = await (await fetch('/clips/index.json')).json();
    await Promise.all(names.map(async (n) => { const r = await fetch(`/clips/${n}.json`); if (r.ok) clips[n] = await r.json(); }));
  } catch (e) { console.warn('no clips found, using procedural poses only', e); }
  avatar = new Avatar($('stage'), { bottomPx: $('bar').offsetHeight + 14 });
  avatar.onFrame = () => { watchTurn(); windowStep(); };
  if (shore.setWindowMode) shore.setWindowMode('stand').catch(() => {});   // (page reloaded mid-sleep: start from the tall window)
  window.addEventListener('resize', () => avatar.resize());
  avatar.setZoom(parseFloat(lsGet('zoom', '1')) || 1);
  connect(cfg.ws_port);
  try {
    await avatar.load('/avatar/model.vrm', poses, clips, (p) => { $('loadbar').firstElementChild.style.width = Math.round(p * 100) + '%'; });
    $('loading').hidden = true;
    if (actx) avatar.attachAudio(analyser);
    body(pendingBody); pendingBody = {};
  } catch (e) {
    console.error(e);
    $('loading').innerHTML = `Could not load the model.<br><small>${String(e.message || e)}<br>Expected at avatar/My_Shorekeeper_2.vrm (see config.json → vrm_path)</small>`;
  }
})();
