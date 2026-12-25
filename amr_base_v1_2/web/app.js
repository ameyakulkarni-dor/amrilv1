/**
 * AMRIL V1.2 - Mission Control Frontend
 * Lightweight, zero-dependency, works completely offline on Pi 4 Wi-Fi.
 * V1.2 Improvements:
 *  - Versioned map polling with Cache-Control no-store (Hiccup #1)
 *  - Saved Maps list with offline Preview & Load into Nav2 (Hiccup #2)
 *  - Bulletproof Emergency STOP: clears D-pad timer, sets stopping guard, retries 3x without PIN (Hiccup #4)
 *  - Safe DOM API construction (createElement/textContent only) + optional X-AMRIL-Pin auth (V1.1 security preserved)
 */

// Helper to safely bind event listeners without throwing if element is missing
function on(idOrEl, event, handler, options) {
  const el = typeof idOrEl === 'string' ? document.getElementById(idOrEl) : idOrEl;
  if (el) {
    el.addEventListener(event, handler, options);
  }
}

// Application State
const state = {
  mode: 'navigation',          // 'navigation' | 'mapping'
  activeTool: 'navigate',      // 'navigate' | 'startpose' | 'area'
  status: 'Ready',
  pose: { x: 0.0, y: 0.0, yaw: 0.0 },
  poseHistory: [],
  plan: [],
  distanceRemaining: 0.0,
  targetName: '',
  tofTriggered: false,
  latchedFault: false,
  places: {},
  activeMapName: 'room',
  savedMaps: [],
  previewingMapName: null,     // non-null while viewing a saved map preview
  mapMeta: null,
  mapImage: null,
  mapImageLoaded: false,
  mapVersion: 0,
  deliveryState: { active: false, step: 'IDLE', station_a: '', station_b: '', message: '' },

  // Viewport Transform (Pan & Zoom)
  view: {
    scale: 12.0,
    offsetX: 0,
    offsetY: 0,
    autoCenter: true
  },

  // Mouse / Touch Interaction State
  drag: {
    isDragging: false,
    mode: null,                // 'pan' | 'arrow' | 'rect'
    startX: 0,
    startY: 0,
    curX: 0,
    curY: 0,
    startWorld: null,
    curWorld: null
  },

  selectedArea: null,
  lastClickedWorld: null,
  manualDriveTimer: null,
  stopping: false,             // Emergency STOP guard blocking pending D-pad intervals
  stopGuardTimer: null
};

let hasAutoFitted = false;

// DOM Elements
const canvas = document.getElementById('mapCanvas');
const ctx = canvas ? canvas.getContext('2d') : null;
const container = document.getElementById('canvas-container');

const btnModeNav = document.getElementById('btn-mode-nav');
const btnModeMap = document.getElementById('btn-mode-map');
const btnToolNav = document.getElementById('btn-tool-navigate');
const btnToolStart = document.getElementById('btn-tool-startpose');
const btnToolArea = document.getElementById('btn-tool-area');
const btnRecenter = document.getElementById('btn-recenter');
const btnGlobalStop = document.getElementById('btn-global-stop');

const modeBadge = document.getElementById('mode-badge');
const connBadge = document.getElementById('conn-badge');
const tofBadge = document.getElementById('tof-badge');

const statusText = document.getElementById('status-text');
const poseText = document.getElementById('pose-text');
const distText = document.getElementById('dist-text');
const overlayCoords = document.getElementById('overlay-coords');
const overlayDist = document.getElementById('overlay-dist');

const panelMapping = document.getElementById('panel-mapping');
const panelNav = document.getElementById('panel-navigation');
const placesList = document.getElementById('places-list');
const savedMapsList = document.getElementById('saved-maps-list');
const savedMapsFeedback = document.getElementById('saved-maps-feedback');
const previewBanner = document.getElementById('preview-banner');
const previewMapNameEl = document.getElementById('preview-map-name');

const selectStationA = document.getElementById('select-station-a');
const selectStationB = document.getElementById('select-station-b');
const areaPrompt = document.getElementById('area-prompt');
const areaDims = document.getElementById('area-dims');
const goalHud = document.getElementById('goal-hud');
const goalHudText = document.getElementById('goal-hud-text');

const deliverySetup = document.getElementById('delivery-setup');
const deliveryActiveCard = document.getElementById('delivery-active-card');
const deliveryStepBadge = document.getElementById('delivery-step-badge');
const deliveryStatusMsg = document.getElementById('delivery-status-msg');
const btnConfirmPickup = document.getElementById('btn-confirm-pickup');

// Initialize
window.addEventListener('DOMContentLoaded', () => {
  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);

  setupControls();
  setupDpad();
  setupCanvasEvents();
  setupPWA();

  // Polling loops
  pollStatus();
  setInterval(pollStatus, 300);
  pollMap();
  setInterval(pollMap, 500);
  pollPlaces();
  setInterval(pollPlaces, 3500);
  pollSavedMaps();
  setInterval(pollSavedMaps, 5000);

  if (ctx) {
    requestAnimationFrame(renderLoop);
  }
});

function resizeCanvas() {
  if (!canvas || !container) return;
  canvas.width = container.clientWidth || 800;
  canvas.height = container.clientHeight || 600;
}

// -----------------------------------------------------------------
// Coordinate Conversions (Safe with fallback for all origin shapes)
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
  const sx = u * state.view.scale + state.view.offsetX;
  const sy = v * state.view.scale + state.view.offsetY;
  return { sx, sy };
}

// -----------------------------------------------------------------
// Network API Calls (with optional X-AMRIL-Pin auth & no-store cache)
// -----------------------------------------------------------------
function getStoredPin() {
  try {
    return sessionStorage.getItem('amril_pin') || '';
  } catch (_) {
    return '';
  }
}

function setStoredPin(pin) {
  try {
    if (pin) sessionStorage.setItem('amril_pin', pin);
    else sessionStorage.removeItem('amril_pin');
  } catch (_) {}
}

async function apiPost(endpoint, data = {}, _retried = false) {
  try {
    const headers = { 'Content-Type': 'application/json' };
    const pin = getStoredPin();
    if (pin && endpoint !== '/api/stop') {
      headers['X-AMRIL-Pin'] = pin;
    }
    const res = await fetch(endpoint, {
      method: 'POST',
      headers,
      cache: 'no-store',
      body: JSON.stringify(data)
    });
    if (res.status === 401 && !_retried && endpoint !== '/api/stop') {
      const entered = window.prompt('AMRIL control PIN required:');
      if (entered && entered.trim()) {
        setStoredPin(entered.trim());
        return apiPost(endpoint, data, true);
      }
      setStoredPin('');
    }
    return await res.json();
  } catch (err) {
    console.warn(`API POST ${endpoint} failed:`, err);
    return { success: false, message: err.message };
  }
}

async function apiGet(endpoint) {
  try {
    const res = await fetch(endpoint, { cache: 'no-store' });
    return await res.json();
  } catch (err) {
    console.warn(`API GET ${endpoint} failed:`, err);
    return null;
  }
}

// -----------------------------------------------------------------
// Bulletproof Emergency STOP (Hiccup #4)
// -----------------------------------------------------------------
function clearManualDriveTimer() {
  if (state.manualDriveTimer !== null) {
    clearInterval(state.manualDriveTimer);
    state.manualDriveTimer = null;
  }
}

async function triggerEmergencyStop() {
  // 1. Immediately halt any D-pad repeat interval and block pending callbacks
  clearManualDriveTimer();
  state.stopping = true;
  if (state.stopGuardTimer !== null) {
    clearTimeout(state.stopGuardTimer);
  }
  state.stopGuardTimer = setTimeout(() => {
    state.stopping = false;
    state.stopGuardTimer = null;
  }, 500);

  state.status = 'STOPPED';
  if (statusText) statusText.textContent = 'EMERGENCY STOP TRIGGERED';

  // 2. Send /api/stop WITHOUT PIN, retrying up to 3 times if fetch fails
  let lastErr = '';
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const res = await fetch('/api/stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        cache: 'no-store',
        body: '{}'
      });
      if (res.ok) {
        const body = await res.json().catch(() => ({ success: true }));
        if (body && body.success !== false) {
          if (statusText) statusText.textContent = 'EMERGENCY STOP CONFIRMED';
          return body;
        }
      }
      lastErr = `HTTP ${res.status}`;
    } catch (err) {
      lastErr = err && err.message ? err.message : 'Network error';
    }
    if (attempt < 3) {
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
  }

  if (statusText) statusText.textContent = `STOP RETRY FAILED (${lastErr})`;
  return { success: false, message: lastErr };
}

// -----------------------------------------------------------------
// Map Display Helper (Live & Saved Preview)
// -----------------------------------------------------------------
function applyMapFrame(meta, imageSrc, forceFit = false) {
  if (!meta || !imageSrc) return;
  state.mapMeta = meta;
  if (!state.mapImage) {
    state.mapImage = new Image();
  }
  state.mapImage.onload = () => {
    state.mapImageLoaded = true;
    if (forceFit || !hasAutoFitted) {
      fitMapToView();
      hasAutoFitted = true;
    }
  };
  state.mapImage.src = imageSrc;
}

function exitPreviewMode() {
  state.previewingMapName = null;
  if (previewBanner) previewBanner.classList.add('hidden');
  state.mapVersion = 0; // Force next pollMap to fetch current live/active map
  pollMap();
  pollPlaces();
}

// -----------------------------------------------------------------
// Polling Loops
// -----------------------------------------------------------------
async function pollStatus() {
  const data = await apiGet('/api/status');
  const offlineBanner = document.getElementById('offline-wifi-banner');
  if (!data) {
    if (connBadge) {
      connBadge.textContent = 'OFFLINE';
      connBadge.className = 'badge badge-offline';
    }
    if (offlineBanner) offlineBanner.classList.remove('hidden');
    return;
  }
  if (offlineBanner) offlineBanner.classList.add('hidden');
  if (connBadge) {
    connBadge.textContent = 'CONNECTED';
    connBadge.className = 'badge badge-online';
  }

  state.pose = data.pose || state.pose;
  state.status = data.goal_status || 'Ready';
  state.distanceRemaining = data.distance_remaining || 0.0;
  state.targetName = data.active_target || data.target_name || '';
  state.plan = data.plan || data.planned_path || [];
  state.tofTriggered = !!data.tof_obstacle;
  state.latchedFault = !!data.fault;

  if (data.current_map && data.current_map !== state.activeMapName) {
    state.activeMapName = data.current_map;
    const lbl = document.getElementById('lbl-active-map');
    if (lbl) lbl.textContent = state.activeMapName;
    renderSavedMapsList();
  }

  if (data.delivery) {
    state.deliveryState = data.delivery;
    updateDeliveryUI();
  }

  // Update UI Elements
  if (statusText) {
    statusText.textContent = state.status + (state.targetName ? ` (${state.targetName})` : '');
  }
  if (poseText && state.pose) {
    const deg = ((state.pose.yaw || 0.0) * 180 / Math.PI).toFixed(1);
    poseText.textContent = `x=${(state.pose.x || 0).toFixed(2)}, y=${(state.pose.y || 0).toFixed(2)}, \u03b8=${deg}\u00b0`;
  }
  if (distText) {
    distText.textContent = `${(state.distanceRemaining || 0.0).toFixed(2)} m`;
  }
  if (overlayDist) {
    overlayDist.textContent = `Dist: ${(state.distanceRemaining || 0.0).toFixed(2)} m`;
  }

  if (tofBadge) {
    if (state.tofTriggered) {
      tofBadge.classList.remove('hidden');
    } else {
      tofBadge.classList.add('hidden');
    }
  }

  const navBadge = document.getElementById('nav-badge');
  if (navBadge) {
    if (data.nav_ready) {
      navBadge.textContent = 'NAV: READY';
      navBadge.className = 'badge badge-online';
    } else {
      navBadge.textContent = 'NAV: STARTING...';
      navBadge.className = 'badge badge-step badge-tof';
    }
  }

  const faultRibbon = document.getElementById('fault-ribbon');
  if (faultRibbon) {
    faultRibbon.style.display = state.latchedFault ? 'flex' : 'none';
  }

  // Auto-center on robot once at startup when both pose and map are available
  if (state.view.autoCenter && state.mapMeta && state.pose) {
    centerOnRobot();
    state.view.autoCenter = false;
  }
}

async function pollMap() {
  // Do not overwrite canvas while user is explicitly previewing a saved map
  if (state.previewingMapName) return;

  const data = await apiGet(`/api/map?since=${encodeURIComponent(String(state.mapVersion))}`);
  if (!data || data.unchanged) return;
  if (!data.meta || !data.image) return;

  state.mapVersion = typeof data.version === 'number' ? data.version : state.mapVersion + 1;
  applyMapFrame(data.meta, data.image, false);
}

async function pollPlaces() {
  if (state.previewingMapName) return;
  const data = await apiGet('/api/places');
  if (!data) return;
  state.places = data.places || {};
  state.activeMapName = data.map_name || 'room';
  const lbl = document.getElementById('lbl-active-map');
  if (lbl) lbl.textContent = state.activeMapName;
  renderPlacesList();
  updateStationDropdowns();
}

async function pollSavedMaps() {
  const data = await apiGet('/api/maps');
  if (!data || !Array.isArray(data.maps)) return;
  state.savedMaps = data.maps;
  if (data.current_map) {
    state.activeMapName = data.current_map;
    const lbl = document.getElementById('lbl-active-map');
    if (lbl) lbl.textContent = state.activeMapName;
  }
  renderSavedMapsList();
}

// -----------------------------------------------------------------
// Saved Maps Preview & Load (Hiccup #2)
// -----------------------------------------------------------------
async function previewSavedMap(name) {
  if (savedMapsFeedback) savedMapsFeedback.textContent = `Loading preview for "${name}"...`;
  const data = await apiGet(`/api/maps/preview?name=${encodeURIComponent(name)}`);
  if (!data || !data.success || !data.meta || !data.image) {
    if (savedMapsFeedback) {
      savedMapsFeedback.textContent = (data && data.message) || `Could not preview "${name}"`;
    }
    return;
  }

  state.previewingMapName = name;
  state.places = data.places || {};
  applyMapFrame(data.meta, data.image, true);
  if (previewMapNameEl) previewMapNameEl.textContent = name;
  if (previewBanner) previewBanner.classList.remove('hidden');
  if (savedMapsFeedback) {
    savedMapsFeedback.textContent = `Previewing "${name}"`;
    setTimeout(() => { if (savedMapsFeedback) savedMapsFeedback.textContent = ''; }, 3000);
  }
}

async function loadSavedMap(name) {
  if (savedMapsFeedback) savedMapsFeedback.textContent = `Loading map "${name}"...`;
  const res = await apiPost('/api/maps/load', { name });
  if (!res || !res.success) {
    const msg = (res && res.message) || `Failed to load "${name}"`;
    if (savedMapsFeedback) savedMapsFeedback.textContent = msg;
    return;
  }

  state.previewingMapName = null;
  if (previewBanner) previewBanner.classList.add('hidden');
  state.activeMapName = res.name || name;
  state.places = res.places || {};
  state.mapVersion = typeof res.version === 'number' ? res.version : state.mapVersion + 1;

  const lbl = document.getElementById('lbl-active-map');
  if (lbl) lbl.textContent = state.activeMapName;

  if (res.meta && res.image) {
    applyMapFrame(res.meta, res.image, true);
  }

  renderPlacesList();
  updateStationDropdowns();
  renderSavedMapsList();

  if (savedMapsFeedback) {
    savedMapsFeedback.textContent = res.message || `Loaded "${name}"`;
    setTimeout(() => { if (savedMapsFeedback) savedMapsFeedback.textContent = ''; }, 4000);
  }
}

function renderSavedMapsList() {
  if (!savedMapsList) return;
  savedMapsList.textContent = '';

  if (!state.savedMaps || state.savedMaps.length === 0) {
    const hint = document.createElement('div');
    hint.className = 'empty-hint';
    hint.textContent = 'No saved maps found in ~/maps yet. Switch to Mapping mode to save one.';
    savedMapsList.appendChild(hint);
    return;
  }

  state.savedMaps.forEach((m) => {
    const isActive = m.name === state.activeMapName;
    const item = document.createElement('div');
    item.className = 'map-item' + (isActive ? ' map-item-active' : '');

    const info = document.createElement('div');
    info.className = 'map-info';

    const titleRow = document.createElement('div');
    titleRow.className = 'map-title-row';

    const nameStrong = document.createElement('strong');
    nameStrong.className = 'map-name';
    nameStrong.textContent = m.name;
    titleRow.appendChild(nameStrong);

    if (isActive) {
      const activeBadge = document.createElement('span');
      activeBadge.className = 'badge badge-active-map';
      activeBadge.textContent = 'ACTIVE';
      titleRow.appendChild(activeBadge);
    }

    const metaRow = document.createElement('span');
    metaRow.className = 'map-meta-sub';
    const placesText = m.has_places
      ? `${m.places_count || 1} place${(m.places_count || 1) === 1 ? '' : 's'}`
      : 'no places';
    metaRow.textContent = `${m.modified_str || 'saved'} \u00b7 ${placesText}`;

    info.appendChild(titleRow);
    info.appendChild(metaRow);

    const actions = document.createElement('div');
    actions.className = 'map-actions';

    const btnPreview = document.createElement('button');
    btnPreview.className = 'btn btn-xs btn-outline';
    btnPreview.textContent = 'Preview';
    btnPreview.title = `Preview "${m.name}" on canvas`;
    btnPreview.addEventListener('click', () => previewSavedMap(m.name));

    const btnLoad = document.createElement('button');
    btnLoad.className = isActive ? 'btn btn-xs btn-secondary' : 'btn btn-xs btn-primary';
    btnLoad.textContent = isActive ? 'Reload' : 'Load';
    btnLoad.title = `Set "${m.name}" as active map and load places`;
    btnLoad.addEventListener('click', () => loadSavedMap(m.name));

    actions.appendChild(btnPreview);
    actions.appendChild(btnLoad);

    item.appendChild(info);
    item.appendChild(actions);
    savedMapsList.appendChild(item);
  });
}

// -----------------------------------------------------------------
// UI Control Handlers
// -----------------------------------------------------------------
function setupControls() {
  // Mode switch
  on(btnModeNav, 'click', () => setUIMode('navigation'));
  on(btnModeMap, 'click', () => setUIMode('mapping'));

  // Tool switches
  on(btnToolNav, 'click', () => setTool('navigate'));
  on(btnToolStart, 'click', () => setTool('startpose'));
  on(btnToolArea, 'click', () => setTool('area'));

  // Map view buttons
  on(btnRecenter, 'click', centerOnRobot);
  on('btn-fit-map', 'click', fitMapToView);
  on('btn-zoom-in', 'click', zoomIn);
  on('btn-zoom-out', 'click', zoomOut);

  // Floating canvas zoom controls
  on('btn-float-zoom-in', 'click', zoomIn);
  on('btn-float-zoom-out', 'click', zoomOut);
  on('btn-float-fit', 'click', fitMapToView);
  on('btn-float-recenter', 'click', centerOnRobot);

  // Saved map preview banner controls
  on('btn-preview-exit', 'click', exitPreviewMode);
  on('btn-preview-load', 'click', () => {
    if (state.previewingMapName) {
      loadSavedMap(state.previewingMapName);
    }
  });
  on('btn-refresh-maps', 'click', pollSavedMaps);

  // Preset place name buttons (bound in JS, no inline onclick)
  on('btn-preset-desk1', 'click', () => {
    const inp = document.getElementById('input-place-name');
    if (inp) inp.value = 'Teacher Desk 1';
  });
  on('btn-preset-desk2', 'click', () => {
    const inp = document.getElementById('input-place-name');
    if (inp) inp.value = 'Teacher Desk 2';
  });
  on('btn-preset-entrance', 'click', () => {
    const inp = document.getElementById('input-place-name');
    if (inp) inp.value = 'Staff Room Entrance';
  });
  on('btn-preset-home', 'click', () => {
    const inp = document.getElementById('input-place-name');
    const chk = document.getElementById('chk-is-home');
    if (inp) inp.value = 'Home Base';
    if (chk) chk.checked = true;
  });

  // Global Emergency STOP
  on(btnGlobalStop, 'click', () => {
    triggerEmergencyStop();
  });

  // Clear fault button
  on('btn-clear-fault', 'click', async () => {
    await apiPost('/api/clear_fault');
    pollStatus();
  });

  // Save current pose as place
  on('btn-save-cur-place', 'click', async () => {
    const input = document.getElementById('input-place-name');
    const name = input ? input.value.trim() : '';
    if (!name) {
      alert('Please enter a place name (e.g. "Teacher Desk 1").');
      return;
    }
    const chk = document.getElementById('chk-is-home');
    const isHome = chk ? chk.checked : false;

    // Default to current robot pose; if user clicked on map, use clicked spot
    let px = state.pose.x;
    let py = state.pose.y;
    let pyaw = state.pose.yaw;
    if (state.lastClickedWorld) {
      const useClicked = confirm(`Save place at clicked map coordinates (${state.lastClickedWorld.x.toFixed(2)}, ${state.lastClickedWorld.y.toFixed(2)})?\nClick Cancel to save current robot pose (${state.pose.x.toFixed(2)}, ${state.pose.y.toFixed(2)}).`);
      if (useClicked) {
        px = state.lastClickedWorld.x;
        py = state.lastClickedWorld.y;
        pyaw = 0.0;
      }
    }

    const res = await apiPost('/api/places/save', {
      name,
      x: px,
      y: py,
      yaw: pyaw,
      is_home: isHome
    });
    if (res && res.success) {
      if (input) input.value = '';
      pollPlaces();
      pollSavedMaps();
    } else {
      alert((res && res.message) || 'Failed to save place');
    }
  });

  // Go to Home
  on('btn-go-home', 'click', async () => {
    let homeName = null;
    for (const [name, p] of Object.entries(state.places)) {
      if (p.is_home) {
        homeName = name;
        break;
      }
    }
    if (!homeName) {
      alert('No Home station defined yet. Check "Set as Default Home Station" when saving a place.');
      return;
    }
    const res = await apiPost('/api/navigate', { place: homeName });
    if (res && !res.success) {
      alert(`Cannot navigate: ${res.message}`);
      if (statusText) statusText.textContent = `Error: ${res.message}`;
    }
  });

  // Save Map
  on('btn-save-map', 'click', async () => {
    const mapInput = document.getElementById('input-map-name');
    const name = (mapInput ? mapInput.value.trim() : '') || 'room';
    const feedback = document.getElementById('save-map-feedback');
    if (feedback) feedback.textContent = 'Saving map...';
    const res = await apiPost('/api/save_map', { name });
    if (feedback) {
      feedback.textContent = (res && res.message) || (res && res.success ? 'Map saved!' : 'Failed');
      setTimeout(() => { feedback.textContent = ''; }, 4000);
    }
    if (res && res.success) {
      pollSavedMaps();
    }
  });

  // Area Action Prompts
  on('btn-area-freespot', 'click', async () => {
    if (!state.selectedArea) return;
    if (areaPrompt) areaPrompt.classList.add('hidden');
    await apiPost('/api/area', { action: 'free_spot', rect: state.selectedArea });
    state.selectedArea = null;
    setTool('navigate');
  });

  on('btn-area-loop', 'click', async () => {
    if (!state.selectedArea) return;
    if (areaPrompt) areaPrompt.classList.add('hidden');
    await apiPost('/api/area', { action: 'perimeter', rect: state.selectedArea });
    state.selectedArea = null;
    setTool('navigate');
  });

  on('btn-area-cancel', 'click', () => {
    state.selectedArea = null;
    if (areaPrompt) areaPrompt.classList.add('hidden');
    setTool('navigate');
  });

  // Delivery
  on('btn-start-delivery', 'click', async () => {
    const sa = selectStationA ? selectStationA.value : '';
    const sb = selectStationB ? selectStationB.value : '';
    if (!sa || !sb) {
      alert('Please save at least two places first, then select Station A (Pickup) and Station B (Dropoff).');
      return;
    }
    if (sa === sb) {
      alert('Station A and Station B must be different locations.');
      return;
    }
    const res = await apiPost('/api/delivery/start', { station_a: sa, station_b: sb });
    if (res && !res.success) {
      alert(`Cannot start delivery: ${res.message}`);
      if (statusText) statusText.textContent = `Error: ${res.message}`;
    }
    pollStatus();
  });

  on(btnConfirmPickup, 'click', async () => {
    await apiPost('/api/delivery/confirm');
    pollStatus();
  });

  on('btn-cancel-delivery', 'click', async () => {
    await triggerEmergencyStop();
    pollStatus();
  });
}

function setUIMode(m) {
  state.mode = m;
  if (m === 'navigation') {
    if (btnModeNav) btnModeNav.classList.add('active');
    if (btnModeMap) btnModeMap.classList.remove('active');
    if (modeBadge) {
      modeBadge.textContent = 'NAVIGATION';
      modeBadge.className = 'badge badge-nav';
    }
    if (panelNav) panelNav.classList.remove('hidden');
    if (panelMapping) panelMapping.classList.add('hidden');
    apiPost('/api/mode', { mode: 'navigation' });
  } else {
    if (btnModeNav) btnModeNav.classList.remove('active');
    if (btnModeMap) btnModeMap.classList.add('active');
    if (modeBadge) {
      modeBadge.textContent = 'MAPPING';
      modeBadge.className = 'badge badge-map';
    }
    if (panelNav) panelNav.classList.add('hidden');
    if (panelMapping) panelMapping.classList.remove('hidden');
    apiPost('/api/mode', { mode: 'mapping' });
  }
}

function setTool(t) {
  state.activeTool = t;
  [btnToolNav, btnToolStart, btnToolArea].forEach((b) => { if (b) b.classList.remove('active'); });
  if (areaPrompt) areaPrompt.classList.add('hidden');
  if (goalHud) goalHud.classList.add('hidden');

  if (t === 'navigate') {
    if (btnToolNav) btnToolNav.classList.add('active');
    if (canvas) canvas.style.cursor = 'crosshair';
  } else if (t === 'startpose') {
    if (btnToolStart) btnToolStart.classList.add('active');
    if (canvas) canvas.style.cursor = 'crosshair';
  } else if (t === 'area') {
    if (btnToolArea) btnToolArea.classList.add('active');
    if (canvas) canvas.style.cursor = 'cell';
  }
}

function fitMapToView() {
  if (!state.mapMeta || !state.mapMeta.width || !state.mapMeta.height || !canvas) return;
  const padding = 70;
  const availW = Math.max(canvas.width - padding * 2, 120);
  const availH = Math.max(canvas.height - padding * 2, 120);

  const scaleW = availW / state.mapMeta.width;
  const scaleH = availH / state.mapMeta.height;
  const idealScale = Math.min(Math.max(Math.min(scaleW, scaleH), 4.0), 45.0);

  state.view.scale = idealScale;
  state.view.offsetX = (canvas.width - state.mapMeta.width * state.view.scale) / 2;
  state.view.offsetY = (canvas.height - state.mapMeta.height * state.view.scale) / 2;
}

function zoomAtPoint(factor, cx, cy) {
  const newScale = Math.min(Math.max(state.view.scale * factor, 0.5), 50.0);
  state.view.offsetX = cx - (cx - state.view.offsetX) * (newScale / state.view.scale);
  state.view.offsetY = cy - (cy - state.view.offsetY) * (newScale / state.view.scale);
  state.view.scale = newScale;
}

function zoomIn() {
  if (!canvas) return;
  zoomAtPoint(1.3, canvas.width / 2, canvas.height / 2);
}

function zoomOut() {
  if (!canvas) return;
  zoomAtPoint(1 / 1.3, canvas.width / 2, canvas.height / 2);
}

function centerOnRobot() {
  if (!canvas || !state.pose) return;
  if (state.view.scale < 8.0) {
    state.view.scale = 14.0;
  }
  const { u, v } = worldToCanvasPixel(state.pose.x, state.pose.y);
  state.view.offsetX = canvas.width / 2 - u * state.view.scale;
  state.view.offsetY = canvas.height / 2 - v * state.view.scale;
}

// -----------------------------------------------------------------
// Places & Delivery UI
// -----------------------------------------------------------------
function renderPlacesList() {
  if (!placesList) return;
  placesList.textContent = '';
  const entries = Object.entries(state.places);
  if (entries.length === 0) {
    const hint = document.createElement('div');
    hint.className = 'empty-hint';
    hint.appendChild(document.createTextNode('No places saved yet for '));
    const strongMap = document.createElement('strong');
    strongMap.textContent = String(state.activeMapName || '');
    hint.appendChild(strongMap);
    hint.appendChild(document.createTextNode('.'));
    hint.appendChild(document.createElement('br'));
    hint.appendChild(document.createTextNode('Save your first place below or click on the map!'));
    placesList.appendChild(hint);
    return;
  }

  for (const [name, p] of entries) {
    const item = document.createElement('div');
    item.className = 'place-item';

    const info = document.createElement('div');
    info.className = 'place-info';
    const nameSpan = document.createElement('span');
    nameSpan.className = 'place-name';
    if (p.is_home) {
      nameSpan.appendChild(document.createTextNode('\u{1F3E0} '));
    }
    const strongName = document.createElement('strong');
    strongName.textContent = name;
    nameSpan.appendChild(strongName);

    const coordsSpan = document.createElement('span');
    coordsSpan.className = 'place-coords';
    coordsSpan.textContent = `(${p.x.toFixed(2)}, ${p.y.toFixed(2)})`;

    info.appendChild(nameSpan);
    info.appendChild(coordsSpan);

    const actions = document.createElement('div');
    actions.className = 'place-actions';

    // Direct GO button
    const btnGo = document.createElement('button');
    btnGo.className = 'btn btn-xs btn-primary';
    btnGo.textContent = 'Go';
    btnGo.title = `Navigate rover to ${name}`;
    btnGo.addEventListener('click', async () => {
      const res = await apiPost('/api/navigate', { place: name });
      if (res && !res.success) {
        alert(`Cannot navigate to ${name}: ${res.message}`);
        if (statusText) statusText.textContent = `Error: ${res.message}`;
      }
    });

    // Quick set as Station A button
    const btnSetA = document.createElement('button');
    btnSetA.className = 'btn btn-xs btn-outline';
    btnSetA.textContent = '\u2192 A';
    btnSetA.title = 'Set as Station A (Pickup)';
    btnSetA.addEventListener('click', () => {
      if (selectStationA) selectStationA.value = name;
    });

    // Quick set as Station B button
    const btnSetB = document.createElement('button');
    btnSetB.className = 'btn btn-xs btn-outline';
    btnSetB.textContent = '\u2192 B';
    btnSetB.title = 'Set as Station B (Dropoff)';
    btnSetB.addEventListener('click', () => {
      if (selectStationB) selectStationB.value = name;
    });

    // Delete button
    const btnDel = document.createElement('button');
    btnDel.className = 'btn btn-xs btn-outline-danger';
    btnDel.textContent = '\u00d7';
    btnDel.title = 'Delete place';
    btnDel.addEventListener('click', async () => {
      if (confirm(`Delete place "${name}"?`)) {
        await apiPost('/api/places/delete', { name });
        pollPlaces();
        pollSavedMaps();
      }
    });

    actions.appendChild(btnGo);
    actions.appendChild(btnSetA);
    actions.appendChild(btnSetB);
    actions.appendChild(btnDel);
    item.appendChild(info);
    item.appendChild(actions);
    placesList.appendChild(item);
  }
}

function updateStationDropdowns() {
  if (!selectStationA || !selectStationB) return;
  const currentA = selectStationA.value;
  const currentB = selectStationB.value;
  selectStationA.textContent = '';
  selectStationB.textContent = '';

  const names = Object.keys(state.places);
  if (names.length === 0) {
    const optA = document.createElement('option');
    optA.value = '';
    optA.textContent = '-- Save places above first --';
    optA.disabled = true;
    optA.selected = true;
    selectStationA.appendChild(optA);

    const optB = document.createElement('option');
    optB.value = '';
    optB.textContent = '-- Save places above first --';
    optB.disabled = true;
    optB.selected = true;
    selectStationB.appendChild(optB);
    return;
  }

  names.forEach((name) => {
    const optA = document.createElement('option');
    optA.value = name;
    optA.textContent = (state.places[name] && state.places[name].is_home ? '\u2302 ' : '') + name;
    selectStationA.appendChild(optA);

    const optB = document.createElement('option');
    optB.value = name;
    optB.textContent = (state.places[name] && state.places[name].is_home ? '\u2302 ' : '') + name;
    selectStationB.appendChild(optB);
  });

  if (names.includes(currentA)) {
    selectStationA.value = currentA;
  } else if (names.length > 0) {
    selectStationA.selectedIndex = 0;
  }

  if (names.includes(currentB)) {
    selectStationB.value = currentB;
  } else if (names.length > 1) {
    selectStationB.selectedIndex = 1;
  } else if (names.length > 0) {
    selectStationB.selectedIndex = 0;
  }
}

function updateDeliveryUI() {
  if (!deliverySetup || !deliveryActiveCard) return;
  const d = state.deliveryState;
  if (!d.active && d.step === 'IDLE') {
    deliverySetup.classList.remove('hidden');
    deliveryActiveCard.classList.add('hidden');
    return;
  }

  deliverySetup.classList.add('hidden');
  deliveryActiveCard.classList.remove('hidden');
  if (deliveryStepBadge) {
    deliveryStepBadge.textContent = (d.step || '').replace('_', ' ');
  }
  if (deliveryStatusMsg) {
    deliveryStatusMsg.textContent = d.message || '';
  }

  if (btnConfirmPickup) {
    if (d.step === 'WAITING_A') {
      btnConfirmPickup.classList.remove('hidden');
      if (deliveryStepBadge) deliveryStepBadge.className = 'badge badge-step badge-tof';
    } else {
      btnConfirmPickup.classList.add('hidden');
      if (deliveryStepBadge) deliveryStepBadge.className = 'badge badge-step';
    }
  }
}

// -----------------------------------------------------------------
// D-Pad Manual Drive Handlers (Dead-Man Timeout + STOP Guard)
// -----------------------------------------------------------------
function setupDpad() {
  const dpadButtons = [
    document.getElementById('dpad-fwd'),
    document.getElementById('dpad-left'),
    document.getElementById('dpad-right'),
    document.getElementById('dpad-rev')
  ].filter(Boolean);

  dpadButtons.forEach((btn) => {
    const lin = parseFloat(btn.dataset.lin || '0');
    const ang = parseFloat(btn.dataset.ang || '0');

    const startDrive = (e) => {
      e.preventDefault();
      if (state.stopping) return;
      clearManualDriveTimer();
      // Immediately send drive target
      apiPost('/api/drive', { linear: lin, angular: ang });
      // Keep sending heartbeat while held down (every 100ms)
      state.manualDriveTimer = setInterval(() => {
        if (state.stopping) {
          clearManualDriveTimer();
          return;
        }
        apiPost('/api/drive', { linear: lin, angular: ang });
      }, 100);
    };

    const stopDrive = (e) => {
      e.preventDefault();
      if (state.manualDriveTimer === null && !state.stopping) return;
      triggerEmergencyStop();
    };

    btn.addEventListener('mousedown', startDrive);
    btn.addEventListener('mouseup', stopDrive);
    btn.addEventListener('mouseleave', stopDrive);

    btn.addEventListener('touchstart', startDrive, { passive: false });
    btn.addEventListener('touchend', stopDrive, { passive: false });
    btn.addEventListener('touchcancel', stopDrive, { passive: false });
  });

  on('dpad-stop', 'click', () => {
    triggerEmergencyStop();
  });

  // Safety: halt manual drive if window loses focus or tab is backgrounded
  window.addEventListener('blur', () => {
    if (state.manualDriveTimer !== null) {
      triggerEmergencyStop();
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && state.manualDriveTimer !== null) {
      triggerEmergencyStop();
    }
  });
}

// -----------------------------------------------------------------
// Canvas Events (Pan, Zoom, Heading Drag, Area Drag)
// -----------------------------------------------------------------
function setupCanvasEvents() {
  if (!canvas) return;

  // Zoom on wheel
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;

    const zoomFactor = e.deltaY < 0 ? 1.15 : 0.87;
    const newScale = Math.min(Math.max(state.view.scale * zoomFactor, 0.5), 50.0);

    // Zoom centered around mouse
    state.view.offsetX = mx - (mx - state.view.offsetX) * (newScale / state.view.scale);
    state.view.offsetY = my - (my - state.view.offsetY) * (newScale / state.view.scale);
    state.view.scale = newScale;
  }, { passive: false });

  // Double click to zoom in
  canvas.addEventListener('dblclick', (e) => {
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    zoomAtPoint(1.4, mx, my);
  });

  // Mouse Down
  canvas.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return; // left click only
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    startDrag(sx, sy, e.shiftKey);
  });

  // Mouse Move
  canvas.addEventListener('mousemove', (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    handleMove(sx, sy);
  });

  // Mouse Up
  window.addEventListener('mouseup', () => {
    if (state.drag.isDragging) endDrag();
  });

  // Touch Support
  let touchStartDist = 0;
  canvas.addEventListener('touchstart', (e) => {
    if (e.touches.length === 1) {
      const rect = canvas.getBoundingClientRect();
      const sx = e.touches[0].clientX - rect.left;
      const sy = e.touches[0].clientY - rect.top;
      startDrag(sx, sy, false);
    } else if (e.touches.length === 2) {
      // Pinch to zoom
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      touchStartDist = Math.hypot(dx, dy);
    }
  }, { passive: true });

  canvas.addEventListener('touchmove', (e) => {
    if (e.touches.length === 1) {
      const rect = canvas.getBoundingClientRect();
      const sx = e.touches[0].clientX - rect.left;
      const sy = e.touches[0].clientY - rect.top;
      handleMove(sx, sy);
    } else if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.hypot(dx, dy);
      if (touchStartDist > 0) {
        const factor = dist / touchStartDist;
        state.view.scale = Math.min(Math.max(state.view.scale * factor, 0.5), 50.0);
        touchStartDist = dist;
      }
    }
  }, { passive: true });

  canvas.addEventListener('touchend', (e) => {
    if (state.drag.isDragging && e.touches.length === 0) {
      endDrag();
    }
  });
}

function startDrag(sx, sy, isShift) {
  const world = screenToWorld(sx, sy);
  state.lastClickedWorld = world;
  state.drag.isDragging = true;
  state.drag.startX = sx;
  state.drag.startY = sy;
  state.drag.curX = sx;
  state.drag.curY = sy;
  state.drag.startWorld = world;
  state.drag.curWorld = world;

  if (isShift) {
    state.drag.mode = 'pan';
    return;
  }

  if (state.activeTool === 'navigate' || state.activeTool === 'startpose') {
    state.drag.mode = 'arrow';
    if (goalHud) goalHud.classList.remove('hidden');
    if (goalHudText) {
      goalHudText.textContent = state.activeTool === 'navigate'
        ? 'Drag arrow to set goal heading, release to dispatch'
        : 'Drag arrow to set start pose heading for AMCL';
    }
  } else if (state.activeTool === 'area') {
    state.drag.mode = 'rect';
  } else {
    state.drag.mode = 'pan';
  }
}

function handleMove(sx, sy) {
  const world = screenToWorld(sx, sy);
  if (overlayCoords && world) {
    overlayCoords.textContent = `X: ${(world.x || 0).toFixed(2)} m | Y: ${(world.y || 0).toFixed(2)} m`;
  }

  if (!state.drag.isDragging) return;

  if (state.drag.mode === 'pan') {
    state.view.offsetX += (sx - state.drag.curX);
    state.view.offsetY += (sy - state.drag.curY);
  }

  state.drag.curX = sx;
  state.drag.curY = sy;
  state.drag.curWorld = world;
}

async function endDrag() {
  state.drag.isDragging = false;
  if (goalHud) goalHud.classList.add('hidden');

  const sw = state.drag.startWorld;
  const cw = state.drag.curWorld;
  if (!sw || !cw) return;

  const dx = cw.x - sw.x;
  const dy = cw.y - sw.y;
  const dragDistScreen = Math.hypot(state.drag.curX - state.drag.startX, state.drag.curY - state.drag.startY);

  // If user just tapped without dragging, default yaw to 0
  let yaw = 0.0;
  if (dragDistScreen > 10) {
    yaw = Math.atan2(dy, dx);
  }

  if (state.drag.mode === 'arrow') {
    if (state.activeTool === 'navigate') {
      const res = await apiPost('/api/navigate', { x: sw.x, y: sw.y, yaw });
      if (res && !res.success) {
        alert(`Cannot navigate: ${res.message}`);
        if (statusText) statusText.textContent = `Error: ${res.message}`;
      }
    } else if (state.activeTool === 'startpose') {
      await apiPost('/api/initialpose', { x: sw.x, y: sw.y, yaw });
      setTool('navigate');
    }
  } else if (state.drag.mode === 'rect') {
    const min_x = Math.min(sw.x, cw.x);
    const max_x = Math.max(sw.x, cw.x);
    const min_y = Math.min(sw.y, cw.y);
    const max_y = Math.max(sw.y, cw.y);

    const width = max_x - min_x;
    const height = max_y - min_y;

    if (width > 0.2 && height > 0.2) {
      state.selectedArea = [min_x, min_y, max_x, max_y];
      if (areaDims) areaDims.textContent = `${width.toFixed(1)}m \u00d7 ${height.toFixed(1)}m`;
      if (areaPrompt) areaPrompt.classList.remove('hidden');
    }
  }
}

// -----------------------------------------------------------------
// Rendering Loop
// -----------------------------------------------------------------
function renderLoop() {
  try {
    render();
  } catch (err) {
    console.warn('Render loop error:', err);
  }
  requestAnimationFrame(renderLoop);
}

function render() {
  if (!ctx || !canvas) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  // Background grid
  drawGrid();

  // Draw Map
  if (state.mapImageLoaded && state.mapImage && state.mapMeta) {
    ctx.save();
    ctx.imageSmoothingEnabled = false;
    ctx.translate(state.view.offsetX, state.view.offsetY);
    ctx.scale(state.view.scale, state.view.scale);
    ctx.drawImage(state.mapImage, 0, 0);
    ctx.restore();
  }

  // Draw Path (from Nav2, hidden during offline saved map preview)
  if (!state.previewingMapName && state.plan && state.plan.length > 1) {
    ctx.save();
    ctx.strokeStyle = '#22c55e';
    ctx.lineWidth = 3;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    state.plan.forEach((pt, i) => {
      const px = typeof pt.x === 'number' ? pt.x : pt[0];
      const py = typeof pt.y === 'number' ? pt.y : pt[1];
      const { sx, sy } = worldToScreen(px, py);
      if (i === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    });
    ctx.stroke();
    ctx.restore();
  }

  // Draw Saved Places
  drawPlaces();

  // Draw Robot Pose (hidden during offline preview of another map)
  if (!state.previewingMapName && state.pose) {
    drawRobot(state.pose.x || 0, state.pose.y || 0, state.pose.yaw || 0);
  }

  // Draw Drag Overlay (Heading Arrow or Area Rectangle)
  drawInteractiveOverlays();
}

function drawGrid() {
  if (!ctx || !canvas) return;
  ctx.save();
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.04)';
  ctx.lineWidth = 1;
  const step = 40;
  for (let x = 0; x < canvas.width; x += step) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, canvas.height);
    ctx.stroke();
  }
  for (let y = 0; y < canvas.height; y += step) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(canvas.width, y);
    ctx.stroke();
  }
  ctx.restore();
}

function drawRobot(wx, wy, yaw) {
  if (!ctx) return;
  const { sx, sy } = worldToScreen(wx, wy);

  ctx.save();
  ctx.translate(sx, sy);

  // Robot footprint circle
  const res = state.mapMeta ? state.mapMeta.resolution : 0.05;
  const robotRadiusPixels = (0.15 / (res || 0.05)) * state.view.scale;
  const r = Math.max(robotRadiusPixels, 14);

  // Outer glow
  ctx.beginPath();
  ctx.arc(0, 0, r + 4, 0, Math.PI * 2);
  ctx.fillStyle = state.tofTriggered ? 'rgba(239, 68, 68, 0.3)' : 'rgba(56, 189, 248, 0.25)';
  ctx.fill();

  // Chassis Body
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, Math.PI * 2);
  ctx.fillStyle = state.tofTriggered ? '#ef4444' : '#0284c7';
  ctx.strokeStyle = '#f8fafc';
  ctx.lineWidth = 2.5;
  ctx.fill();
  ctx.stroke();

  // Orientation Arrow (-yaw due to canvas inverted Y)
  const screenAngle = -yaw;
  const arrowLen = r * 1.5;

  ctx.beginPath();
  ctx.moveTo(0, 0);
  const tipX = Math.cos(screenAngle) * arrowLen;
  const tipY = Math.sin(screenAngle) * arrowLen;
  ctx.lineTo(tipX, tipY);
  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 3;
  ctx.stroke();

  // Arrowhead
  const headLen = 8;
  const headAngle = 0.45;
  ctx.beginPath();
  ctx.moveTo(tipX, tipY);
  ctx.lineTo(
    tipX - headLen * Math.cos(screenAngle - headAngle),
    tipY - headLen * Math.sin(screenAngle - headAngle)
  );
  ctx.lineTo(
    tipX - headLen * Math.cos(screenAngle + headAngle),
    tipY - headLen * Math.sin(screenAngle + headAngle)
  );
  ctx.closePath();
  ctx.fillStyle = '#ffffff';
  ctx.fill();

  ctx.restore();
}

function drawPlaces() {
  if (!ctx) return;
  ctx.save();
  for (const [name, p] of Object.entries(state.places)) {
    const { sx, sy } = worldToScreen(p.x, p.y);

    // Pin marker
    ctx.beginPath();
    ctx.arc(sx, sy, 7, 0, Math.PI * 2);
    ctx.fillStyle = p.is_home ? '#a855f7' : '#f59e0b';
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 2;
    ctx.fill();
    ctx.stroke();

    // Place label
    ctx.font = 'bold 11px sans-serif';
    ctx.fillStyle = '#f8fafc';
    ctx.shadowColor = 'rgba(0, 0, 0, 0.8)';
    ctx.shadowBlur = 4;
    ctx.fillText(`${p.is_home ? '\u2302 ' : ''}${name}`, sx + 10, sy + 4);
    ctx.shadowBlur = 0;
  }
  ctx.restore();
}

function drawInteractiveOverlays() {
  if (!ctx || !state.drag.isDragging) return;

  // Arrow Drag Overlay
  if (state.drag.mode === 'arrow') {
    ctx.save();
    const sx0 = state.drag.startX;
    const sy0 = state.drag.startY;
    const sx1 = state.drag.curX;
    const sy1 = state.drag.curY;

    // Anchor point circle
    ctx.beginPath();
    ctx.arc(sx0, sy0, 6, 0, Math.PI * 2);
    ctx.fillStyle = state.activeTool === 'navigate' ? '#38bdf8' : '#22c55e';
    ctx.fill();

    // Arrow shaft
    ctx.beginPath();
    ctx.moveTo(sx0, sy0);
    ctx.lineTo(sx1, sy1);
    ctx.strokeStyle = state.activeTool === 'navigate' ? '#38bdf8' : '#22c55e';
    ctx.lineWidth = 3;
    ctx.stroke();

    // Arrowhead
    const angle = Math.atan2(sy1 - sy0, sx1 - sx0);
    const headLen = 12;
    ctx.beginPath();
    ctx.moveTo(sx1, sy1);
    ctx.lineTo(sx1 - headLen * Math.cos(angle - 0.4), sy1 - headLen * Math.sin(angle - 0.4));
    ctx.lineTo(sx1 - headLen * Math.cos(angle + 0.4), sy1 - headLen * Math.sin(angle + 0.4));
    ctx.closePath();
    ctx.fillStyle = state.activeTool === 'navigate' ? '#38bdf8' : '#22c55e';
    ctx.fill();
    ctx.restore();
  }

  // Rectangle Drag Overlay
  if (state.drag.mode === 'rect') {
    ctx.save();
    const x = Math.min(state.drag.startX, state.drag.curX);
    const y = Math.min(state.drag.startY, state.drag.curY);
    const w = Math.abs(state.drag.curX - state.drag.startX);
    const h = Math.abs(state.drag.curY - state.drag.startY);

    ctx.fillStyle = 'rgba(56, 189, 248, 0.2)';
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.fillRect(x, y, w, h);
    ctx.strokeRect(x, y, w, h);
    ctx.restore();
  }
}

// -----------------------------------------------------------------
// Installable PWA Support (Android Chrome + iOS Safari + Service Worker)
// -----------------------------------------------------------------
let deferredInstallPrompt = null;

function setupPWA() {
  // Register offline app-shell service worker (when supported by browser/origin)
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }

  const btnInstall = document.getElementById('btn-install-app');
  const modal = document.getElementById('pwa-install-modal');
  const stepsEl = document.getElementById('pwa-install-steps');

  // Hide install button if already running as installed standalone app
  const isStandalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  if (isStandalone && btnInstall) {
    btnInstall.classList.add('hidden');
  }

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    if (btnInstall) btnInstall.classList.remove('hidden');
  });

  window.addEventListener('appinstalled', () => {
    deferredInstallPrompt = null;
    if (btnInstall) btnInstall.classList.add('hidden');
  });

  on('btn-install-app', 'click', async () => {
    if (deferredInstallPrompt) {
      deferredInstallPrompt.prompt();
      try {
        await deferredInstallPrompt.userChoice;
      } catch (_) {}
      deferredInstallPrompt = null;
      return;
    }
    const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
    if (stepsEl) {
      stepsEl.textContent = isIOS
        ? 'On iPhone/iPad Safari: tap the Share button at the bottom, then tap "Add to Home Screen".'
        : 'On Android Chrome: tap the 3-dot menu (top-right), then tap "Add to Home screen" or "Install app".';
    }
    if (modal) modal.classList.remove('hidden');
  });

  on('btn-close-pwa-modal', 'click', () => {
    if (modal) modal.classList.add('hidden');
  });

  on('btn-retry-conn', 'click', () => {
    pollStatus();
    pollMap();
  });
}
