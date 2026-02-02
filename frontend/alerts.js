// Alerts UI integration
// Provides fetch/list/create/delete for alerts and simple rendering

async function fetchAlerts() {
  const r = await fetch('/api/alerts');
  if (!r.ok) throw new Error('Failed to fetch alerts');
  return await r.json();
}

async function createAlert(payload) {
  const r = await fetch('/api/alerts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  if (!r.ok) throw new Error('Failed creating alert');
  return await r.json();
}

async function deleteAlert(id) {
  const r = await fetch(`/api/alerts/${id}`, { method: 'DELETE' });
  if (!r.ok) throw new Error('Failed deleting alert');
  return await r.json();
}

function renderAlerts(list, container) {
  container.innerHTML = '';
  if (!list.length) {
    container.innerHTML = '<div class="empty">No alerts yet</div>';
    return;
  }
  list.forEach(a => {
    const div = document.createElement('div');
    div.className = 'alert-row' + (a.triggered_at ? ' triggered' : '');
    const when = a.triggered_at ? new Date(a.triggered_at).toLocaleString() : '';
    div.innerHTML = `
      <span class="sym">${a.symbol}</span>
      <span class="type">${a.type}</span>
      <span class="params">${escapeHtml(JSON.stringify(a.params))}</span>
      <span class="last">${a.last_value ?? ''}</span>
      <span class="trig">${when}</span>
      <button data-id="${a.id}" class="del">✕</button>
    `;
    div.querySelector('.del').onclick = async () => {
      try {
        await deleteAlert(a.id);
        loadAlerts();
      } catch (e) { console.error(e); }
    };
    container.appendChild(div);
  });
}

async function loadAlerts() {
  const wrap = document.getElementById('alertsList');
  if (!wrap) return;
  wrap.innerHTML = '<div class="loading">Loading alerts...</div>';
  try {
    const data = await fetchAlerts();
    renderAlerts(data, wrap);
  } catch (e) {
    wrap.innerHTML = '<div class="error">Failed loading alerts</div>';
  }
}

function setupAlertForm() {
  const form = document.getElementById('alertForm');
  if (!form) return;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const symbol = form.querySelector('[name=symbol]').value.trim().toUpperCase();
    const type = form.querySelector('[name=type]').value;
    const paramsRaw = form.querySelector('[name=params]').value.trim();
    let params = {};
    if (paramsRaw) {
      try { params = JSON.parse(paramsRaw); } catch { alert('Params must be JSON'); return; }
    }
    try {
      await createAlert({ symbol, type, params });
      form.reset();
      loadAlerts();
    } catch (err) {
      alert('Failed creating alert');
    }
  });
}

// Minimal HTML escape used above
function escapeHtml(str) {
  return str.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;','\'':'&#39;'}[c]));
}

window.initAlertsUI = function() {
  setupAlertForm();
  loadAlerts();
  // periodic refresh (60s)
  setInterval(loadAlerts, 60000);
};
