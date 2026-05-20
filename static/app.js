'use strict';

// ============================================================
// State
// ============================================================
let devices = {};      // uid -> device object
let currentUid = null; // uid shown in detail view
let ws = null;
let toastTimer = null;
let serialConnected = false; // whether the server has a live serial port

// ============================================================
// WebSocket
// ============================================================
function connectWS() {
  if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) return;
  ws = new WebSocket(`ws://${location.host}/ws`);

  ws.onopen = () => {
    // WebSocket open means server is reachable; serial status was set at init
    updateConnectionBanner(true, serialConnected);
  };

  ws.onclose = () => {
    updateConnectionBanner(false, false);
    // Reconnect after 3 s
    setTimeout(connectWS, 3000);
  };

  ws.onerror = () => {
    // onclose will fire after onerror; nothing extra needed
  };

  ws.onmessage = (e) => {
    try {
      handleEvent(JSON.parse(e.data));
    } catch (err) {
      console.error('Bad WS message', err);
    }
  };
}

// ============================================================
// Event dispatcher
// ============================================================
function handleEvent(event) {
  switch (event.type) {
    case 'scan_progress':
      updateScanProgress(event.found, event.stage);
      break;
    case 'scan_complete':
      setScanComplete(event.devices);
      break;
    case 'device_updated':
      handleDeviceUpdated(event);
      break;
    case 'error':
      showToast(event.message || 'Unknown error');
      break;
    default:
      console.warn('Unknown WS event type:', event.type);
  }
}

// ============================================================
// Scan
// ============================================================
async function startScan() {
  const btn = document.getElementById('scan-btn');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span>';

  // Clear previous results
  devices = {};
  renderDeviceList();

  try {
    const res = await fetch('/scan', { method: 'POST' });
    if (res.ok) {
      // Scan started successfully — serial port is confirmed live
      serialConnected = true;
      updateConnectionBanner(true, true);
      // Progress events will arrive over WS; scan_complete resets the button
    } else if (res.status === 409) {
      resetScanButton();
      showToast('Scan already in progress');
    } else {
      const body = await res.json().catch(() => ({}));
      const msg = body.error || `Scan failed (${res.status})`;
      showToast(msg);
      if (res.status === 503) {
        serialConnected = false;
        updateConnectionBanner(true, false);
      }
      resetScanButton();
    }
  } catch (err) {
    showToast('Could not reach server');
    resetScanButton();
  }
}

function resetScanButton() {
  const btn = document.getElementById('scan-btn');
  btn.disabled = false;
  btn.textContent = 'Scan';
}

function updateScanProgress(found, stage) {
  const banner = document.getElementById('status-banner');
  const statusText = document.getElementById('status-text');

  banner.className = 'scanning';

  if (stage === 'discovery') {
    statusText.textContent = `Scanning… ${found} found`;
  } else if (stage === 'enriching') {
    statusText.textContent = `Loading ${found} fixture${found !== 1 ? 's' : ''}…`;
  }
}

function setScanComplete(deviceList) {
  deviceList.forEach(d => { devices[d.uid] = d; });
  renderDeviceList();
  resetScanButton();

  // Restore banner to normal connected state
  updateConnectionBanner(true, serialConnected);

  // If the detail view is open, refresh its data
  if (currentUid && devices[currentUid]) {
    populateDetailView(devices[currentUid]);
  }
}

// ============================================================
// Device updated (incremental updates from server)
// ============================================================
function handleDeviceUpdated(event) {
  const { uid, field, value } = event;

  if (field === 'all') {
    // Full device object during enrichment phase
    devices[uid] = value;
  } else if (devices[uid]) {
    devices[uid][field] = value;

    // When personality changes, the server re-fetches device info and will
    // send a 'device_updated' with field='personality'. The detail view
    // should then reflect the new footprint/current_personality if available.
    // But those come in a separate scan_complete or we rely on the
    // full device object received during enrichment.
  } else {
    // Device not in registry yet; create a stub
    devices[uid] = { uid, [field]: value };
  }

  renderDeviceList();

  // Keep detail view live if it's the current device
  if (currentUid === uid && isDetailVisible()) {
    populateDetailView(devices[uid]);
  }
}

// ============================================================
// Device list render
// ============================================================
function renderDeviceList() {
  const list = document.getElementById('device-list');
  const empty = document.getElementById('empty-state');
  const keys = Object.keys(devices);

  if (keys.length === 0) {
    list.hidden = true;
    empty.hidden = false;
    return;
  }

  empty.hidden = true;
  list.hidden = false;

  list.innerHTML = keys.map(uid => buildCardHTML(devices[uid])).join('');
}

// Event delegation: single listener on the device list handles all card clicks
document.getElementById('device-list').addEventListener('click', (e) => {
  const card = e.target.closest('.device-card[data-uid]');
  if (card) openDetail(card.dataset.uid);
});

function buildCardHTML(device) {
  const label = escHtml(device.label || '(unnamed)');
  const manufacturer = escHtml(device.manufacturer || '');
  const uid = escHtml(device.uid || '');
  const address = device.address != null ? device.address : '—';
  const personality = device.current_personality != null ? device.current_personality : null;
  const personalities = device.personalities || [];
  const personalityName = (personality && personalities.length >= personality)
    ? personalities[personality - 1]
    : null;

  let infoLine = `Addr: ${address}`;
  if (personality != null) {
    infoLine += ` &middot; Mode: ${personality}`;
    if (personalityName) {
      infoLine += ` &ndash; ${escHtml(personalityName)}`;
    }
  }

  return `
    <div class="device-card" data-uid="${escHtml(device.uid)}">
      <div class="device-card-header">
        <span class="device-label">${label}</span>
        <span class="device-chevron">&#8250;</span>
      </div>
      ${manufacturer ? `<div class="device-manufacturer">${manufacturer}</div>` : ''}
      <div class="device-uid">${uid}</div>
      <div class="device-info-line">${infoLine}</div>
    </div>
  `;
}

// ============================================================
// Detail view
// ============================================================
function openDetail(uid) {
  currentUid = uid;
  const device = devices[uid];
  if (!device) return;

  populateDetailView(device);
  document.getElementById('detail-view').classList.add('visible');
  document.body.style.overflow = 'hidden';
}

function closeDetail() {
  document.getElementById('detail-view').classList.remove('visible');
  document.body.style.overflow = '';
  currentUid = null;
}

function isDetailVisible() {
  return document.getElementById('detail-view').classList.contains('visible');
}

function populateDetailView(device) {
  document.getElementById('detail-title').textContent = device.label || '(unnamed)';
  document.getElementById('detail-uid').textContent = device.uid || '—';
  document.getElementById('detail-manufacturer').textContent = device.manufacturer || '—';

  // Address
  const addrInput = document.getElementById('address-input');
  addrInput.value = device.address != null ? device.address : 1;

  // Footprint
  const footprint = device.footprint != null ? device.footprint : null;
  if (!footprint) {
    document.getElementById('footprint-note').textContent = 'Footprint: —';
  } else {
    document.getElementById('footprint-note').textContent = `Footprint: ${footprint} channel${footprint !== 1 ? 's' : ''}`;
  }

  // Personalities
  const select = document.getElementById('personality-select');
  const personalities = device.personalities || [];
  const currentPersonality = device.current_personality;

  if (personalities.length > 0) {
    select.innerHTML = personalities.map((name, i) => {
      const idx = i + 1;
      const selected = idx === currentPersonality ? ' selected' : '';
      return `<option value="${idx}"${selected}>${escHtml(name)}</option>`;
    }).join('');
    select.parentElement.style.display = '';
    select.previousElementSibling && (select.previousElementSibling.style.display = '');
  } else {
    // No personality info yet — show placeholder
    select.innerHTML = '<option value="">No personality data</option>';
  }
}

// ============================================================
// Stepper buttons for address
// ============================================================
function stepAddress(delta) {
  const input = document.getElementById('address-input');
  const current = parseInt(input.value) || 1;
  const next = Math.max(1, Math.min(512, current + delta));
  input.value = next;
}

// ============================================================
// Set address
// ============================================================
async function setAddress() {
  const input = document.getElementById('address-input');
  const address = parseInt(input.value);

  if (isNaN(address) || address < 1 || address > 512) {
    showToast('Address must be between 1 and 512');
    return;
  }

  const btn = document.getElementById('set-address-btn');
  if (btn) btn.disabled = true;

  try {
    const res = await fetch(`/device/${currentUid}/address`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ address }),
    });

    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      showToast(body.error || 'Failed to set address');
    }
    // On success the server broadcasts device_updated; UI updates via WS
  } catch (err) {
    showToast('Failed to set address');
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ============================================================
// Set personality
// ============================================================
async function setPersonality() {
  const select = document.getElementById('personality-select');
  const personality = parseInt(select.value);

  if (isNaN(personality) || personality < 1) {
    showToast('Select a valid personality');
    return;
  }

  const btn = document.getElementById('set-personality-btn');
  if (btn) btn.disabled = true;

  try {
    const res = await fetch(`/device/${currentUid}/personality`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ personality }),
    });

    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      showToast(body.error || 'Failed to set personality');
    } else {
      // Re-fetch full device state so footprint / current_personality are current.
      // The WS broadcast only carries the personality number, not the updated
      // device_info fields the server re-reads after the SET.
      await refreshDevice(currentUid);
    }
  } catch (err) {
    showToast('Failed to set personality');
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ============================================================
// Refresh a single device from the server (for post-personality-set sync)
// ============================================================
async function refreshDevice(uid) {
  try {
    const res = await fetch('/devices');
    if (!res.ok) return;
    const list = await res.json();
    const updated = list.find(d => d.uid === uid);
    if (updated) {
      devices[uid] = updated;
      renderDeviceList();
      if (currentUid === uid && isDetailVisible()) {
        populateDetailView(updated);
      }
    }
  } catch (_) {
    // Non-critical; WS events will eventually sync state
  }
}

// ============================================================
// Toast
// ============================================================
function showToast(msg) {
  const toast = document.getElementById('toast');
  toast.textContent = msg;
  toast.classList.add('show');

  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.classList.remove('show');
  }, 4000);
}

// ============================================================
// Status / connection banner
// ============================================================
function updateConnectionBanner(wsOpen, serial) {
  const banner = document.getElementById('status-banner');
  const statusText = document.getElementById('status-text');

  if (!wsOpen) {
    banner.className = 'disconnected';
    statusText.textContent = 'Disconnected — reconnecting…';
    return;
  }

  if (!serial) {
    banner.className = 'disconnected';
    statusText.textContent = 'No device — check USB connection';
    return;
  }

  banner.className = 'connected';
  statusText.textContent = 'Connected';
}

// ============================================================
// Back gesture (swipe right to close detail)
// ============================================================
(function setupSwipeBack() {
  let startX = 0;
  let startY = 0;

  document.getElementById('detail-view').addEventListener('touchstart', (e) => {
    startX = e.touches[0].clientX;
    startY = e.touches[0].clientY;
  }, { passive: true });

  document.getElementById('detail-view').addEventListener('touchend', (e) => {
    const dx = e.changedTouches[0].clientX - startX;
    const dy = Math.abs(e.changedTouches[0].clientY - startY);
    if (dx > 80 && dy < 60) {
      closeDetail();
    }
  }, { passive: true });
})();

// ============================================================
// Keyboard: Escape closes detail
// ============================================================
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && isDetailVisible()) {
    closeDetail();
  }
});

// ============================================================
// Utility
// ============================================================
function escHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// ============================================================
// Init
// ============================================================
window.onload = async () => {
  // Load any already-discovered devices (e.g. page refresh mid-session)
  // NOTE: /devices always returns 200 even with no Arduino connected, so we
  // do NOT set serialConnected here. It is set only when POST /scan succeeds.
  try {
    const res = await fetch('/devices');
    if (res.ok) {
      const list = await res.json();
      list.forEach(d => { devices[d.uid] = d; });
      renderDeviceList();
    }
  } catch (_) {
    // Server unreachable; WS will handle reconnect
  }

  // Connect WebSocket (reconnects automatically)
  connectWS();
};
