/**
 * AMRIL V1.2 - Phone-First Android UI Controller
 * 100% Offline, zero external dependencies, zero innerHTML with user data.
 * Communicates with AMRIL V1.2 REST API and native window.AndroidBridge.
 */

'use strict';

const DEFAULT_BOT_HOST = 'http://10.42.0.1:8080';
const STORAGE_HOST_KEY = 'amril_bot_host';
const STORAGE_PIN_KEY = 'amril_pin';

const state = {
  baseUrl: DEFAULT_BOT_HOST,
  connected: false,
  mode: 'navigation',
  mapTool: 'goal', // 'goal' | 'pan' | 'start'
  status: 'Waiting for rover...',
  pose: { x: 0.0, y: 0.0, yaw: 0.0 },
  plan: [],
  distanceRemaining: 0.0,
  targetName: '',
  tofTriggered: false,
  latchedFault: false,
  navReady: false,
  activeMapName: 'room',
  places: {},
  savedMaps: [],
  previewingMapName: null,
  mapMeta: null,
  mapImage: null,
  mapImageLoaded: false,
  mapVersion: 0,
  hasAutoFitted: false,
  delivery: { active: false, step: 'IDLE', station_a: '', station_b: '', message: '' },

  view: {
    scale: 12.0,
    offsetX: 0,
    offsetY: 0,
    autoCenter: true
  },

  gesture: {
    active: false,
    mode: null, // 'pan' | 'arrow' | 'pinch'
    startX: 0,
    startY: 0,
    curX: 0,
    curY: 0,
    startWorld: null,
    curWorld: null,
    pinchDist: 0,
    pinchMidX: 0,
    pinchMidY: 0
  },

  manualDriveTimer: null,
  stopping: false,
  stopGuardTimer: null,
  toastTimer: null,

  ble: {
    open: false,
    step: 1,
    scanning: false,
    connected: false,
    connectingAddress: '',
    connectedName: '',
    autoConnectArmed: true,
    devices: [],
    networks: [],
    selectedSsid: '',
    lastResult: null
  }
};

// DOM References
const $ = (id) => document.getElementById(id);

const canvas = $('map-canvas');
const ctx = canvas ? canvas.getContext('2d') : null;
const mapSection = $('map-section');

// -----------------------------------------------------------------
// Native AndroidBridge Helpers
// -----------------------------------------------------------------
function vibrateDevice(ms) {
  try {
    if (window.AndroidBridge && typeof window.AndroidBridge.vibrate === 'function') {
      window.AndroidBridge.vibrate(ms);
      return;
    }
  } catch (_) {}
  try {
    if (navigator.vibrate) {
      navigator.vibrate(ms);
    }
  } catch (_) {}
}

function isNativeApp() {
  try {
    return !!(window.AndroidBridge && typeof window.AndroidBridge.isNativeApp === 'function' && window.AndroidBridge.isNativeApp());
  } catch (_) {
    return false;
  }
}

function refreshWifiInfo() {
  const ssidEl = $('wifi-ssid-val');
  const nativePill = $('native-app-pill');
  const nativeFlag = isNativeApp();

  if (nativePill) {
    nativePill.textContent = nativeFlag ? 'ANDROID APP' : 'BROWSER';
    nativePill.className = nativeFlag ? 'mini-pill pill-success' : 'mini-pill pill-muted';
  }

  if (ssidEl) {
    let ssid = 'Unavailable (Browser)';
    try {
      if (window.AndroidBridge && typeof window.AndroidBridge.getWifiSsid === 'function') {
        const raw = window.AndroidBridge.getWifiSsid();
        ssid = raw && String(raw).trim() ? String(raw).trim() : 'Not connected';
      }
    } catch (_) {
      ssid = 'Unknown';
    }
    ssidEl.textContent = ssid;
  }
}

function openWifiSettings() {
  try {
    if (window.AndroidBridge && typeof window.AndroidBridge.openWifiSettings === 'function') {
      window.AndroidBridge.openWifiSettings();
      return;
    }
  } catch (_) {}
  showToast('Open Android Wi-Fi Settings and join AMRIL-Bot');
}

// -----------------------------------------------------------------
// Host URL & PIN Persistence
// -----------------------------------------------------------------
function normalizeBaseUrl(raw) {
  let s = String(raw || '').trim();
  if (!s) return DEFAULT_BOT_HOST;
  if (!/^https?:\/\//i.test(s)) {
    s = 'http://' + s;
  }
  s = s.replace(/\/+$/, '');
  return s;
}

function displayHostLabel(url) {
  return String(url || DEFAULT_BOT_HOST).replace(/^https?:\/\//i, '');
}

function loadSettings() {
  let initialUrl = '';
  try {
    if (window.AndroidBridge && typeof window.AndroidBridge.getSavedBotUrl === 'function') {
      const nativeUrl = window.AndroidBridge.getSavedBotUrl();
      if (nativeUrl && String(nativeUrl).trim()) {
        initialUrl = String(nativeUrl).trim();
      }
    }
  } catch (_) {}

  if (!initialUrl) {
    try {
      const savedHost = localStorage.getItem(STORAGE_HOST_KEY);
      if (savedHost && savedHost.trim()) {
        initialUrl = savedHost.trim();
      }
    } catch (_) {}
  }

  state.baseUrl = initialUrl ? normalizeBaseUrl(initialUrl) : DEFAULT_BOT_HOST;
  updateHostUI();

  const pinInput = $('input-pin');
  if (pinInput) {
    pinInput.value = getStoredPin();
  }
}

function saveBaseUrl(rawHost) {
  const normalized = normalizeBaseUrl(rawHost);
  state.baseUrl = normalized;
  try {
    localStorage.setItem(STORAGE_HOST_KEY, normalized);
  } catch (_) {}
  try {
    if (window.AndroidBridge && typeof window.AndroidBridge.setBotBaseUrl === 'function') {
      window.AndroidBridge.setBotBaseUrl(normalized);
    }
  } catch (_) {}

  state.mapVersion = 0;
  state.hasAutoFitted = false;
  state.view.autoCenter = true;
  updateHostUI();
  showToast(`Bot host set to ${displayHostLabel(normalized)}`);

  pollStatus();
  pollMap();
  pollPlaces();
  pollSavedMaps();
}

function updateHostUI() {
  const hostLabel = displayHostLabel(state.baseUrl);
  const connHost = $('conn-host');
  const hostInput = $('input-bot-host');
  const modalInput = $('modal-host-input');
  if (connHost) connHost.textContent = hostLabel;
  if (hostInput) hostInput.value = state.baseUrl;
  if (modalInput) modalInput.value = state.baseUrl;
}

function getStoredPin() {
  try {
    return localStorage.getItem(STORAGE_PIN_KEY) || '';
  } catch (_) {
    return '';
  }
}

function setStoredPin(pin) {
  try {
    if (pin) localStorage.setItem(STORAGE_PIN_KEY, pin);
    else localStorage.removeItem(STORAGE_PIN_KEY);
  } catch (_) {}
}

// -----------------------------------------------------------------
// Toast Notification
// -----------------------------------------------------------------
function showToast(msg, durationMs = 2600) {
  const el = $('toast');
  if (!el) return;
  el.textContent = String(msg || '');
  el.classList.remove('hidden');
  if (state.toastTimer !== null) {
    clearTimeout(state.toastTimer);
  }
  state.toastTimer = setTimeout(() => {
    el.classList.add('hidden');
    state.toastTimer = null;
  }, durationMs);
}

// -----------------------------------------------------------------
// AMRIL V1.2 REST API Client (cache: 'no-store')
// -----------------------------------------------------------------
function apiUrl(path) {
  return state.baseUrl + path;
}

async function apiGet(path) {
  try {
    const res = await fetch(apiUrl(path), { cache: 'no-store' });
    if (!res.ok) return null;
    return await res.json();
  } catch (_) {
    return null;
  }
}

async function apiPost(path, data = {}) {
  try {
    const headers = { 'Content-Type': 'application/json' };
    const pin = getStoredPin();
    if (pin && path !== '/api/stop') {
      headers['X-AMRIL-Pin'] = pin;
    }
    const res = await fetch(apiUrl(path), {
      method: 'POST',
      headers,
      cache: 'no-store',
      body: JSON.stringify(data)
    });
    if (res.status === 401 && path !== '/api/stop') {
      showToast('PIN required: set Control PIN in Maps & Bot tab', 3500);
      return { success: false, message: 'Unauthorized: PIN required' };
    }
    return await res.json();
  } catch (err) {
    return { success: false, message: (err && err.message) || 'Network error' };
  }
}

// -----------------------------------------------------------------
// Bulletproof Emergency STOP (3x retry without PIN + haptic 120ms)
// -----------------------------------------------------------------
function clearManualDriveTimer() {
  if (state.manualDriveTimer !== null) {
    clearInterval(state.manualDriveTimer);
    state.manualDriveTimer = null;
  }
}

async function triggerEmergencyStop(vibrate = true) {
  if (vibrate) {
    vibrateDevice(120);
  }
  clearManualDriveTimer();
  state.stopping = true;
  if (state.stopGuardTimer !== null) {
    clearTimeout(state.stopGuardTimer);
  }
  state.stopGuardTimer = setTimeout(() => {
    state.stopping = false;
    state.stopGuardTimer = null;
  }, 500);

  const hudStatus = $('hud-status');
  if (hudStatus) hudStatus.textContent = 'EMERGENCY STOP...';

  let lastErr = '';
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const res = await fetch(apiUrl('/api/stop'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        cache: 'no-store',
        body: '{}'
      });
      if (res.ok) {
        const body = await res.json().catch(() => ({ success: true }));
        if (body && body.success !== false) {
          if (hudStatus) hudStatus.textContent = 'STOPPED (E-STOP)';
          return body;
        }
      }
      lastErr = `HTTP ${res.status}`;
    } catch (err) {
      lastErr = (err && err.message) || 'Offline';
    }
    if (attempt < 3) {
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
  }

  if (hudStatus) hudStatus.textContent = `STOP FAILED (${lastErr})`;
  showToast(`Emergency Stop failed: ${lastErr}`);
  return { success: false, message: lastErr };
}

// -----------------------------------------------------------------
// Coordinate Conversions (exact match with map_coords_v1_2.py)
// -----------------------------------------------------------------
function getMapOrigin() {
  if (!state.mapMeta) return { ox: 0.0, oy: 0.0, res: 0.05, h: 100, w: 100 };
  const res = state.mapMeta.resolution || 0.05;
  const h = state.mapMeta.height || 100;
  const w = state.mapMeta.width || 100;
  let ox = 0.0;
  let oy = 0.0;
  if (state.mapMeta.origin && typeof state.mapMeta.origin.x === 'number') {
    ox = state.mapMeta.origin.x;
    oy = state.mapMeta.origin.y;
  } else if (typeof state.mapMeta.origin_x === 'number') {
    ox = state.mapMeta.origin_x;
    oy = state.mapMeta.origin_y;
  }
  return { ox, oy, res, h, w };
}

function worldToCanvasPixel(wx, wy) {
  const { ox, oy, res, h } = getMapOrigin();
  const u = (wx - ox) / res;
  const v = (h - 1.0) - (wy - oy) / res;
  return { u, v };
}

function canvasPixelToWorld(u, v) {
  const { ox, oy, res, h } = getMapOrigin();
  const x = ox + u * res;
  const y = oy + (h - 1.0 - v) * res;
  return { x, y };
}

function screenToWorld(sx, sy) {
  const u = (sx - state.view.offsetX) / state.view.scale;
  const v = (sy - state.view.offsetY) / state.view.scale;
  return canvasPixelToWorld(u, v);
}

function worldToScreen(wx, wy) {
  const { u, v } = worldToCanvasPixel(wx, wy);
  return {
    sx: u * state.view.scale + state.view.offsetX,
    sy: v * state.view.scale + state.view.offsetY
  };
}

// -----------------------------------------------------------------
// Map Canvas Viewport Controls
// -----------------------------------------------------------------
function resizeCanvas() {
  if (!canvas || !mapSection) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = mapSection.clientWidth || 360;
  const h = mapSection.clientHeight || 260;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  if (ctx) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  canvas._cssW = w;
  canvas._cssH = h;
}

function getCanvasSize() {
  return {
    w: (canvas && canvas._cssW) || (mapSection ? mapSection.clientWidth : 360),
    h: (canvas && canvas._cssH) || (mapSection ? mapSection.clientHeight : 260)
  };
}

function fitMapToView() {
  if (!state.mapMeta || !state.mapMeta.width || !state.mapMeta.height) return;
  const { w, h } = getCanvasSize();
  const pad = 28;
  const availW = Math.max(w - pad * 2, 80);
  const availH = Math.max(h - pad * 2, 80);
  const ideal = Math.min(Math.max(Math.min(availW / state.mapMeta.width, availH / state.mapMeta.height), 2.0), 40.0);
  state.view.scale = ideal;
  state.view.offsetX = (w - state.mapMeta.width * ideal) / 2;
  state.view.offsetY = (h - state.mapMeta.height * ideal) / 2;
}

function zoomAtPoint(factor, cx, cy) {
  const nextScale = Math.min(Math.max(state.view.scale * factor, 0.5), 50.0);
  const ratio = nextScale / state.view.scale;
  state.view.offsetX = cx - (cx - state.view.offsetX) * ratio;
  state.view.offsetY = cy - (cy - state.view.offsetY) * ratio;
  state.view.scale = nextScale;
}

function centerOnRobot() {
  const { w, h } = getCanvasSize();
  if (state.view.scale < 6.0) {
    state.view.scale = 12.0;
  }
  const { u, v } = worldToCanvasPixel(state.pose.x || 0, state.pose.y || 0);
  state.view.offsetX = w / 2 - u * state.view.scale;
  state.view.offsetY = h / 2 - v * state.view.scale;
}

function applyMapFrame(meta, imageSrc, forceFit = false) {
  if (!meta || !imageSrc) return;
  state.mapMeta = meta;
  if (!state.mapImage) {
    state.mapImage = new Image();
  }
  state.mapImage.onload = () => {
    state.mapImageLoaded = true;
    if (forceFit || !state.hasAutoFitted) {
      fitMapToView();
      state.hasAutoFitted = true;
    }
  };
  state.mapImage.src = imageSrc;
}

function exitPreviewMode() {
  state.previewingMapName = null;
  const banner = $('preview-banner');
  if (banner) banner.classList.add('hidden');
  state.mapVersion = 0;
  pollMap();
  pollPlaces();
}

// -----------------------------------------------------------------
// Polling Loops
// -----------------------------------------------------------------
async function pollStatus() {
  const data = await apiGet('/api/status');
  const connBadge = $('btn-conn-badge');
  const connLabel = $('conn-label');
  const hudStatus = $('hud-status');
  const hudPose = $('hud-pose');
  const tofPill = $('tof-pill');
  const faultPill = $('btn-fault-pill');
  const navPill = $('nav-ready-pill');
  const offlineBanner = $('offline-banner');

  if (!data) {
    state.connected = false;
    if (connBadge) {
      connBadge.classList.remove('conn-online');
      connBadge.classList.add('conn-offline');
    }
    if (connLabel) connLabel.textContent = 'OFFLINE';
    if (offlineBanner) offlineBanner.classList.remove('hidden');
    return;
  }

  state.connected = true;
  if (connBadge) {
    connBadge.classList.remove('conn-offline');
    connBadge.classList.add('conn-online');
  }
  if (connLabel) connLabel.textContent = 'ONLINE';
  if (offlineBanner) offlineBanner.classList.add('hidden');

  state.pose = data.pose || state.pose;
  state.status = data.goal_status || 'Ready';
  state.distanceRemaining = typeof data.distance_remaining === 'number' ? data.distance_remaining : 0.0;
  state.targetName = data.active_target || data.target_name || '';
  state.plan = data.plan || data.planned_path || [];
  state.tofTriggered = !!data.tof_obstacle;
  state.latchedFault = !!data.fault;
  state.navReady = !!data.nav_ready;

  if (data.mode && data.mode !== state.mode) {
    state.mode = data.mode;
    syncModeButtons();
  }

  if (data.current_map && data.current_map !== state.activeMapName) {
    state.activeMapName = data.current_map;
    const mapBadge = $('places-map-name');
    if (mapBadge) mapBadge.textContent = state.activeMapName;
    renderSavedMaps();
  }

  if (data.delivery) {
    state.delivery = data.delivery;
    updateDeliveryUI();
  }

  if (hudStatus) {
    const distPart = state.distanceRemaining > 0.01 ? ` (${state.distanceRemaining.toFixed(1)}m)` : '';
    hudStatus.textContent = `${state.status}${distPart}`;
  }
  if (hudPose && state.pose) {
    const deg = Math.round(((state.pose.yaw || 0) * 180) / Math.PI);
    hudPose.textContent = `x=${(state.pose.x || 0).toFixed(2)} y=${(state.pose.y || 0).toFixed(2)} \u03b8=${deg}\u00b0`;
  }
  if (tofPill) {
    tofPill.classList.toggle('hidden', !state.tofTriggered);
  }
  if (faultPill) {
    faultPill.classList.toggle('hidden', !state.latchedFault);
  }
  if (navPill) {
    navPill.textContent = state.navReady ? 'NAV: READY' : 'NAV: WAIT';
    navPill.className = state.navReady ? 'mini-pill pill-success' : 'mini-pill pill-muted';
  }

  if (state.view.autoCenter && state.mapMeta && state.pose) {
    centerOnRobot();
    state.view.autoCenter = false;
  }
}

async function pollMap() {
  if (state.previewingMapName) return;
  const data = await apiGet(`/api/map?since=${encodeURIComponent(String(state.mapVersion))}`);
  if (!data || data.unchanged || !data.meta || !data.image) return;
  state.mapVersion = typeof data.version === 'number' ? data.version : state.mapVersion + 1;
  applyMapFrame(data.meta, data.image, false);
}

async function pollPlaces() {
  if (state.previewingMapName) return;
  const data = await apiGet('/api/places');
  if (!data) return;
  state.places = data.places || {};
  state.activeMapName = data.map_name || state.activeMapName;
  const mapBadge = $('places-map-name');
  if (mapBadge) mapBadge.textContent = state.activeMapName;
  renderPlaces();
  renderStationSelects();
}

async function pollSavedMaps() {
  const data = await apiGet('/api/maps');
  if (!data || !Array.isArray(data.maps)) return;
  state.savedMaps = data.maps;
  if (data.current_map) {
    state.activeMapName = data.current_map;
  }
  renderSavedMaps();
}

// -----------------------------------------------------------------
// DOM Renderers (100% createElement / textContent - zero innerHTML)
// -----------------------------------------------------------------
function renderPlaces() {
  const list = $('places-list');
  if (!list) return;
  list.textContent = '';

  const entries = Object.entries(state.places);
  if (entries.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = `No saved places for "${state.activeMapName}" yet.`;
    list.appendChild(empty);
    return;
  }

  entries.forEach(([name, p]) => {
    const row = document.createElement('div');
    row.className = 'list-item';

    const info = document.createElement('div');
    info.className = 'list-item-info';

    const titleRow = document.createElement('div');
    titleRow.className = 'list-item-title-row';

    const title = document.createElement('span');
    title.className = 'list-item-title';
    title.textContent = name;
    titleRow.appendChild(title);

    if (p && p.is_home) {
      const homeBadge = document.createElement('span');
      homeBadge.className = 'mini-pill pill-accent';
      homeBadge.textContent = 'HOME';
      titleRow.appendChild(homeBadge);
    }

    const coords = document.createElement('span');
    coords.className = 'list-item-sub';
    const px = typeof p.x === 'number' ? p.x.toFixed(2) : '0.00';
    const py = typeof p.y === 'number' ? p.y.toFixed(2) : '0.00';
    coords.textContent = `(${px}, ${py})`;

    info.appendChild(titleRow);
    info.appendChild(coords);

    const actions = document.createElement('div');
    actions.className = 'list-item-actions';

    const btnGo = document.createElement('button');
    btnGo.type = 'button';
    btnGo.className = 'btn-row-action btn-row-go';
    btnGo.textContent = 'Go';
    btnGo.addEventListener('click', async () => {
      vibrateDevice(20);
      const res = await apiPost('/api/navigate', { place: name });
      if (res && res.success) {
        showToast(`Navigating to ${name}`);
      } else {
        showToast((res && res.message) || `Cannot navigate to ${name}`);
      }
    });

    const btnDel = document.createElement('button');
    btnDel.type = 'button';
    btnDel.className = 'btn-row-action btn-row-del';
    btnDel.textContent = 'Delete';
    btnDel.addEventListener('click', async () => {
      vibrateDevice(20);
      const res = await apiPost('/api/places/delete', { name });
      if (res && res.success) {
        showToast(`Deleted "${name}"`);
        pollPlaces();
        pollSavedMaps();
      } else {
        showToast((res && res.message) || 'Delete failed');
      }
    });

    actions.appendChild(btnGo);
    actions.appendChild(btnDel);
    row.appendChild(info);
    row.appendChild(actions);
    list.appendChild(row);
  });
}

function renderStationSelects() {
  const selA = $('select-station-a');
  const selB = $('select-station-b');
  if (!selA || !selB) return;

  const prevA = selA.value;
  const prevB = selB.value;
  selA.textContent = '';
  selB.textContent = '';

  const names = Object.keys(state.places);
  if (names.length === 0) {
    [selA, selB].forEach((sel) => {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Save places first';
      opt.disabled = true;
      opt.selected = true;
      sel.appendChild(opt);
    });
    return;
  }

  names.forEach((name) => {
    const label = (state.places[name] && state.places[name].is_home ? '[Home] ' : '') + name;
    const optA = document.createElement('option');
    optA.value = name;
    optA.textContent = label;
    selA.appendChild(optA);

    const optB = document.createElement('option');
    optB.value = name;
    optB.textContent = label;
    selB.appendChild(optB);
  });

  if (names.includes(prevA)) selA.value = prevA;
  else selA.selectedIndex = 0;

  if (names.includes(prevB)) selB.value = prevB;
  else selB.selectedIndex = names.length > 1 ? 1 : 0;
}

function updateDeliveryUI() {
  const d = state.delivery || { active: false, step: 'IDLE', message: '' };
  const stepOrder = ['GOING_A', 'WAITING_A', 'GOING_B', 'COMPLETE'];
  const currentIdx = stepOrder.indexOf(d.step);

  const stepPill = $('delivery-step-pill');
  if (stepPill) {
    stepPill.textContent = d.step || 'IDLE';
    stepPill.className = d.step === 'WAITING_A'
      ? 'mini-pill pill-success'
      : (d.active ? 'mini-pill pill-accent' : 'mini-pill pill-muted');
  }

  const msgEl = $('delivery-message');
  if (msgEl) {
    msgEl.textContent = d.message || 'Select Station A and Station B to start a file delivery.';
  }

  const nodes = document.querySelectorAll('#delivery-stepper .step-node');
  nodes.forEach((node, idx) => {
    node.classList.remove('done', 'active');
    if (currentIdx === -1) return;
    if (idx < currentIdx || (d.step === 'COMPLETE' && idx === currentIdx)) {
      node.classList.add('done');
    } else if (idx === currentIdx) {
      node.classList.add('active');
    }
  });

  const lines = document.querySelectorAll('#delivery-stepper .step-line');
  lines.forEach((line, idx) => {
    line.classList.toggle('done', currentIdx > idx);
  });

  const btnConfirm = $('btn-confirm-pickup');
  const btnCancel = $('btn-cancel-delivery');
  if (btnConfirm) {
    btnConfirm.classList.toggle('hidden', d.step !== 'WAITING_A');
  }
  if (btnCancel) {
    btnCancel.classList.toggle('hidden', !d.active && d.step === 'IDLE');
  }
}

function renderSavedMaps() {
  const list = $('saved-maps-list');
  if (!list) return;
  list.textContent = '';

  if (!state.savedMaps || state.savedMaps.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = 'No saved maps found in ~/maps yet.';
    list.appendChild(empty);
    return;
  }

  state.savedMaps.forEach((m) => {
    const isActive = m.name === state.activeMapName;
    const row = document.createElement('div');
    row.className = 'list-item' + (isActive ? ' active-map' : '');

    const info = document.createElement('div');
    info.className = 'list-item-info';

    const titleRow = document.createElement('div');
    titleRow.className = 'list-item-title-row';

    const nameEl = document.createElement('span');
    nameEl.className = 'list-item-title';
    nameEl.textContent = m.name;
    titleRow.appendChild(nameEl);

    if (isActive) {
      const badge = document.createElement('span');
      badge.className = 'mini-pill pill-accent';
      badge.textContent = 'ACTIVE';
      titleRow.appendChild(badge);
    }

    const sub = document.createElement('span');
    sub.className = 'list-item-sub';
    const placesCount = m.has_places ? `${m.places_count || 1} places` : 'no places';
    sub.textContent = `${m.modified_str || 'saved'} \u00b7 ${placesCount}`;

    info.appendChild(titleRow);
    info.appendChild(sub);

    const actions = document.createElement('div');
    actions.className = 'list-item-actions';

    const btnPrev = document.createElement('button');
    btnPrev.type = 'button';
    btnPrev.className = 'btn-row-action btn-row-secondary';
    btnPrev.textContent = 'Preview';
    btnPrev.addEventListener('click', () => previewSavedMap(m.name));

    const btnLoad = document.createElement('button');
    btnLoad.type = 'button';
    btnLoad.className = 'btn-row-action btn-row-go';
    btnLoad.textContent = isActive ? 'Reload' : 'Load';
    btnLoad.addEventListener('click', () => loadSavedMap(m.name));

    actions.appendChild(btnPrev);
    actions.appendChild(btnLoad);
    row.appendChild(info);
    row.appendChild(actions);
    list.appendChild(row);
  });
}

async function previewSavedMap(name) {
  vibrateDevice(15);
  const data = await apiGet(`/api/maps/preview?name=${encodeURIComponent(name)}`);
  if (!data || !data.success || !data.meta || !data.image) {
    showToast((data && data.message) || `Could not preview "${name}"`);
    return;
  }
  state.previewingMapName = name;
  state.places = data.places || {};
  applyMapFrame(data.meta, data.image, true);
  const nameEl = $('preview-map-name');
  const banner = $('preview-banner');
  if (nameEl) nameEl.textContent = name;
  if (banner) banner.classList.remove('hidden');
  showToast(`Previewing "${name}"`);
}

async function loadSavedMap(name) {
  vibrateDevice(20);
  const res = await apiPost('/api/maps/load', { name });
  if (!res || !res.success) {
    showToast((res && res.message) || `Failed to load "${name}"`);
    return;
  }
  state.previewingMapName = null;
  const banner = $('preview-banner');
  if (banner) banner.classList.add('hidden');
  state.activeMapName = res.name || name;
  state.places = res.places || {};
  state.mapVersion = typeof res.version === 'number' ? res.version : state.mapVersion + 1;
  if (res.meta && res.image) {
    applyMapFrame(res.meta, res.image, true);
  }
  renderPlaces();
  renderStationSelects();
  renderSavedMaps();
  showToast(res.message || `Loaded "${name}"`);
}

// -----------------------------------------------------------------
// Tab Switching & UI Controls
// -----------------------------------------------------------------
function syncModeButtons() {
  const navBtn = $('btn-mode-nav');
  const mapBtn = $('btn-mode-map');
  if (navBtn) navBtn.classList.toggle('active', state.mode === 'navigation');
  if (mapBtn) mapBtn.classList.toggle('active', state.mode === 'mapping');
}

function setMapTool(tool) {
  state.mapTool = tool;
  const mapBtns = {
    goal: $('tool-goal'),
    pan: $('tool-pan'),
    start: $('tool-start')
  };
  Object.entries(mapBtns).forEach(([k, el]) => {
    if (el) el.classList.toggle('active', k === tool);
  });
}

function setupControls() {
  // Bottom 4-Tab Navigation
  const tabs = document.querySelectorAll('.nav-tab');
  const panels = document.querySelectorAll('.tab-panel');
  tabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const targetId = tab.dataset.tab;
      tabs.forEach((t) => {
        const isAct = t === tab;
        t.classList.toggle('active', isAct);
        t.setAttribute('aria-selected', isAct ? 'true' : 'false');
      });
      panels.forEach((p) => {
        p.classList.toggle('active', p.id === targetId);
      });
      if (targetId === 'tab-bot') {
        refreshWifiInfo();
        pollSavedMaps();
      }
    });
  });

  // Emergency Stop
  const btnEstop = $('btn-estop');
  if (btnEstop) {
    btnEstop.addEventListener('click', () => triggerEmergencyStop(true));
  }

  // Clear Fault (top pill & bot tab button)
  const clearFaultAction = async () => {
    vibrateDevice(25);
    const res = await apiPost('/api/clear_fault');
    showToast((res && res.message) || 'Fault cleared');
    pollStatus();
  };
  const faultPill = $('btn-fault-pill');
  if (faultPill) faultPill.addEventListener('click', clearFaultAction);
  const faultBtn = $('btn-clear-fault-card');
  if (faultBtn) faultBtn.addEventListener('click', clearFaultAction);

  // Connection Badge -> Host Quick-Edit Modal
  const connBadge = $('btn-conn-badge');
  const hostModal = $('host-modal');
  const modalInput = $('modal-host-input');
  if (connBadge && hostModal) {
    connBadge.addEventListener('click', () => {
      if (modalInput) modalInput.value = state.baseUrl;
      hostModal.classList.remove('hidden');
    });
  }
  const btnModalCancel = $('btn-modal-cancel');
  if (btnModalCancel && hostModal) {
    btnModalCancel.addEventListener('click', () => hostModal.classList.add('hidden'));
  }
  const btnModalSave = $('btn-modal-save');
  if (btnModalSave && hostModal && modalInput) {
    btnModalSave.addEventListener('click', () => {
      saveBaseUrl(modalInput.value);
      hostModal.classList.add('hidden');
    });
  }
  const modalChipAp = $('modal-chip-ap');
  if (modalChipAp && modalInput) {
    modalChipAp.addEventListener('click', () => {
      modalInput.value = DEFAULT_BOT_HOST;
    });
  }
  if (hostModal) {
    hostModal.addEventListener('click', (e) => {
      if (e.target === hostModal) hostModal.classList.add('hidden');
    });
  }

  // Map Tools & Floating Zoom/Recenter/Fit
  const toolGoal = $('tool-goal');
  const toolPan = $('tool-pan');
  const toolStart = $('tool-start');
  if (toolGoal) toolGoal.addEventListener('click', () => setMapTool('goal'));
  if (toolPan) toolPan.addEventListener('click', () => setMapTool('pan'));
  if (toolStart) toolStart.addEventListener('click', () => setMapTool('start'));

  const btnZoomIn = $('btn-zoom-in');
  const btnZoomOut = $('btn-zoom-out');
  const btnRecenter = $('btn-recenter');
  const btnFit = $('btn-fit');
  if (btnZoomIn) {
    btnZoomIn.addEventListener('click', () => {
      const { w, h } = getCanvasSize();
      zoomAtPoint(1.3, w / 2, h / 2);
    });
  }
  if (btnZoomOut) {
    btnZoomOut.addEventListener('click', () => {
      const { w, h } = getCanvasSize();
      zoomAtPoint(1 / 1.3, w / 2, h / 2);
    });
  }
  if (btnRecenter) btnRecenter.addEventListener('click', centerOnRobot);
  if (btnFit) btnFit.addEventListener('click', fitMapToView);

  // Preview Banner
  const btnPrevLoad = $('btn-preview-load');
  const btnPrevExit = $('btn-preview-exit');
  if (btnPrevLoad) {
    btnPrevLoad.addEventListener('click', () => {
      if (state.previewingMapName) loadSavedMap(state.previewingMapName);
    });
  }
  if (btnPrevExit) btnPrevExit.addEventListener('click', exitPreviewMode);

  // Drive Tab: Mode Toggle
  const btnModeNav = $('btn-mode-nav');
  const btnModeMap = $('btn-mode-map');
  if (btnModeNav) {
    btnModeNav.addEventListener('click', async () => {
      vibrateDevice(15);
      state.mode = 'navigation';
      syncModeButtons();
      await apiPost('/api/mode', { mode: 'navigation' });
      showToast('Navigation mode');
    });
  }
  if (btnModeMap) {
    btnModeMap.addEventListener('click', async () => {
      vibrateDevice(15);
      state.mode = 'mapping';
      syncModeButtons();
      await apiPost('/api/mode', { mode: 'mapping' });
      showToast('Mapping mode');
    });
  }

  // Drive Tab: Save Map
  const btnSaveMap = $('btn-save-map');
  if (btnSaveMap) {
    btnSaveMap.addEventListener('click', async () => {
      vibrateDevice(20);
      const inp = $('input-map-name');
      const fb = $('save-map-feedback');
      const name = (inp ? inp.value.trim() : '') || 'room';
      if (fb) fb.textContent = 'Saving...';
      const res = await apiPost('/api/save_map', { name });
      const msg = (res && res.message) || (res && res.success ? `Saved "${name}"` : 'Save failed');
      if (fb) {
        fb.textContent = msg;
        setTimeout(() => { fb.textContent = ''; }, 3500);
      }
      showToast(msg);
      if (res && res.success) pollSavedMaps();
    });
  }

  // Places Tab: Go to Home
  const btnGoHome = $('btn-go-home');
  if (btnGoHome) {
    btnGoHome.addEventListener('click', async () => {
      vibrateDevice(20);
      let homeName = null;
      for (const [name, p] of Object.entries(state.places)) {
        if (p && p.is_home) {
          homeName = name;
          break;
        }
      }
      if (!homeName) {
        showToast('No Home station saved yet');
        return;
      }
      const res = await apiPost('/api/navigate', { place: homeName });
      if (res && res.success) {
        showToast(`Returning to ${homeName}`);
      } else {
        showToast((res && res.message) || 'Cannot navigate to Home');
      }
    });
  }

  // Places Tab: Preset Chips
  document.querySelectorAll('.chip-btn[data-preset]').forEach((chip) => {
    chip.addEventListener('click', () => {
      const inp = $('input-place-name');
      const chk = $('chk-is-home');
      if (inp) inp.value = chip.dataset.preset || '';
      if (chk) chk.checked = chip.dataset.presetHome === 'true';
    });
  });

  // Places Tab: Save Current Pose
  const btnSavePlace = $('btn-save-place');
  if (btnSavePlace) {
    btnSavePlace.addEventListener('click', async () => {
      vibrateDevice(20);
      const inp = $('input-place-name');
      const chk = $('chk-is-home');
      const name = inp ? inp.value.trim() : '';
      if (!name) {
        showToast('Enter a place name first');
        return;
      }
      const res = await apiPost('/api/places/save', {
        name,
        x: state.pose.x || 0.0,
        y: state.pose.y || 0.0,
        yaw: state.pose.yaw || 0.0,
        is_home: !!(chk && chk.checked)
      });
      if (res && res.success) {
        if (inp) inp.value = '';
        if (chk) chk.checked = false;
        showToast(`Saved "${name}"`);
        pollPlaces();
        pollSavedMaps();
      } else {
        showToast((res && res.message) || 'Failed to save place');
      }
    });
  }

  // Delivery Tab
  const btnStartDelivery = $('btn-start-delivery');
  if (btnStartDelivery) {
    btnStartDelivery.addEventListener('click', async () => {
      vibrateDevice(25);
      const selA = $('select-station-a');
      const selB = $('select-station-b');
      const sa = selA ? selA.value : '';
      const sb = selB ? selB.value : '';
      if (!sa || !sb) {
        showToast('Save at least 2 places first');
        return;
      }
      if (sa === sb) {
        showToast('Station A and Station B must be different');
        return;
      }
      const res = await apiPost('/api/delivery/start', { station_a: sa, station_b: sb });
      if (res && res.success) {
        showToast(`Delivery started: ${sa} \u2192 ${sb}`);
      } else {
        showToast((res && res.message) || 'Failed to start delivery');
      }
      pollStatus();
    });
  }

  const btnConfirmPickup = $('btn-confirm-pickup');
  if (btnConfirmPickup) {
    btnConfirmPickup.addEventListener('click', async () => {
      vibrateDevice(40);
      const res = await apiPost('/api/delivery/confirm');
      showToast((res && res.message) || 'Sending to Station B');
      pollStatus();
    });
  }

  const btnCancelDelivery = $('btn-cancel-delivery');
  if (btnCancelDelivery) {
    btnCancelDelivery.addEventListener('click', async () => {
      await triggerEmergencyStop(true);
      pollStatus();
    });
  }

  // Maps & Bot Tab
  const btnRefreshMaps = $('btn-refresh-maps');
  if (btnRefreshMaps) btnRefreshMaps.addEventListener('click', pollSavedMaps);

  const btnOpenWifi = $('btn-open-wifi');
  if (btnOpenWifi) btnOpenWifi.addEventListener('click', openWifiSettings);

  const btnSaveHost = $('btn-save-host');
  const hostInput = $('input-bot-host');
  if (btnSaveHost && hostInput) {
    btnSaveHost.addEventListener('click', () => saveBaseUrl(hostInput.value));
  }

  const chipDefaultHost = $('chip-default-host');
  if (chipDefaultHost && hostInput) {
    chipDefaultHost.addEventListener('click', () => {
      hostInput.value = DEFAULT_BOT_HOST;
      saveBaseUrl(DEFAULT_BOT_HOST);
    });
  }

  const btnSavePin = $('btn-save-pin');
  const pinInput = $('input-pin');
  if (btnSavePin && pinInput) {
    btnSavePin.addEventListener('click', () => {
      const val = pinInput.value.trim();
      setStoredPin(val);
      showToast(val ? 'Control PIN saved' : 'Control PIN cleared');
    });
  }

  setupBleProvisioningUI();
}

// -----------------------------------------------------------------
// Bluetooth (BLE) Wi-Fi Provisioning UI & Native Event Bridge
// -----------------------------------------------------------------
function hasBleBridge() {
  return !!(window.AndroidBridge && typeof window.AndroidBridge.bleScanBot === 'function');
}

function setBleError(msg) {
  const box = $('ble-error-box');
  if (!box) return;
  if (msg) {
    box.textContent = String(msg);
    box.classList.remove('hidden');
  } else {
    box.textContent = '';
    box.classList.add('hidden');
  }
}

function setBleStep(stepNum) {
  state.ble.step = stepNum;
  const p1 = $('ble-step-1');
  const p2 = $('ble-step-2');
  const p3 = $('ble-step-3');
  if (p1) p1.classList.toggle('hidden', stepNum !== 1);
  if (p2) p2.classList.toggle('hidden', stepNum !== 2);
  if (p3) p3.classList.toggle('hidden', stepNum !== 3);

  document.querySelectorAll('#ble-steps .ble-step').forEach((el) => {
    const n = parseInt(el.dataset.bleStep || '1', 10);
    el.classList.toggle('active', n === stepNum);
    el.classList.toggle('done', n < stepNum);
  });
}

function updateBleScanButton() {
  const lbl = $('btn-ble-scan-label');
  const statusLine = $('ble-scan-status');
  if (lbl) {
    lbl.textContent = state.ble.scanning
      ? 'Stop Bluetooth Scan'
      : 'Scan for AMRIL-Setup (Bluetooth)';
  }
  if (statusLine) {
    statusLine.classList.toggle('hidden', !state.ble.scanning);
    if (state.ble.scanning) {
      statusLine.textContent = state.ble.connectingAddress
        ? 'Connecting to AMRIL-Setup...'
        : 'Scanning for AMRIL-Setup...';
    }
  }
}

function openBleModal() {
  const modal = $('ble-modal');
  if (!modal) return;
  vibrateDevice(15);
  state.ble.open = true;
  setBleError('');
  modal.classList.remove('hidden');

  if (state.ble.connected) {
    setBleStep(2);
    requestBleWifiAndStatus();
  } else {
    state.ble.devices = [];
    state.ble.connectingAddress = '';
    state.ble.autoConnectArmed = true;
    renderBleDevices();
    setBleStep(1);
    updateBleScanButton();
  }
}

function closeBleModal() {
  const modal = $('ble-modal');
  if (modal) modal.classList.add('hidden');
  state.ble.open = false;
  try {
    if (state.ble.scanning && window.AndroidBridge && typeof window.AndroidBridge.bleStopScan === 'function') {
      window.AndroidBridge.bleStopScan();
    }
  } catch (_) {}
  state.ble.scanning = false;
  updateBleScanButton();
}

function startBleScan() {
  setBleError('');
  if (!hasBleBridge()) {
    setBleError('Bluetooth setup requires the AMRIL Android App.');
    return;
  }
  if (state.ble.scanning) {
    try {
      window.AndroidBridge.bleStopScan();
    } catch (_) {}
    state.ble.scanning = false;
    updateBleScanButton();
    return;
  }

  state.ble.devices = [];
  state.ble.connectingAddress = '';
  state.ble.autoConnectArmed = true;
  renderBleDevices();
  try {
    window.AndroidBridge.bleScanBot();
  } catch (err) {
    setBleError((err && err.message) || 'Failed to start Bluetooth scan');
  }
}

function connectBleDevice(address) {
  if (!address || !hasBleBridge()) return;
  setBleError('');
  state.ble.connectingAddress = address;
  state.ble.autoConnectArmed = false;
  try {
    if (state.ble.scanning && typeof window.AndroidBridge.bleStopScan === 'function') {
      window.AndroidBridge.bleStopScan();
    }
    window.AndroidBridge.bleConnect(address);
  } catch (err) {
    setBleError((err && err.message) || 'Bluetooth connect failed');
  }
  renderBleDevices();
  updateBleScanButton();
}

function requestBleWifiAndStatus() {
  if (!hasBleBridge()) return;
  const list = $('ble-wifi-list');
  if (list && state.ble.networks.length === 0) {
    list.textContent = '';
    const loading = document.createElement('div');
    loading.className = 'empty-state';
    loading.textContent = 'Scanning Wi-Fi on Raspberry Pi...';
    list.appendChild(loading);
  }
  try {
    window.AndroidBridge.bleRequestStatus();
    window.AndroidBridge.bleScanWifi();
  } catch (_) {}
}

function renderBleDevices() {
  const list = $('ble-device-list');
  if (!list) return;
  list.textContent = '';

  if (!state.ble.devices.length) {
    if (!state.ble.scanning) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.textContent = 'Tap scan above to discover nearby AMRIL-Setup bots.';
      list.appendChild(empty);
    }
    return;
  }

  state.ble.devices.forEach((dev) => {
    const row = document.createElement('div');
    row.className = 'list-item';

    const info = document.createElement('div');
    info.className = 'list-item-info';

    const title = document.createElement('span');
    title.className = 'list-item-title';
    title.textContent = dev.name || 'AMRIL-Setup';

    const sub = document.createElement('span');
    sub.className = 'list-item-sub';
    const rssiTxt = typeof dev.rssi === 'number' ? ` \u00b7 ${dev.rssi} dBm` : '';
    sub.textContent = `${dev.address || ''}${rssiTxt}`;

    info.appendChild(title);
    info.appendChild(sub);

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-row-action btn-row-go';
    btn.textContent = state.ble.connectingAddress === dev.address ? 'Pairing...' : 'Connect';
    btn.disabled = state.ble.connectingAddress === dev.address;
    btn.addEventListener('click', () => connectBleDevice(dev.address));

    row.appendChild(info);
    row.appendChild(btn);
    list.appendChild(row);
  });
}

function createSignalBars(signalPct) {
  const wrap = document.createElement('span');
  wrap.className = 'sig-bars';
  const pct = Math.max(0, Math.min(100, Number(signalPct) || 0));
  const activeBars = pct >= 75 ? 4 : pct >= 50 ? 3 : pct >= 25 ? 2 : 1;
  const heights = [4, 7, 10, 14];
  heights.forEach((h, idx) => {
    const bar = document.createElement('span');
    bar.className = 'sig-bar' + (idx < activeBars ? ' on' : '');
    bar.style.height = `${h}px`;
    wrap.appendChild(bar);
  });
  return wrap;
}

function renderBleWifiList() {
  const list = $('ble-wifi-list');
  if (!list) return;
  list.textContent = '';

  if (!state.ble.networks || state.ble.networks.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = 'No Wi-Fi networks reported yet. Enter SSID manually below or tap Rescan.';
    list.appendChild(empty);
    return;
  }

  state.ble.networks.forEach((net) => {
    const ssid = String(net.ssid || '').trim();
    if (!ssid) return;
    const sec = String(net.sec || '').trim();
    const isSecured = sec !== '' && sec !== '--' && sec.toUpperCase() !== 'NONE' && sec.toUpperCase() !== 'OPEN';
    const signal = typeof net.signal === 'number' ? net.signal : 0;

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ble-wifi-item' + (state.ble.selectedSsid === ssid ? ' selected' : '');

    const left = document.createElement('div');
    left.className = 'ble-wifi-left';

    const nameEl = document.createElement('span');
    nameEl.className = 'ble-wifi-ssid';
    nameEl.textContent = ssid;

    const secEl = document.createElement('span');
    secEl.className = 'ble-wifi-sec';
    secEl.textContent = isSecured ? sec : 'Open Wi-Fi';

    left.appendChild(nameEl);
    left.appendChild(secEl);

    const right = document.createElement('div');
    right.className = 'ble-wifi-right';
    if (isSecured) {
      const lockBadge = document.createElement('span');
      lockBadge.textContent = '\uD83D\uDD12';
      lockBadge.setAttribute('aria-label', 'Secured');
      right.appendChild(lockBadge);
    }
    right.appendChild(createSignalBars(signal));
    const pctEl = document.createElement('span');
    pctEl.textContent = `${signal}%`;
    right.appendChild(pctEl);

    btn.appendChild(left);
    btn.appendChild(right);
    btn.addEventListener('click', () => {
      vibrateDevice(15);
      state.ble.selectedSsid = ssid;
      const ssidInp = $('ble-ssid-input');
      const passInp = $('ble-pass-input');
      if (ssidInp) ssidInp.value = ssid;
      renderBleWifiList();
      if (passInp && isSecured) passInp.focus();
    });

    list.appendChild(btn);
  });
}

function showBleStep3Progress(title, sub) {
  setBleStep(3);
  const prog = $('ble-progress-view');
  const succ = $('ble-success-view');
  const fail = $('ble-failed-view');
  if (prog) prog.classList.remove('hidden');
  if (succ) succ.classList.add('hidden');
  if (fail) fail.classList.add('hidden');

  const t = $('ble-progress-title');
  const s = $('ble-progress-sub');
  if (t) t.textContent = title || 'Connecting Bot to Wi-Fi...';
  if (s) s.textContent = sub || 'Waiting for Raspberry Pi to obtain an IP address...';
}

function showBleStep3Success(data) {
  state.ble.lastResult = data;
  setBleStep(3);
  const prog = $('ble-progress-view');
  const succ = $('ble-success-view');
  const fail = $('ble-failed-view');
  if (prog) prog.classList.add('hidden');
  if (succ) succ.classList.remove('hidden');
  if (fail) fail.classList.add('hidden');

  const isAp = data.state === 'ap';
  const ip = data.ip || (isAp ? '10.42.0.1' : '');
  const ssid = data.ssid || (isAp ? 'AMRIL-Bot' : '--');
  const dashUrl = data.dashboard_url || (ip ? `http://${ip}:8080` : DEFAULT_BOT_HOST);
  const sshCmd = data.ssh || (ip ? `ssh amril@${ip}` : 'ssh amril@10.42.0.1');

  const titleEl = $('ble-success-title');
  const subEl = $('ble-success-sub');
  if (titleEl) titleEl.textContent = isAp ? 'Bot Hotspot Active!' : 'Bot Connected to Wi-Fi!';
  if (subEl) subEl.textContent = isAp ? 'Join AMRIL-Bot Wi-Fi on your phone' : 'Wi-Fi saved across reboots';

  const resSsid = $('ble-res-ssid');
  const resIp = $('ble-res-ip');
  const resUrl = $('ble-res-url');
  const resSsh = $('ble-res-ssh');
  if (resSsid) resSsid.textContent = ssid;
  if (resIp) resIp.textContent = ip || '--';
  if (resUrl) resUrl.textContent = dashUrl;
  if (resSsh) resSsh.textContent = sshCmd;

  state.ble.lastResult = {
    ...data,
    ip,
    ssid,
    dashboard_url: dashUrl,
    ssh: sshCmd
  };
}

function showBleStep3Failed(errorMsg) {
  setBleStep(3);
  const prog = $('ble-progress-view');
  const succ = $('ble-success-view');
  const fail = $('ble-failed-view');
  if (prog) prog.classList.add('hidden');
  if (succ) succ.classList.add('hidden');
  if (fail) fail.classList.remove('hidden');
  const msgEl = $('ble-failed-msg');
  if (msgEl) msgEl.textContent = errorMsg || 'Wi-Fi connection failed. Check SSID and password.';
}

function handlePiBleMessage(data) {
  if (!data || typeof data !== 'object') return;
  const st = data.state || '';

  if (st === 'scan') {
    state.ble.networks = Array.isArray(data.networks) ? data.networks : [];
    renderBleWifiList();
    return;
  }

  // Update "Pi Current Network" summary on Step 2 whenever status arrives
  if (data.ssid || data.ip) {
    const curCard = $('ble-pi-current');
    const curVal = $('ble-pi-current-val');
    if (curCard && curVal) {
      const label = data.ssid ? `${data.ssid}${data.ip ? ` (${data.ip})` : ''}` : (data.ip || '--');
      curVal.textContent = label;
      curCard.classList.remove('hidden');
    }
  }

  if (st === 'connecting') {
    const target = data.ssid ? `"${data.ssid}"` : 'Wi-Fi';
    showBleStep3Progress(`Connecting Bot to ${target}...`, 'Waiting for IP address from router...');
  } else if (st === 'connected' || st === 'ap') {
    // Only auto-advance to Step 3 success if we are actively provisioning (step 3)
    if (state.ble.step === 3) {
      vibrateDevice(40);
      showBleStep3Success(data);
    }
  } else if (st === 'failed') {
    vibrateDevice(80);
    showBleStep3Failed(data.error || 'Failed to connect to Wi-Fi');
  }
}

window.onBleEvent = function onBleEvent(rawEvent) {
  let evt = rawEvent;
  if (typeof rawEvent === 'string') {
    try {
      evt = JSON.parse(rawEvent);
    } catch (_) {
      return;
    }
  }
  if (!evt || typeof evt !== 'object') return;

  // Support direct Pi JSON messages defensively
  if (!evt.type && evt.state) {
    handlePiBleMessage(evt);
    return;
  }

  const subtitle = $('ble-conn-subtitle');
  switch (evt.type) {
    case 'scan_started':
      state.ble.scanning = true;
      updateBleScanButton();
      break;

    case 'scan_stopped':
      state.ble.scanning = false;
      updateBleScanButton();
      break;

    case 'device_found': {
      const addr = evt.address || '';
      if (!addr) break;
      const existing = state.ble.devices.find((d) => d.address === addr);
      if (existing) {
        existing.rssi = evt.rssi;
        if (evt.name) existing.name = evt.name;
      } else {
        state.ble.devices.push({
          name: evt.name || 'AMRIL-Setup',
          address: addr,
          rssi: evt.rssi
        });
      }
      renderBleDevices();
      // Auto-connect if this is the first AMRIL-Setup device found
      if (state.ble.autoConnectArmed && !state.ble.connectingAddress && !state.ble.connected) {
        connectBleDevice(addr);
      }
      break;
    }

    case 'connecting':
      state.ble.connectingAddress = evt.address || state.ble.connectingAddress;
      if (subtitle) subtitle.textContent = 'Connecting via Bluetooth...';
      updateBleScanButton();
      renderBleDevices();
      break;

    case 'connected':
      state.ble.connected = true;
      state.ble.scanning = false;
      state.ble.connectingAddress = '';
      state.ble.connectedName = evt.name || 'AMRIL-Setup';
      if (subtitle) subtitle.textContent = `Paired with ${state.ble.connectedName}`;
      setBleError('');
      vibrateDevice(25);
      setBleStep(2);
      requestBleWifiAndStatus();
      break;

    case 'disconnected':
      state.ble.connected = false;
      state.ble.connectingAddress = '';
      if (subtitle) subtitle.textContent = 'Bluetooth disconnected';
      if (state.ble.open && state.ble.step === 2) {
        setBleStep(1);
        setBleError('Bluetooth disconnected. Tap scan to reconnect.');
      }
      break;

    case 'message':
      handlePiBleMessage(evt.data);
      break;

    case 'error':
      state.ble.scanning = false;
      state.ble.connectingAddress = '';
      updateBleScanButton();
      renderBleDevices();
      setBleError(evt.message || 'Bluetooth error');
      break;

    default:
      break;
  }
};

function setupBleProvisioningUI() {
  const openBtns = [$('btn-ble-header'), $('btn-ble-offline'), $('btn-ble-settings')].filter(Boolean);
  openBtns.forEach((btn) => btn.addEventListener('click', openBleModal));

  const btnClose = $('btn-ble-close');
  if (btnClose) btnClose.addEventListener('click', closeBleModal);

  const modal = $('ble-modal');
  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeBleModal();
    });
  }

  const btnScan = $('btn-ble-scan');
  if (btnScan) btnScan.addEventListener('click', startBleScan);

  const btnRescanWifi = $('btn-ble-rescan-wifi');
  if (btnRescanWifi) {
    btnRescanWifi.addEventListener('click', () => {
      vibrateDevice(15);
      state.ble.networks = [];
      requestBleWifiAndStatus();
    });
  }

  // Show/hide password toggle
  const btnTogglePass = $('btn-ble-toggle-pass');
  const passInput = $('ble-pass-input');
  const eyeOpen = $('icon-eye-open');
  const eyeClosed = $('icon-eye-closed');
  if (btnTogglePass && passInput) {
    btnTogglePass.addEventListener('click', () => {
      const showing = passInput.type === 'text';
      passInput.type = showing ? 'password' : 'text';
      if (eyeOpen) eyeOpen.classList.toggle('hidden', !showing);
      if (eyeClosed) eyeClosed.classList.toggle('hidden', showing);
      btnTogglePass.setAttribute('aria-label', showing ? 'Show password' : 'Hide password');
    });
  }

  // Connect Bot to Wi-Fi
  const btnConnectWifi = $('btn-ble-connect-wifi');
  if (btnConnectWifi) {
    btnConnectWifi.addEventListener('click', () => {
      setBleError('');
      const ssidInp = $('ble-ssid-input');
      const ssid = ssidInp ? ssidInp.value.trim() : '';
      const pass = passInput ? passInput.value : '';
      if (!ssid) {
        setBleError('Please select or enter a Wi-Fi SSID.');
        return;
      }
      if (!hasBleBridge()) {
        setBleError('Bluetooth bridge unavailable.');
        return;
      }
      vibrateDevice(25);
      showBleStep3Progress(`Connecting Bot to "${ssid}"...`, 'Sending Wi-Fi credentials over Bluetooth...');
      try {
        window.AndroidBridge.bleProvisionWifi(ssid, pass);
      } catch (err) {
        showBleStep3Failed((err && err.message) || 'Failed to send Wi-Fi credentials');
      }
    });
  }

  // Switch to Bot Hotspot
  const btnHotspot = $('btn-ble-hotspot');
  if (btnHotspot) {
    btnHotspot.addEventListener('click', () => {
      if (!hasBleBridge()) {
        setBleError('Bluetooth bridge unavailable.');
        return;
      }
      vibrateDevice(20);
      showBleStep3Progress('Switching to AMRIL-Bot Hotspot...', 'Activating standalone Wi-Fi AP (10.42.0.1)...');
      try {
        window.AndroidBridge.bleSwitchHotspot();
      } catch (err) {
        showBleStep3Failed((err && err.message) || 'Failed to switch to hotspot');
      }
    });
  }

  // Copy SSH command
  const btnCopySsh = $('btn-ble-copy-ssh');
  if (btnCopySsh) {
    btnCopySsh.addEventListener('click', async () => {
      const sshText = (state.ble.lastResult && state.ble.lastResult.ssh) || ($('ble-res-ssh') && $('ble-res-ssh').textContent) || '';
      if (!sshText) return;
      vibrateDevice(15);
      try {
        if (window.AndroidBridge && typeof window.AndroidBridge.copyToClipboard === 'function') {
          window.AndroidBridge.copyToClipboard(sshText);
          showToast('Copied SSH command');
          return;
        }
      } catch (_) {}
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(sshText);
          showToast('Copied SSH command');
          return;
        }
      } catch (_) {}
      showToast(sshText);
    });
  }

  // Connect App to Bot Now
  const btnApplyBot = $('btn-ble-apply-bot');
  if (btnApplyBot) {
    btnApplyBot.addEventListener('click', () => {
      vibrateDevice(25);
      const url = (state.ble.lastResult && state.ble.lastResult.dashboard_url) || DEFAULT_BOT_HOST;
      try {
        if (window.AndroidBridge && typeof window.AndroidBridge.bleDisconnect === 'function') {
          window.AndroidBridge.bleDisconnect();
        }
      } catch (_) {}
      state.ble.connected = false;
      closeBleModal();
      saveBaseUrl(url);
    });
  }

  // Back / Retry buttons on Step 3
  const backToWifi = () => {
    setBleError('');
    setBleStep(2);
    requestBleWifiAndStatus();
  };
  const btnBackWifi = $('btn-ble-back-wifi');
  if (btnBackWifi) btnBackWifi.addEventListener('click', backToWifi);
  const btnRetryWifi = $('btn-ble-retry-wifi');
  if (btnRetryWifi) btnRetryWifi.addEventListener('click', backToWifi);
}

// -----------------------------------------------------------------
// Tactile Dead-Man D-Pad (haptic 20ms, zero text selection/contextmenu)
// -----------------------------------------------------------------
function setupDpad() {
  const buttons = ['dpad-fwd', 'dpad-left', 'dpad-right', 'dpad-rev']
    .map((id) => $(id))
    .filter(Boolean);

  buttons.forEach((btn) => {
    const lin = parseFloat(btn.dataset.lin || '0');
    const ang = parseFloat(btn.dataset.ang || '0');

    const startDrive = (e) => {
      e.preventDefault();
      if (state.stopping) return;
      vibrateDevice(20);
      btn.classList.add('pressed');
      clearManualDriveTimer();
      apiPost('/api/drive', { linear: lin, angular: ang });
      state.manualDriveTimer = setInterval(() => {
        if (state.stopping) {
          clearManualDriveTimer();
          btn.classList.remove('pressed');
          return;
        }
        apiPost('/api/drive', { linear: lin, angular: ang });
      }, 100);
    };

    const stopDrive = (e) => {
      e.preventDefault();
      btn.classList.remove('pressed');
      if (state.manualDriveTimer === null && !state.stopping) return;
      triggerEmergencyStop(false);
    };

    btn.addEventListener('contextmenu', (e) => e.preventDefault());
    btn.addEventListener('touchstart', startDrive, { passive: false });
    btn.addEventListener('touchend', stopDrive, { passive: false });
    btn.addEventListener('touchcancel', stopDrive, { passive: false });
    btn.addEventListener('mousedown', startDrive);
    btn.addEventListener('mouseup', stopDrive);
    btn.addEventListener('mouseleave', stopDrive);
  });

  const btnDpadStop = $('dpad-stop');
  if (btnDpadStop) {
    btnDpadStop.addEventListener('contextmenu', (e) => e.preventDefault());
    btnDpadStop.addEventListener('click', () => triggerEmergencyStop(true));
  }

  // Safety halt when app loses focus or goes to background
  window.addEventListener('blur', () => {
    if (state.manualDriveTimer !== null) triggerEmergencyStop(false);
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && state.manualDriveTimer !== null) {
      triggerEmergencyStop(false);
    } else if (!document.hidden) {
      refreshWifiInfo();
    }
  });
}

// -----------------------------------------------------------------
// Map Canvas Touch & Pointer Gestures (Pinch-Zoom, Pan, Heading Drag)
// -----------------------------------------------------------------
function setupCanvasGestures() {
  if (!canvas) return;

  const getLocalPos = (clientX, clientY) => {
    const rect = canvas.getBoundingClientRect();
    return { x: clientX - rect.left, y: clientY - rect.top };
  };

  const beginSingleDrag = (sx, sy) => {
    const world = screenToWorld(sx, sy);
    state.gesture.active = true;
    state.gesture.startX = sx;
    state.gesture.startY = sy;
    state.gesture.curX = sx;
    state.gesture.curY = sy;
    state.gesture.startWorld = world;
    state.gesture.curWorld = world;

    if (state.mapTool === 'pan') {
      state.gesture.mode = 'pan';
    } else {
      state.gesture.mode = 'arrow';
      const hud = $('goal-hud');
      const hudText = $('goal-hud-text');
      if (hud) hud.classList.remove('hidden');
      if (hudText) {
        hudText.textContent = state.mapTool === 'start'
          ? 'Drag to set AMCL start heading'
          : 'Drag to set goal heading, release to send';
      }
    }
  };

  const moveSingleDrag = (sx, sy) => {
    if (!state.gesture.active) return;
    if (state.gesture.mode === 'pan') {
      state.view.offsetX += sx - state.gesture.curX;
      state.view.offsetY += sy - state.gesture.curY;
    }
    state.gesture.curX = sx;
    state.gesture.curY = sy;
    state.gesture.curWorld = screenToWorld(sx, sy);
  };

  const finishSingleDrag = async () => {
    if (!state.gesture.active) return;
    const mode = state.gesture.mode;
    const sw = state.gesture.startWorld;
    const cw = state.gesture.curWorld;
    const dragDist = Math.hypot(state.gesture.curX - state.gesture.startX, state.gesture.curY - state.gesture.startY);

    state.gesture.active = false;
    state.gesture.mode = null;
    const hud = $('goal-hud');
    if (hud) hud.classList.add('hidden');

    if (mode !== 'arrow' || !sw || !cw) return;

    const yaw = dragDist > 10 ? Math.atan2(cw.y - sw.y, cw.x - sw.x) : 0.0;
    vibrateDevice(20);

    if (state.mapTool === 'goal') {
      const res = await apiPost('/api/navigate', { x: sw.x, y: sw.y, yaw });
      if (res && res.success) {
        showToast('Goal dispatched');
      } else {
        showToast((res && res.message) || 'Cannot navigate');
      }
    } else if (state.mapTool === 'start') {
      const res = await apiPost('/api/initialpose', { x: sw.x, y: sw.y, yaw });
      showToast((res && res.message) || 'Start pose updated');
      setMapTool('goal');
    }
  };

  // Touch events (1-finger Goal/Pan, 2-finger Pinch-Zoom + Pan)
  canvas.addEventListener('touchstart', (e) => {
    e.preventDefault();
    if (e.touches.length === 1) {
      const p = getLocalPos(e.touches[0].clientX, e.touches[0].clientY);
      beginSingleDrag(p.x, p.y);
    } else if (e.touches.length === 2) {
      const hud = $('goal-hud');
      if (hud) hud.classList.add('hidden');
      const p0 = getLocalPos(e.touches[0].clientX, e.touches[0].clientY);
      const p1 = getLocalPos(e.touches[1].clientX, e.touches[1].clientY);
      state.gesture.active = true;
      state.gesture.mode = 'pinch';
      state.gesture.pinchDist = Math.hypot(p1.x - p0.x, p1.y - p0.y);
      state.gesture.pinchMidX = (p0.x + p1.x) / 2;
      state.gesture.pinchMidY = (p0.y + p1.y) / 2;
    }
  }, { passive: false });

  canvas.addEventListener('touchmove', (e) => {
    e.preventDefault();
    if (e.touches.length === 1 && state.gesture.mode !== 'pinch') {
      const p = getLocalPos(e.touches[0].clientX, e.touches[0].clientY);
      moveSingleDrag(p.x, p.y);
    } else if (e.touches.length === 2) {
      const p0 = getLocalPos(e.touches[0].clientX, e.touches[0].clientY);
      const p1 = getLocalPos(e.touches[1].clientX, e.touches[1].clientY);
      const dist = Math.hypot(p1.x - p0.x, p1.y - p0.y);
      const midX = (p0.x + p1.x) / 2;
      const midY = (p0.y + p1.y) / 2;

      if (state.gesture.pinchDist > 10 && dist > 10) {
        state.view.offsetX += midX - state.gesture.pinchMidX;
        state.view.offsetY += midY - state.gesture.pinchMidY;
        zoomAtPoint(dist / state.gesture.pinchDist, midX, midY);
      }
      state.gesture.pinchDist = dist;
      state.gesture.pinchMidX = midX;
      state.gesture.pinchMidY = midY;
    }
  }, { passive: false });

  canvas.addEventListener('touchend', (e) => {
    e.preventDefault();
    if (e.touches.length === 0) {
      if (state.gesture.mode === 'pinch') {
        state.gesture.active = false;
        state.gesture.mode = null;
      } else {
        finishSingleDrag();
      }
    }
  }, { passive: false });

  canvas.addEventListener('touchcancel', () => {
    state.gesture.active = false;
    state.gesture.mode = null;
    const hud = $('goal-hud');
    if (hud) hud.classList.add('hidden');
  });

  // Mouse support for desktop testing
  canvas.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    const p = getLocalPos(e.clientX, e.clientY);
    beginSingleDrag(p.x, p.y);
  });
  window.addEventListener('mousemove', (e) => {
    if (!state.gesture.active) return;
    const p = getLocalPos(e.clientX, e.clientY);
    moveSingleDrag(p.x, p.y);
  });
  window.addEventListener('mouseup', () => {
    if (state.gesture.active) finishSingleDrag();
  });
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const p = getLocalPos(e.clientX, e.clientY);
    zoomAtPoint(e.deltaY < 0 ? 1.15 : 0.87, p.x, p.y);
  }, { passive: false });
}

// -----------------------------------------------------------------
// 2D SLAM Map Rendering Loop
// -----------------------------------------------------------------
function renderLoop() {
  try {
    renderMap();
  } catch (_) {}
  requestAnimationFrame(renderLoop);
}

function renderMap() {
  if (!ctx || !canvas) return;
  const { w, h } = getCanvasSize();
  ctx.clearRect(0, 0, w, h);

  // Subtle background grid
  ctx.save();
  ctx.strokeStyle = 'rgba(148, 163, 184, 0.06)';
  ctx.lineWidth = 1;
  for (let x = 0; x < w; x += 36) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }
  for (let y = 0; y < h; y += 36) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }
  ctx.restore();

  // Occupancy Grid Map Image
  if (state.mapImageLoaded && state.mapImage && state.mapMeta) {
    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.translate(state.view.offsetX, state.view.offsetY);
    ctx.scale(state.view.scale, state.view.scale);
    ctx.drawImage(state.mapImage, 0, 0);
    ctx.restore();
  }

  // Green Planned Path
  if (!state.previewingMapName && state.plan && state.plan.length > 1) {
    ctx.save();
    ctx.strokeStyle = '#22c55e';
    ctx.lineWidth = 3;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    state.plan.forEach((pt, idx) => {
      const px = typeof pt.x === 'number' ? pt.x : pt[0];
      const py = typeof pt.y === 'number' ? pt.y : pt[1];
      const { sx, sy } = worldToScreen(px, py);
      if (idx === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    });
    ctx.stroke();
    ctx.restore();
  }

  // Saved Place Pins
  ctx.save();
  for (const [name, p] of Object.entries(state.places)) {
    const { sx, sy } = worldToScreen(p.x, p.y);
    ctx.beginPath();
    ctx.arc(sx, sy, 6.5, 0, Math.PI * 2);
    ctx.fillStyle = p.is_home ? '#a855f7' : '#f59e0b';
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 2;
    ctx.fill();
    ctx.stroke();

    ctx.font = 'bold 11px Roboto, sans-serif';
    ctx.fillStyle = '#f8fafc';
    ctx.shadowColor = 'rgba(0, 0, 0, 0.85)';
    ctx.shadowBlur = 4;
    ctx.fillText(name, sx + 9, sy + 4);
    ctx.shadowBlur = 0;
  }
  ctx.restore();

  // Robot Pose Arrow
  if (!state.previewingMapName && state.pose) {
    drawRobot(state.pose.x || 0, state.pose.y || 0, state.pose.yaw || 0);
  }

  // Goal / Start Heading Drag Arrow
  if (state.gesture.active && state.gesture.mode === 'arrow') {
    const color = state.mapTool === 'start' ? '#22c55e' : '#38bdf8';
    const x0 = state.gesture.startX;
    const y0 = state.gesture.startY;
    const x1 = state.gesture.curX;
    const y1 = state.gesture.curY;

    ctx.save();
    ctx.beginPath();
    ctx.arc(x0, y0, 6, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();

    ctx.beginPath();
    ctx.moveTo(x0, y0);
    ctx.lineTo(x1, y1);
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    ctx.stroke();

    const angle = Math.atan2(y1 - y0, x1 - x0);
    const headLen = 12;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x1 - headLen * Math.cos(angle - 0.42), y1 - headLen * Math.sin(angle - 0.42));
    ctx.lineTo(x1 - headLen * Math.cos(angle + 0.42), y1 - headLen * Math.sin(angle + 0.42));
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
    ctx.restore();
  }
}

function drawRobot(wx, wy, yaw) {
  const { sx, sy } = worldToScreen(wx, wy);
  const res = state.mapMeta ? state.mapMeta.resolution : 0.05;
  const r = Math.max((0.15 / (res || 0.05)) * state.view.scale, 13);

  ctx.save();
  ctx.translate(sx, sy);

  // Outer glow
  ctx.beginPath();
  ctx.arc(0, 0, r + 4, 0, Math.PI * 2);
  ctx.fillStyle = state.tofTriggered ? 'rgba(239, 68, 68, 0.35)' : 'rgba(56, 189, 248, 0.25)';
  ctx.fill();

  // Chassis
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, Math.PI * 2);
  ctx.fillStyle = state.tofTriggered ? '#ef4444' : '#0284c7';
  ctx.strokeStyle = '#f8fafc';
  ctx.lineWidth = 2.5;
  ctx.fill();
  ctx.stroke();

  // Heading Arrow (-yaw for inverted canvas Y)
  const screenAngle = -yaw;
  const tipX = Math.cos(screenAngle) * (r * 1.45);
  const tipY = Math.sin(screenAngle) * (r * 1.45);

  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(tipX, tipY);
  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 3;
  ctx.stroke();

  const headLen = 8;
  ctx.beginPath();
  ctx.moveTo(tipX, tipY);
  ctx.lineTo(tipX - headLen * Math.cos(screenAngle - 0.45), tipY - headLen * Math.sin(screenAngle - 0.45));
  ctx.lineTo(tipX - headLen * Math.cos(screenAngle + 0.45), tipY - headLen * Math.sin(screenAngle + 0.45));
  ctx.closePath();
  ctx.fillStyle = '#ffffff';
  ctx.fill();

  ctx.restore();
}

// -----------------------------------------------------------------
// Bootstrap
// -----------------------------------------------------------------
window.addEventListener('DOMContentLoaded', () => {
  loadSettings();
  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);

  setupControls();
  setupDpad();
  setupCanvasGestures();
  refreshWifiInfo();

  pollStatus();
  setInterval(pollStatus, 350);
  pollMap();
  setInterval(pollMap, 500);
  pollPlaces();
  setInterval(pollPlaces, 3500);
  pollSavedMaps();
  setInterval(pollSavedMaps, 5000);
  setInterval(refreshWifiInfo, 5000);

  if (ctx) {
    requestAnimationFrame(renderLoop);
  }
});
