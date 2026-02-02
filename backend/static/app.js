// Utilities
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));

// Global progress bar wrapper for all fetch calls (shows #global-progress if present)
(function(){
  let inflight = 0;
  let barTimer = null;
  let hideTimer = null;
  const getBar = () => {
    const el = document.getElementById('global-progress');
    const bar = el ? el.querySelector('.bar') : null;
    return { el, bar };
  };
  const show = () => {
    const { el, bar } = getBar();
    if(!el) return;
    el.style.display = 'block';
    try{ console.log('[progress] show'); }catch{}
    let w = 8, dir = 1;
    clearInterval(barTimer);
    barTimer = setInterval(()=>{
      w += dir*3;
      if(w >= 92) dir = -1;
      if(w <= 8) dir = 1;
      if(bar) bar.style.width = w + '%';
    }, 100);
  };
  const hide = () => {
    const { el, bar } = getBar();
    if(!el) return;
    clearInterval(barTimer);
    if(bar) bar.style.width = '100%';
    clearTimeout(hideTimer);
    hideTimer = setTimeout(()=>{
      // Only hide if no more inflight
      if(inflight === 0){
        el.style.display = 'none';
        if(bar) bar.style.width = '0%';
        try{ console.log('[progress] hide'); }catch{}
      }
    }, 250);
  };
  const _fetch = window.fetch.bind(window);
  window.fetch = async function(input, init){
    try{
      const url = (typeof input === 'string') ? input : (input && input.url) || '';
      console.log('[fetch] -->', url);
    }catch{}
    try{
      inflight += 1;
      if(inflight === 1) show();
    }catch{}
    try{
      const resp = await _fetch(input, init);
      try{
        const url = (typeof input === 'string') ? input : (input && input.url) || '';
        console.log('[fetch] <--', url, resp && resp.status);
      }catch{}
      return resp;
    } finally {
      try{
        inflight = Math.max(0, inflight - 1);
        if(inflight === 0) hide();
      }catch{}
    }
  };
})();

function escapeHtml(val){
  if(val === null || val === undefined) return '';
  return String(val)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function prettyJson(value){
  if(value === null || value === undefined) return '';
  try{
    return escapeHtml(JSON.stringify(value, null, 2));
  }catch{
    return escapeHtml(String(value));
  }
}

function renderAgentRun(result){
  if(!result){
    return '<div class="meta">No result.</div>';
  }
  const insights = (result.insights||[]).length
    ? `<ul class="compact">${result.insights.map(it=>`<li>${escapeHtml(it)}</li>`).join('')}</ul>`
    : '<div class="meta">No insights captured.</div>';
  const planRows = (result.plan||[]).map((step, idx)=>{
    const payload = step.payload!=null ? `<pre>${prettyJson(step.payload)}</pre>` : '<div class="meta">—</div>';
    return `<tr><td>${idx+1}</td><td>${escapeHtml(step.name||'')}</td><td>${escapeHtml(step.tool||'')}</td><td>${escapeHtml(step.description||'')}</td><td>${payload}</td></tr>`;
  }).join('');
  const planHtml = planRows
    ? `<table class="table"><thead><tr><th>#</th><th>Name</th><th>Tool</th><th>Description</th><th>Payload</th></tr></thead><tbody>${planRows}</tbody></table>`
    : '<div class="meta">No plan generated.</div>';
  const actionsRows = (result.actions||[]).map((action, idx)=>{
    const output = action.output!=null ? `<pre>${prettyJson(action.output)}</pre>` : '<div class="meta">—</div>';
    return `<tr><td>${idx+1}</td><td>${escapeHtml(action.step||action.name||'')}</td><td>${escapeHtml(action.status||'')}</td><td>${output}</td></tr>`;
  }).join('');
  const actionsHtml = actionsRows
    ? `<table class="table"><thead><tr><th>#</th><th>Step</th><th>Status</th><th>Output</th></tr></thead><tbody>${actionsRows}</tbody></table>`
    : '<div class="meta">No actions executed.</div>';
  const monitoringRows = (result.monitoring||[]).map(event=>{
    return `<tr><td>${escapeHtml(event.name||'')}</td><td>${escapeHtml(event.timestamp||'')}</td><td><pre>${prettyJson(event.payload)}</pre></td></tr>`;
  }).join('');
  const monitoringHtml = monitoringRows
    ? `<table class="table"><thead><tr><th>Event</th><th>Timestamp</th><th>Payload</th></tr></thead><tbody>${monitoringRows}</tbody></table>`
    : '<div class="meta">No monitoring events recorded.</div>';
  const summary = escapeHtml(result.summary||'No summary produced.');
  return `
    <div class="agent-run-summary">
      <div class="meta">Goal: <strong>${escapeHtml(result.goal||'')}</strong></div>
      <h4>Summary</h4>
      <div class="answer">${summary}</div>
      <h4>Insights</h4>
      ${insights}
      <h4>Plan</h4>
      ${planHtml}
      <h4>Actions</h4>
      ${actionsHtml}
      <h4>Monitoring</h4>
      ${monitoringHtml}
      <div class="meta">Memory writes this run: ${escapeHtml(result.memory_written)}</div>
    </div>
  `;
}

function attachAIAgentForm({ formId, goalId, contextId, prefsId, outputId, resetId }){
  const form = document.getElementById(formId);
  if(!form) return;
  const output = document.getElementById(outputId);
  function resetFields(){
    if(goalId){ const el = document.getElementById(goalId); if(el) el.value = ''; }
    if(contextId){ const el = document.getElementById(contextId); if(el) el.value = ''; }
    if(prefsId){ const el = document.getElementById(prefsId); if(el) el.value = ''; }
    if(output) output.innerHTML = 'No run yet.';
  }
  if(resetId){
    const r = document.getElementById(resetId); if(r) r.addEventListener('click', ()=> resetFields());
  }
  form.addEventListener('submit', async ev=>{
    ev.preventDefault();
    const goalEl = document.getElementById(goalId);
    const ctxEl = document.getElementById(contextId);
    const prefEl = document.getElementById(prefsId);
    const goal = goalEl?.value.trim();
    if(!goal){
      if(output) output.innerHTML = '<div class="meta">Goal required.</div>';
      return;
    }
    const body = { goal };
    try{
      if(ctxEl && ctxEl.value.trim()){
        body.context = JSON.parse(ctxEl.value);
      }
      if(prefEl && prefEl.value.trim()){
        body.preferences = JSON.parse(prefEl.value);
      }
    }catch(e){
      if(output) output.innerHTML = `<div class="meta">Invalid JSON: ${escapeHtml(e.message||e)}</div>`;
      return;
    }
    if(output) output.innerHTML = '<div class="meta">Running agent…</div>';
    const submitBtn = form.querySelector('button[type="submit"]');
    if(submitBtn){ submitBtn.disabled = true; submitBtn.dataset.prev = submitBtn.textContent; submitBtn.textContent = 'Running…'; }
    try{
      const res = await fetch('/api/agent/run', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      const data = await res.json().catch(()=>null);
      if(!res.ok){
        const msg = data && data.detail ? data.detail : res.statusText || 'Request failed';
        throw new Error(msg);
      }
      if(output) output.innerHTML = renderAgentRun(data);
    }catch(e){
      if(output) output.innerHTML = `<div class="meta">Error: ${escapeHtml(e.message||e)}</div>`;
    }finally{
      if(submitBtn){ submitBtn.disabled = false; submitBtn.textContent = submitBtn.dataset.prev || 'Run'; }
    }
  });
}

function setActiveTab(id){
  $$('.menu-item').forEach(b=>b.classList.toggle('active', b.dataset.tab===id));
  $$('.tab').forEach(t=>t.classList.toggle('active', t.id===`tab-${id}`));
}

// -------- Stock Tab Logic --------
async function stockLoad(){
  try{
    const r = await fetch('/api/stock/list');
    const j = await r.json();
    const modeBanner = $('#stock-mode-banner');
    if(modeBanner){
      const items = Array.isArray(j.items) ? j.items : [];
      const syntheticCount = items.filter(it=>it && it.synthetic).length;
      const inSyntheticMode = (document.body.dataset.stockMode || '').toLowerCase() === 'synthetic';
      if(inSyntheticMode || syntheticCount){
        const messageParts = [];
        if(inSyntheticMode){
          messageParts.push('Global stock mode is set to synthetic (demo/testing).');
        }
        if(syntheticCount){
          messageParts.push(`${syntheticCount} symbol${syntheticCount===1?' is':'s are'} currently using synthetic fallback.`);
        }
        modeBanner.innerHTML = `⚠️ ${messageParts.join(' ')} <span class="mono">unset STOCK_SYNTHETIC</span> to restore live quotes.`;
        modeBanner.style.display = 'flex';
      } else {
        modeBanner.style.display = 'none';
        modeBanner.textContent = '';
      }
    }
    const tb = $('#stock-table tbody');
    const rows = (j.items||[]).map(it=>{
      const pvc = it.prev_close!=null? Number(it.prev_close).toFixed(2): '';
      const lc = it.last_close!=null? Number(it.last_close).toFixed(2): '';
      const ph = it.pred_high!=null? Number(it.pred_high).toFixed(2): '';
      const pl = it.pred_low!=null? Number(it.pred_low).toFixed(2): '';
      const ent = it.entry!=null? Number(it.entry).toFixed(2): '';
      const ex = it.exit!=null? Number(it.exit).toFixed(2): '';
      const st = it.stop_loss!=null? Number(it.stop_loss).toFixed(2): '';
      return `<tr data-sym="${it.ticker}"><td>${it.ticker}</td><td>${pvc}</td><td>${lc}</td><td>${ph}</td><td>${pl}</td><td>${ent}</td><td>${ex}</td><td>${st}</td><td><button class="mini" data-act="chart">Chart</button><button class="mini" data-act="remove">✕</button></td></tr>`;
    }).join('');
    if(tb){
      tb.innerHTML = rows || '<tr><td colspan="9">No tickers yet.</td></tr>';
    }
    const trainStatus = $('#stock-train-status');
    if(trainStatus){ trainStatus.textContent = j.training? 'Training in progress…' : ''; }
    // Progress bar update
    const prog = j.progress || {}; const tp = $('#training-progress'); const fill = $('#training-progress-fill'); const txt = $('#training-progress-text');
    if (tp && fill && txt){
      if (prog.total>0){
        const pct = prog.percent!=null? prog.percent : (prog.done/prog.total*100);
        tp.style.display = 'block';
        fill.style.width = Math.min(100, pct).toFixed(1)+'%';
        txt.textContent = `${pct.toFixed(1)}% (${prog.done}/${prog.total})`;
        if (pct>=100 && !j.training){
          // Briefly keep visible then hide
          setTimeout(()=>{ if(tp) tp.style.display='none'; }, 2500);
        }
      } else {
        tp.style.display = 'none';
      }
    }

    // Auto-poll logic: if training in progress and no existing interval, start one
    if (j.training && tb){
      if (!window.__stockPollInterval){
        window.__stockPollInterval = setInterval(async ()=>{
          try{
            const rr = await fetch('/api/stock/list');
            const jj = await rr.json();
            // Update table and progress only (avoid recursive interval creation)
            const tb2 = $('#stock-table tbody');
            const rows2 = (jj.items||[]).map(it=>{
              const pvc2 = it.prev_close!=null? Number(it.prev_close).toFixed(2): '';
              const lc2 = it.last_close!=null? Number(it.last_close).toFixed(2): '';
              const ph2 = it.pred_high!=null? Number(it.pred_high).toFixed(2): '';
              const pl2 = it.pred_low!=null? Number(it.pred_low).toFixed(2): '';
              const ent2 = it.entry!=null? Number(it.entry).toFixed(2): '';
              const ex2 = it.exit!=null? Number(it.exit).toFixed(2): '';
              const st2 = it.stop_loss!=null? Number(it.stop_loss).toFixed(2): '';
              return `<tr data-sym="${it.ticker}"><td>${it.ticker}</td><td>${pvc2}</td><td>${lc2}</td><td>${ph2}</td><td>${pl2}</td><td>${ent2}</td><td>${ex2}</td><td>${st2}</td><td><button class="mini" data-act="chart">Chart</button><button class="mini" data-act="remove">✕</button></td></tr>`;
            }).join('');
            if (tb2) tb2.innerHTML = rows2 || '<tr><td colspan="9">No tickers yet.</td></tr>';
            const prog2 = jj.progress || {}; const tp2 = $('#training-progress'); const fill2 = $('#training-progress-fill'); const txt2 = $('#training-progress-text');
            if (tp2 && fill2 && txt2 && prog2.total>0){
              const pct2 = prog2.percent!=null? prog2.percent : (prog2.done/prog2.total*100);
              tp2.style.display='block';
              fill2.style.width = Math.min(100, pct2).toFixed(1)+'%';
              txt2.textContent = `${pct2.toFixed(1)}% (${prog2.done}/${prog2.total})`;
            }
            if (!jj.training){
              clearInterval(window.__stockPollInterval);
              window.__stockPollInterval = null;
              // One final full refresh to ensure consistency
              setTimeout(()=> stockLoad(), 400);
            }
          }catch(err){ console.warn('Auto stock poll error', err); }
  }, 4000); // increased interval to reduce upstream rate limiting
      }
    } else if (window.__stockPollInterval){
      clearInterval(window.__stockPollInterval);
      window.__stockPollInterval = null;
    }
  }catch(e){ console.error(e); }
}

async function stockAdd(){
  const raw = $('#stock-add-symbol').value.trim();
  if(!raw) return;
  // Allow space/comma/newline separated symbols
  const parts = raw.replace(/[\n,]+/g,' ').split(/\s+/).filter(Boolean);
  if(!parts.length) return;
  for(const p of parts){
    const sym = p.toUpperCase();
    if(!/^[A-Z][A-Z0-9\.\-]{0,9}$/.test(sym)) { continue; }
    try{
      await fetch('/api/stock/add',{method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({symbol:sym})});
    }catch(e){ console.warn('Add failed for', sym, e); }
    // brief stagger to avoid hammering upstream data source simultaneously
    await new Promise(r=> setTimeout(r, 120));
  }
  $('#stock-add-symbol').value='';
  stockLoad();
}

async function stockRemove(sym){
  await fetch('/api/stock/remove',{method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({symbol:sym})});
  stockLoad();
}

async function stockTrain(){
  await fetch('/api/stock/train',{method:'POST'});
  $('#stock-train-status').textContent='Training started…';
  // Initial reload; subsequent polling handled by auto-poll interval in stockLoad()
  setTimeout(()=> stockLoad(), 600);
}

async function stockChart(sym){
  const r = await fetch(`/api/stock/chart/${sym}`);
  const j = await r.json();
  const el = $('#stock-chart');
  // Ensure a meta panel exists (simple key metrics)
  let metaBox = $('#stock-chart-meta');
  if(!metaBox){
    metaBox = document.createElement('div');
    metaBox.id = 'stock-chart-meta';
    metaBox.className = 'chart-meta';
    el.parentElement?.insertBefore(metaBox, el);
  }
  const m = j.meta || {};
  const num = v=> (v==null || isNaN(v)) ? '—' : Number(v).toFixed(2);
  metaBox.innerHTML = `<div class="metrics-row">
    <span><strong>${sym}</strong></span>
    <span>Prev: ${num(m.prev_close)}</span>
    <span>Last: ${num(m.last_close)}</span>
    <span>Pred H: ${num(m.pred_high)}</span>
    <span>Pred L: ${num(m.pred_low)}</span>
    <span>Entry: ${num(m.entry)}</span>
    <span>Exit: ${num(m.exit)}</span>
    <span>Stop: ${num(m.stop_loss)}</span>
    <span>RSI14: ${num(m.rsi14)}</span>
    <span>ATR14: ${num(m.atr14)}</span>
  </div>`;
  if(!window.LightweightCharts){
    // lazy load script once
    if(!document.getElementById('lwcharts')){
      const s = document.createElement('script');
      s.id='lwcharts';
      s.src='https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js';
      s.onload=()=> renderChart();
      document.body.appendChild(s);
    } else {
      setTimeout(()=>renderChart(),200);
    }
  } else {
    renderChart();
  }
  function renderChart(){
    el.innerHTML='';
    const c = LightweightCharts.createChart(el, { layout:{background:{color:'#101722'}, textColor:'#C3D1E0'}, width: el.clientWidth, height: 300 });
    const s = c.addCandlestickSeries();
    s.setData(j.candles||[]);
    // Basic responsive behavior
    window.addEventListener('resize', ()=>{ try{ c.applyOptions({ width: el.clientWidth }); }catch{} });
  }
}

async function stockExport(){
  try{
    const r = await fetch('/api/stock/export');
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = 'stock_predictions.csv';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(()=> URL.revokeObjectURL(url), 2000);
  }catch(e){ alert('Export failed'); }
}

async function stockBacktest(){
  const row = document.querySelector('#stock-table tbody tr');
  if(!row){ alert('Add and train a ticker first.'); return; }
  const sym = row.dataset.sym;
  if(!sym){ return; }
  const out = $('#stock-backtest-out');
  out.textContent = 'Running backtest…';
  try{
    const r = await fetch(`/api/stock/backtest/${sym}`);
    const j = await r.json();
    if(j.metrics){
      out.textContent = `${sym} CAGR ${(j.metrics.CAGR*100).toFixed(2)}% | Sharpe ${j.metrics.Sharpe.toFixed(2)} | MaxDD ${(j.metrics.MaxDrawdown*100).toFixed(1)}% | Trades ${j.metrics.Trades}`;
    } else {
      out.textContent = 'Backtest returned no data';
    }
  }catch(e){ out.textContent = 'Backtest error'; }
}

document.addEventListener('click', (e)=>{
  const tr = e.target.closest('#stock-table tbody tr');
  if(tr && e.target.matches('button[data-act]')){
    const sym = tr.dataset.sym;
    const act = e.target.dataset.act;
    if(act==='remove') stockRemove(sym);
    if(act==='chart'){
      window.location.href = `/static/chart.html?symbol=${encodeURIComponent(sym)}`;
    }
  }
});

// Delegated handler for FIN-C Add buttons (decoupled: only user-driven addition)
document.addEventListener('click', async (e)=>{
  const btn = e.target.closest('button[data-act="add-stock"]');
  if(!btn) return;
  const sym = (btn.getAttribute('data-sym')||'').toUpperCase();
  if(!sym) return;
  btn.disabled = true; const orig = btn.textContent; btn.textContent='...';
  try{
    const r = await fetch('/api/stock/add', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ symbol: sym }) });
    if(!r.ok){ throw new Error(await r.text()||'Add failed'); }
    // Refresh stock list silently
    stockLoad();
    btn.textContent='Added';
  }catch(err){ console.warn('Add stock failed', err); btn.textContent='Err'; }
  setTimeout(()=>{ if(btn.textContent==='Added') btn.textContent=orig; btn.disabled=false; }, 1600);
});

function initStockTab(){
  $('#stock-add-btn')?.addEventListener('click', stockAdd);
  $('#stock-train-btn')?.addEventListener('click', stockTrain);
  $('#stock-refresh-btn')?.addEventListener('click', stockLoad);
  $('#stock-export-btn')?.addEventListener('click', stockExport);
  $('#stock-backtest-btn')?.addEventListener('click', stockBacktest);
  stockLoad();
}

// Health + LLM status
async function health(){
  try{
    const r = await fetch('/api/health');
    const j = await r.json();
    $('#health').textContent = `status: ${j.status}${j.in_memory? ' (in-memory)': ''}`;
    const prov = j.llm_provider || 'Unknown';
    const model = j.llm_model || '';
    $('#llm-badge').textContent = `LLM: ${prov}${model? ' • '+model: ''}`;
    const mode = (j.stock_mode || '').toLowerCase();
    document.body.dataset.stockMode = mode || '';
    const stockPill = $('#stock-mode-pill');
    if(stockPill){
      stockPill.classList.remove('warn','ok');
      const label = mode ? mode : 'unknown';
      stockPill.textContent = `Stock mode: ${label}`;
      if(mode === 'synthetic'){ stockPill.classList.add('warn'); }
      else if(mode){ stockPill.classList.add('ok'); }
      const cooldown = j.stock_fail_cooldown_sec;
      stockPill.title = `Current stock data mode${typeof cooldown === 'number' ? ` (fail cooldown ${cooldown}s)` : ''}`;
    }
    const pSel = $('#llm-provider');
    const mInp = $('#llm-model');
    if (pSel && !pSel.dataset.userTouched) {
      const pv = (prov || '').toLowerCase().includes('openai') ? 'openai' : 'mock';
      pSel.value = pv;
    }
    if (mInp && !mInp.dataset.userTouched && model) mInp.value = model;
  }catch{ $('#health').textContent = 'offline'; }
}

// Main tab: search
async function doSearch(ev){
  ev.preventDefault();
  const query = $('#search-query').value.trim();
  if(!query){ return; }
  $('#search-out').style.opacity = .6;
  const btn = $('#search-form button[type="submit"]');
  const spin = $('#search-spinner');
  if(btn){ btn.disabled = true; btn.dataset.prev = btn.textContent; btn.textContent = 'Searching…'; }
  if(spin){ spin.style.display = 'inline-block'; }
  try{
    const summarize = $('#search-summarize').checked;
    try{ localStorage.setItem('search_summarize', summarize ? '1':'0'); }catch{}
    const body = { query, summarize_sources: summarize };
    const r = await fetch('/api/search', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
    const j = await r.json();
    if(!r.ok){
      const msg = (j && (j.detail||j.message)) ? (j.detail||j.message) : r.statusText || 'Request failed';
      throw new Error(msg);
    }
    try{ localStorage.setItem('last_search_query', query); }catch{}
    $('#search-meta').textContent = `session: ${j.session_id} • ${new Date(j.timestamp).toLocaleString()}`;
    $('#search-answer').textContent = j.answer || '';
    $('#search-sources').innerHTML = (j.sources||[]).map(s=>`<li><a href="${s.url}" target="_blank">${s.title}</a>${s.snippet? ' – '+s.snippet: ''}</li>`).join('');
    $('#search-followups').innerHTML = (j.follow_up_questions||[]).map(x=>`<li>${x}</li>`).join('');
  } catch(err){
    $('#search-answer').textContent = '';
    $('#search-sources').innerHTML = '';
    $('#search-followups').innerHTML = '';
    $('#search-meta').textContent = '';
    const host = $('#search-out');
    if(host){
      const msg = (err && err.message) ? err.message : String(err);
      const div = document.createElement('div');
      div.className = 'notice';
      div.textContent = `Search failed: ${msg}`;
      // Replace any previous notices
      const old = host.querySelector('.notice');
      if(old) old.remove();
      host.prepend(div);
    }
  } finally {
    $('#search-out').style.opacity = 1;
    if(btn){ btn.disabled = false; btn.textContent = btn.dataset.prev || 'Search'; }
    if(spin){ spin.style.display = 'none'; }
  }
}

// FIN-C: quick scan
async function finScan(ev){
  ev.preventDefault();
  const prog = document.getElementById('fin-scan-progress');
  const progList = document.getElementById('fin-scan-progress-list');
  // Helper: fetch with timeout to avoid indefinite hangs
  const fetchWithTimeout = (url, opts={}, timeoutMs=25000) => {
    const ctrl = new AbortController();
    const id = setTimeout(()=>ctrl.abort(), timeoutMs);
    const q = fetch(url, { ...(opts||{}), signal: ctrl.signal });
    return q.finally(()=> clearTimeout(id));
  };
  let progTimer = null;
  const startProgress = () => {
    if(!prog) return; prog.style.display = 'block';
    const bar = prog.querySelector('.bar'); let w = 10, dir = 1;
    progTimer = setInterval(()=>{ w += dir * 5; if(w>=90) dir=-1; if(w<=10) dir=1; if(bar) bar.style.width = w+"%"; }, 120);
  };
  const stopProgress = () => {
    if(progTimer) { clearInterval(progTimer); progTimer = null; }
    if(prog){ const bar = prog.querySelector('.bar'); if(bar) bar.style.width = '100%'; setTimeout(()=>{ prog.style.display='none'; if(bar) bar.style.width='0%'; }, 300); }
  };
  const raw = $('#fin-scan-tickers').value.trim().replace(/[,]+/g,' ');
  const tickers = raw.split(/\s+/).filter(Boolean).map(s=>s.toUpperCase());
  if(!tickers.length){ return; }
  const use_intraday = $('#fin-scan-intraday').checked;
  // persist settings
  try{ localStorage.setItem('fin_scan_intraday', use_intraday ? '1':'0'); }catch{}
  try{ localStorage.setItem('fin_scan_tickers', tickers.join(' ')); }catch{}
  const body = { tickers, use_intraday, top_n: Math.min(10, tickers.length) };
  // Test hook: expose last scan request for E2E reliability
  try { window.__lastFinScanRequest = body; } catch {}
  const table = $('#fin-scan-table tbody');
  const form = ev.currentTarget || document.getElementById('fin-scan-form');
  const btn = form?.querySelector('button[type="submit"]');
  table.innerHTML = '<tr><td colspan="12">Loading…</td></tr>';
  if(btn){ btn.disabled = true; btn.dataset.prev = btn.textContent; btn.textContent = 'Scanning…'; }
  startProgress();
  // Initialize per-ticker progress list
  if (progList) {
    progList.innerHTML = '';
    tickers.forEach(t => {
      const row = document.createElement('div');
      row.className = 'progress-item';
      row.dataset.ticker = t;
      row.innerHTML = `<span class="sym">${t}</span><span class="status">queued</span>`;
      progList.appendChild(row);
    });
  }
  // Fire-and-forget per-ticker probing using /api/levels for user-visible progress
  (async () => {
    const concurrency = 3;
    let i = 0;
    async function worker() {
      while (i < tickers.length) {
        const idx = i++;
        const t = tickers[idx];
        const item = progList?.querySelector(`.progress-item[data-ticker="${t}"] .status`);
        try {
          if (item) item.textContent = 'checking…';
          window.dispatchEvent(new CustomEvent('fin-scan-progress', { detail: { ticker: t, status: 'checking' } }));
          const r = await fetchWithTimeout('/api/levels', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ticker: t, use_intraday }) }, 15000);
          const j = await r.json().catch(()=>({}));
          if (r.ok) {
            const mode = j && j.data_mode ? String(j.data_mode) : '';
            if (item) item.textContent = mode ? `ok (${mode})` : 'ok';
            window.dispatchEvent(new CustomEvent('fin-scan-progress', { detail: { ticker: t, status: 'ok', mode } }));
          } else {
            const msg = (j && (j.detail || j.message)) ? (j.detail || j.message) : 'error';
            if (item) item.textContent = `error`;
            window.dispatchEvent(new CustomEvent('fin-scan-progress', { detail: { ticker: t, status: 'error', message: msg } }));
          }
        } catch (e) {
          if (item) item.textContent = 'error';
          window.dispatchEvent(new CustomEvent('fin-scan-progress', { detail: { ticker: t, status: 'error' } }));
        }
      }
    }
    const workers = Array.from({ length: Math.min(concurrency, tickers.length) }, () => worker());
    await Promise.allSettled(workers);
  })();
  let __picksLen = 0;
  let __hadErr = false;
  let j;
  try{
    const r = await fetchWithTimeout('/api/scan-stocks', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) }, 30000);
    j = await r.json();
    // Keep picks in memory only (no implicit linkage to Stock tab)
    window.__lastScanPicks = j.picks||[]; // optional for user actions later
    if(Array.isArray(window.__lastScanPicks) && window.__lastScanPicks.length){
      const targetInput = $('#fin-tickers');
      if(targetInput){
        const combined = Array.from(new Set(window.__lastScanPicks.map(p=> (p?.ticker || '').toUpperCase()).filter(Boolean)));
        if(combined.length){
          targetInput.value = combined.join(' ');
        }
      }
    }
    const rows = (j.picks||[]).map(p=>{
      const src = p.data_mode ? `<span class="badge">${p.data_mode}</span>` : '';
      const bo = p.breakout_level!=null? p.breakout_level.toFixed(2): '';
      return `<tr>
        <td>${p.ticker}</td>
        <td>${(p.score!=null? Number(p.score).toFixed(3): '')}</td>
        <td>${p.last_price?.toFixed? p.last_price.toFixed(2): p.last_price}${p.as_of? `<div class=meta>${p.as_of}</div>`:''}</td>
        <td>${p.rsi14!=null? p.rsi14.toFixed(1): ''}</td>
        <td>${p.volume?.toLocaleString?.() || p.volume || ''}</td>
        <td>${p.avg_volume_20!=null? Number(p.avg_volume_20).toLocaleString(): ''}</td>
        <td>${p.breakout_level!=null? p.breakout_level.toFixed(2): ''}</td>
        <td>${p.atr14!=null? p.atr14.toFixed(2): ''}</td>
        <td>${p.sma20!=null? p.sma20.toFixed(2): ''}</td>
        <td>${p.sma50!=null? p.sma50.toFixed(2): ''}</td>
        <td>${src}</td>
        <td>${(p.reasons||[]).join(' • ')}</td>
        <td><button class="mini" data-act="add-stock" data-sym="${p.ticker}">Add</button></td>
      </tr>`;
    }).join('');
    table.innerHTML = rows || '<tr><td colspan="12">No results</td></tr>';
    // Build quick scanner markdown and links (with provisional plan)
    const md = [];
    const linkLines = [];
  (j.picks||[]).forEach(p=>{
      const t = p.ticker;
      const y = `https://finance.yahoo.com/quote/${t}`;
      const tv = `https://www.tradingview.com/symbols/${t}`;
      const f = `https://finviz.com/quote.ashx?t=${t}`;
      const plan = computeProvisionalPlan(p);
      md.push(`## ${t}`);
      if (plan.entry_low!=null && plan.entry_high!=null) md.push(`- Entry: $${plan.entry_low.toFixed(2)} – $${plan.entry_high.toFixed(2)}`);
      if (plan.stop_loss!=null) md.push(`- Stop-Loss: $${plan.stop_loss.toFixed(2)}`);
      if (plan.target1!=null || plan.target2!=null) md.push(`- Targets: ${[plan.target1, plan.target2].filter(v=>v!=null).map(v=>`$${Number(v).toFixed(2)}`).join(' / ')}`);
      if (plan.rr1!=null) md.push(`- Risk-Reward: ~${plan.rr1}:1`);
      const rsi = p.rsi14!=null && p.rsi14.toFixed ? p.rsi14.toFixed(1) : '';
      const sma20 = p.sma20!=null && p.sma20.toFixed ? p.sma20.toFixed(2) : null;
      const sma50 = p.sma50!=null && p.sma50.toFixed ? p.sma50.toFixed(2) : null;
      let techLine = `- Indicators & Technicals: RSI14 ${rsi} (50–70 preferred); `;
      if (p.last_price!=null && sma20 && sma50){
        const above = (p.last_price > Math.max(Number(sma20), Number(sma50))) ? 'above' : 'below';
        techLine += `Price ${above} 20/50-DMA (SMA20 ${sma20}, SMA50 ${sma50}) with rising volume`;
      } else {
        techLine += `Price above recent highs (breakout) with rising volume`;
      }
      md.push(techLine);
      const avgv = p.avg_volume_20!=null ? (p.avg_volume_20.toLocaleString?.() || p.avg_volume_20) : '';
      md.push(`- Liquidity & Volatility: AvgVol20 ${avgv}; Suitable for intraday moves (check spread and fills)`);
      md.push(`- Rationale: Volume-backed breakout, constructive trend, momentum in acceptable RSI band.`);
      md.push(`- Short Setup (if bearish momentum): Consider short only if the breakout fails on heavy volume and RSI rolls over.`);
      md.push(`- Links:`);
      md.push(`- Yahoo Finance: ${y}`);
      md.push(`- TradingView: ${tv}`);
      md.push(`- FinViz: ${f}`);
      linkLines.push(`- Yahoo Finance: ${y}\n- TradingView: ${tv}\n- FinViz: ${f}`);
    });
    const mdOut = $('#fin-scan-md');
    if (mdOut) mdOut.textContent = md.join('\n');
    const linksBox = $('#fin-scan-links');
    if (linksBox) linksBox.value = linkLines.join('\n\n');
    __picksLen = (j.picks||[]).length;
  } catch (err) {
    __hadErr = true;
    table.innerHTML = '<tr><td colspan="12">Error</td></tr>';
    try{ window.__toast && window.__toast('Quick Scan failed'); }catch{}
  } finally {
    // Always emit test hook so automation can synchronize even on failures
    try{
      if(typeof __picksLen !== 'number') __picksLen = 0;
      window.__lastFinScan = { tickers, picks: __picksLen, ts: Date.now(), error: __hadErr };
      window.dispatchEvent(new CustomEvent('fin-scan-done', { detail: window.__lastFinScan }));
    }catch{}
    stopProgress();
    if(btn){ btn.disabled = false; btn.textContent = btn.dataset.prev || 'Run Scanner'; }
  }
}

// ---- Market Activity Page ----
async function marketLoad(){
  const mostEl = document.getElementById('market-most');
  const gainEl = document.getElementById('market-gainers');
  const lossEl = document.getElementById('market-losers');
  const retailEl = document.getElementById('market-retail');
  if(!mostEl || !gainEl || !lossEl || !retailEl) return;
  try{
    const r = await fetch('/api/market/nasdaq/activity');
    const j = await r.json();
    function renderList(el, arr){
      el.innerHTML = (arr||[]).map(it=>{
        const sym = escapeHtml(it.ticker||'');
        const ch = (it.change_pct!=null? `${Number(it.change_pct).toFixed(2)}%` : '');
        const vol = (it.volume!=null? Number(it.volume).toLocaleString() : '');
        return `<li><strong>${sym}</strong> <span class="meta">${ch} ${vol}</span></li>`;
      }).join('');
      if(!el.innerHTML) el.innerHTML = '<li class="meta">No data</li>';
    }
    renderList(mostEl, j.most_active);
    renderList(gainEl, j.top_gainers);
    renderList(lossEl, j.top_losers);
    renderList(retailEl, j.retail_top5);
  }catch(e){
    mostEl.innerHTML = '<li class="meta">Failed to load.</li>';
    gainEl.innerHTML = lossEl.innerHTML = retailEl.innerHTML = '<li class="meta">—</li>';
  }
}

async function marketInit(){
  const refresh = document.getElementById('market-refresh');
  const agentSel = document.getElementById('market-agent');
  const trainBtn = document.getElementById('market-train');
  if(refresh){ refresh.addEventListener('click', marketLoad); }
  // populate agents
  if(agentSel){
    try{
      const r = await fetch('/api/agents');
      const j = await r.json();
      agentSel.innerHTML = (j.agents||[]).map(a=> `<option value="${a.id}">${escapeHtml(a.name||a.id)}</option>`).join('');
    }catch{}
  }
  if(trainBtn){
    trainBtn.addEventListener('click', async ()=>{
      const id = agentSel && agentSel.value;
      if(!id) return;
      trainBtn.disabled = true;
      try{
        await fetch(`/api/agents/${encodeURIComponent(id)}/learn/nasdaq-activity`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ include_symbols: true, max_symbols: 10 }) });
        window.__toast && window.__toast('Agent trained from Nasdaq activity');
      }catch(e){ console.warn('train failed', e); }
      finally { trainBtn.disabled = false; }
    });
  }
  marketLoad();
}

document.addEventListener('DOMContentLoaded', ()=>{
  const page = document.body?.dataset?.activeTab;
  if(page === 'market'){
    marketInit();
  }
  if(page === 'news'){
    newsActivityInit();
  }
  if(page === 'stock'){
    // Reuse the same loader to populate the section on the Stock page
    newsActivityInit();
  }
});

// FIN-C: setups
async function finSetups(ev){
  ev.preventDefault();
  const prog = document.getElementById('fin-setups-progress');
  const progList = document.getElementById('fin-setups-progress-list');
  const fetchWithTimeout = (url, opts={}, timeoutMs=25000) => {
    const ctrl = new AbortController();
    const id = setTimeout(()=>ctrl.abort(), timeoutMs);
    const q = fetch(url, { ...(opts||{}), signal: ctrl.signal });
    return q.finally(()=> clearTimeout(id));
  };
  let progTimer = null;
  const startProgress = () => {
    if(!prog) return; prog.style.display = 'block';
    const bar = prog.querySelector('.bar'); let w = 10, dir = 1;
    progTimer = setInterval(()=>{ w += dir * 5; if(w>=90) dir=-1; if(w<=10) dir=1; if(bar) bar.style.width = w+"%"; }, 120);
  };
  const stopProgress = () => {
    if(progTimer) { clearInterval(progTimer); progTimer = null; }
    if(prog){ const bar = prog.querySelector('.bar'); if(bar) bar.style.width = '100%'; setTimeout(()=>{ prog.style.display='none'; if(bar) bar.style.width='0%'; }, 300); }
  };
  const form = ev.currentTarget || $('#fin-setups-form');
  const submitBtn = form?.querySelector('button[type="submit"]');
  const tickerInput = $('#fin-tickers');
  const raw = (tickerInput?.value || '').trim().replace(/[,]+/g,' ');
  let tickers = raw.split(/\s+/).filter(Boolean).map(s=>s.toUpperCase());
  if(!tickers.length && Array.isArray(window.__lastScanPicks) && window.__lastScanPicks.length){
    tickers = Array.from(new Set(window.__lastScanPicks.map(p=> (p?.ticker || '').toUpperCase()).filter(Boolean)));
    if(tickers.length && tickerInput){
      tickerInput.value = tickers.join(' ');
    }
  }
  const table = $('#fin-setups-table tbody');
  if(!tickers.length){
    if(table) table.innerHTML = '<tr><td colspan="10">Add tickers above or run the Quick Stock Scanner first.</td></tr>';
    const setupsMdEl = $('#fin-setups-md');
    if (setupsMdEl) setupsMdEl.textContent = 'Enter tickers or run the Quick Stock Scanner before generating narrative setups.';
    const linksBox = $('#fin-setups-links');
    if(linksBox) linksBox.value = '';
    const setupsListEl = $('#fin-setups-list');
    if (setupsListEl) setupsListEl.innerHTML = '';
    return;
  }
  const use_intraday = $('#fin-intraday').checked;
  const plan_mode = $('#fin-plan').value;
  const risk_atr = Math.max(0.1, parseFloat($('#fin-risk-atr')?.value || '0.6'));
  const rr1_multiple = Math.max(0.5, parseFloat($('#fin-rr1')?.value || '2.0'));
  const rr2_multiple = Math.max(0.5, parseFloat($('#fin-rr2')?.value || '3.0'));
  // persist settings
  try{ localStorage.setItem('fin_setups_intraday', use_intraday ? '1':'0'); }catch{}
  try{ localStorage.setItem('fin_setups_tickers', tickers.join(' ')); }catch{}
  try{ localStorage.setItem('fin_setups_plan', plan_mode); }catch{}
  try{ localStorage.setItem('fin_setups_risk', String(risk_atr)); }catch{}
  try{ localStorage.setItem('fin_setups_rr1', String(rr1_multiple)); }catch{}
  try{ localStorage.setItem('fin_setups_rr2', String(rr2_multiple)); }catch{}
  const body = { tickers, use_intraday, top_n: Math.min(5, tickers.length), plan_mode, risk_atr, rr1_multiple, rr2_multiple };
  if(table) table.innerHTML = '<tr><td colspan="10">Loading…</td></tr>';
  if(submitBtn){
    submitBtn.disabled = true;
    submitBtn.dataset.prev = submitBtn.textContent;
    submitBtn.textContent = 'Generating…';
  }
  startProgress();
  // Initialize per-ticker progress for setups
  if (progList) {
    progList.innerHTML = '';
    tickers.forEach(t => {
      const row = document.createElement('div');
      row.className = 'progress-item';
      row.dataset.ticker = t;
      row.innerHTML = `<span class="sym">${t}</span><span class="status">queued</span>`;
      progList.appendChild(row);
    });
    // Background probe of levels as a proxy for per-ticker readiness
    (async ()=>{
      for (const t of tickers) {
        const item = progList.querySelector(`.progress-item[data-ticker="${t}"] .status`);
        try {
          if (item) item.textContent = 'checking…';
          const r = await fetchWithTimeout('/api/levels', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ticker: t, use_intraday }) }, 15000);
          const j = await r.json().catch(()=>({}));
          if (r.ok) {
            const mode = j && j.data_mode ? String(j.data_mode) : '';
            if (item) item.textContent = mode ? `ok (${mode})` : 'ok';
          } else {
            if (item) item.textContent = 'error';
          }
        } catch(e){
          if (item) item.textContent = 'error';
        }
      }
    })();
  }
  try{
    const r = await fetchWithTimeout('/api/scan-to-setups', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) }, 35000);
    const j = await r.json();
    if(!r.ok){
      const detail = j && (j.detail || j.message) ? (j.detail || j.message) : r.statusText || 'Request failed';
      throw new Error(detail);
    }
  window.__lastSetups = j.setups||[]; // retained only for user-driven actions
  const rows = (j.setups||[]).map(s=>{
      const entry = (s.entry_low!=null && s.entry_high!=null) ? `${s.entry_low.toFixed(2)}–${s.entry_high.toFixed(2)}` : '';
      const tgs = (s.target1!=null && s.target2!=null) ? `${s.target1.toFixed(2)} / ${s.target2.toFixed(2)}` : '';
      const rr = (s.rr1!=null && s.rr2!=null) ? `${s.rr1} / ${s.rr2}` : '';
  const src = s.data_mode ? `<span class=\"badge\">${s.data_mode}</span>` : '';
      return `<tr>
        <td>${s.ticker}</td>
        <td>${(s.score!=null? Number(s.score).toFixed(3): '')}</td>
        <td>${s.price?.toFixed? s.price.toFixed(2) : s.price}${s.as_of? `<div class=meta>${s.as_of}</div>`:''}</td>
        <td>${entry}</td>
        <td>${s.stop_loss?.toFixed? s.stop_loss.toFixed(2): ''}</td>
        <td>${tgs}</td>
        <td>${rr}</td>
        <td>${s.rsi14!=null? s.rsi14.toFixed(1): ''}</td>
        <td>${s.atr14!=null? s.atr14.toFixed(2): ''}</td>
        <td>${src}</td>
        <td><button class="mini" data-act="add-stock" data-sym="${s.ticker}">Add</button></td>
      </tr>`;
    }).join('');
    if(table) table.innerHTML = rows || '<tr><td colspan="10">No setups</td></tr>';
    const cards = (j.setups||[]).map(s=>{
      const y = `https://finance.yahoo.com/quote/${s.ticker}`;
      const f = `https://finviz.com/quote.ashx?t=${s.ticker}`;
      const tv = `https://www.tradingview.com/symbols/${s.ticker}`;
      const entry = (s.entry_low!=null && s.entry_high!=null) ? `${s.entry_low.toFixed(2)}–${s.entry_high.toFixed(2)}` : '';
      const tgs = (s.target1!=null && s.target2!=null) ? `${s.target1.toFixed(2)} / ${s.target2.toFixed(2)}` : '';
      const links = `<a href="${y}" target="_blank">Yahoo</a> • <a href="${tv}" target="_blank">TradingView</a> • <a href="${f}" target="_blank">FinViz</a>`;
      const refs = (s.sources||[]).map(src=>`<a href="${src.url}" target="_blank">${src.title}</a>`).join(' · ');
      return `<div class="card">
        <h4>${s.headline || (s.ticker + ' setup')}</h4>
        <div class="meta">${s.as_of? s.as_of+' • ': ''}${s.data_mode? 'source: '+s.data_mode: ''}</div>
        <p>${s.narrative || ''}</p>
        <p><strong>Plan</strong>: ${entry? 'entry '+entry+', ': ''}${s.stop_loss!=null? 'stop '+s.stop_loss.toFixed(2)+', ': ''}${tgs? 'targets '+tgs: ''}${(s.rr1!=null && s.rr2!=null)? ` (R:R ${s.rr1}/${s.rr2})`: ''}</p>
        <p>${links}</p>
        ${refs? `<div class="meta">Refs: ${refs}</div>`: ''}
      </div>`;
    }).join('');
    $('#fin-setups-list').innerHTML = cards;

    // Build links box like the screenshot
    const lines = (j.setups||[]).map(s=>{
      const base = s.ticker;
      const y = `https://finance.yahoo.com/quote/${base}`;
      const tv = `https://www.tradingview.com/symbols/${base}`;
      const f = `https://finviz.com/quote.ashx?t=${base}`;
      return `- Yahoo Finance: ${y}\n- TradingView: ${tv}\n- FinViz: ${f}`;
    });
    const linksBox = $('#fin-setups-links');
    if (linksBox) linksBox.value = lines.join('\n\n');

    // Build a markdown-style summary block
    const md = [];
    if ((j.setups||[]).length){
      md.push(`# U.S. Stocks Showing Bullish Breakout Setups`);
    }
    (j.setups||[]).forEach(s=>{
      const price = (s.price!=null && s.price.toFixed) ? `$${s.price.toFixed(2)}` : (s.price || '');
      const entry = (s.entry_low!=null && s.entry_high!=null) ? `$${s.entry_low.toFixed(2)} – $${s.entry_high.toFixed(2)}` : '';
      const stop = (s.stop_loss!=null && s.stop_loss.toFixed) ? `$${s.stop_loss.toFixed(2)}` : '';
      const t1 = (s.target1!=null && s.target1.toFixed) ? `$${s.target1.toFixed(2)}` : '';
      const t2 = (s.target2!=null && s.target2.toFixed) ? `$${s.target2.toFixed(2)}` : '';
      const rr = (s.rr1!=null) ? `~${s.rr1}:1` : '';
      const rsi = (s.rsi14!=null && s.rsi14.toFixed) ? s.rsi14.toFixed(1) : '';
      const avgv = (s.avg_volume_20!=null) ? s.avg_volume_20.toLocaleString?.() || s.avg_volume_20 : '';
      md.push(`\n## ${s.ticker}`);
      if (entry) md.push(`- Entry: ${entry}`);
      if (stop) md.push(`- Stop-Loss: ${stop}`);
      if (t1 || t2) md.push(`- Targets: ${[t1,t2].filter(Boolean).join(' / ')}`);
      if (rr) md.push(`- Risk-Reward: ${rr}`);
      md.push(`- Indicators & Technicals: RSI14 ${rsi} (50–70 preferred); Price above recent highs (breakout) with rising volume`);
      if (avgv) md.push(`- Liquidity & Volatility: AvgVol20 ${avgv}; Suitable for intraday moves (check spread and fills)`);
      md.push(`- Rationale: Volume-backed breakout, constructive trend, momentum in acceptable RSI band.`);
      md.push(`- Short Setup (if bearish momentum): Consider short only if the breakout fails on heavy volume and RSI rolls over.`);
      const y = `https://finance.yahoo.com/quote/${s.ticker}`;
      const tv = `https://www.tradingview.com/symbols/${s.ticker}`;
      const f = `https://finviz.com/quote.ashx?t=${s.ticker}`;
      md.push(`- Links:`);
      md.push(`  - Yahoo Finance: ${y}`);
      md.push(`  - TradingView: ${tv}`);
      md.push(`  - FinViz: ${f}`);
    });
    const mdOut = $('#fin-setups-md');
    if (mdOut) mdOut.textContent = md.join('\n');
  } catch(err){
    console.warn('Narrative setups failed', err);
    if(table) table.innerHTML = `<tr><td colspan="10">Error: ${escapeHtml(err && err.message ? err.message : String(err))}</td></tr>`;
    const setupsMdEl2 = $('#fin-setups-md');
    if (setupsMdEl2) setupsMdEl2.textContent = 'Unable to generate setups. Please try again or adjust tickers.';
    const linksBox = $('#fin-setups-links');
    if(linksBox) linksBox.value = '';
    const setupsListEl2 = $('#fin-setups-list');
    if (setupsListEl2) setupsListEl2.innerHTML = '';
    try{ window.__toast && window.__toast('Narrative Setups failed'); }catch{}
  } finally {
    stopProgress();
    if(submitBtn){
      submitBtn.disabled = false;
      submitBtn.textContent = submitBtn.dataset.prev || 'Generate Narrative Setups';
    }
  }
}

// News tab
async function doNews(ev){
  ev.preventDefault();
  const query = $('#news-query').value.trim();
  if(!query){ return; }
  const top_n = Math.max(1, Math.min(10, parseInt($('#news-topn').value||'3')));
  const use_intraday = $('#news-intraday').checked;
  $('#news-out').style.opacity = .6;
  try{
    // persist inputs
    try{ localStorage.setItem('news_query', query); }catch{}
    try{ localStorage.setItem('news_topn', String(top_n)); }catch{}
    try{ localStorage.setItem('news_intraday', use_intraday ? '1':'0'); }catch{}
    const body = { query, top_n, use_intraday };
    const r = await fetch('/api/discover-stocks', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
    const j = await r.json().catch(()=>({}));
    const meta = $('#news-meta');
    if(!r.ok){
      const detail = (j && (j.detail||j.message)) ? (j.detail||j.message) : r.statusText || 'Request failed';
      // Friendly guidance for missing Bing API key
      const hint = /bing|api\s*key|BING_API_KEY/i.test(String(detail))
        ? 'This feature requires a Bing Web Search API key. Set the environment variable BING_API_KEY and restart the server.'
        : 'News discovery is unavailable right now. Please try again later or configure a search provider.';
      if(meta){
        meta.innerHTML = `<div class="notice">${escapeHtml(hint)}<div class="meta" style="margin-top:6px;">Tip (PowerShell): <code>$env:BING_API_KEY = \"YOUR_KEY\"</code> then restart <code>run_backend.ps1</code>. Meanwhile, try the Quick Scanner in <a href="/static/fin.html">FIN‑C</a>.</div>${detail? `<div class="meta">Server said: ${escapeHtml(detail)}</div>`:''}</div>`;
      }
      $('#news-table tbody').innerHTML = '<tr><td colspan="5">News search not available (API key missing or provider error)</td></tr>';
      $('#news-sources').innerHTML = '';
      return;
    }
    // Success path
    const rows = (j.picks||[]).map(p=>`<tr>
      <td>${p.ticker}</td>
      <td>${p.last_price?.toFixed? p.last_price.toFixed(2): p.last_price}${p.as_of? `<div class=meta>${p.as_of}</div>`:''}</td>
      <td>${p.rsi14!=null? p.rsi14.toFixed(1): ''}</td>
      <td>${p.atr14!=null? p.atr14.toFixed(2): ''}</td>
      <td>${(p.reasons||[]).join(' • ')}</td>
    </tr>`).join('');
    $('#news-table tbody').innerHTML = rows || '<tr><td colspan="5">No picks</td></tr>';
    $('#news-sources').innerHTML = (j.sources||[]).map(s=>`<li><a href="${s.url}" target="_blank">${s.title}</a></li>`).join('');
    if(meta){ meta.textContent = `Results: ${(j.picks||[]).length} • Sources: ${(j.sources||[]).length}`; }
  } finally { $('#news-out').style.opacity = 1; }
}

// News tab: auto-refresh Nasdaq activity every 5 minutes
async function newsActivityLoad(){
  const most = document.getElementById('news-market-most');
  const gain = document.getElementById('news-market-gainers');
  const loss = document.getElementById('news-market-losers');
  const retail = document.getElementById('news-market-retail');
  const trendingEl = document.getElementById('news-trending');
  if(!most || !gain || !loss || !retail) return;
  try{
    const r = await fetch('/api/market/nasdaq/latest');
    const j = await r.json();
    const meta = document.getElementById('news-activity-meta');
    if (meta) {
      try{
        const ts = j.updated_at ? new Date(j.updated_at).toLocaleTimeString() : '';
        meta.textContent = ts ? `Updated ${ts}` : '';
      }catch{ meta.textContent = ''; }
    }
    const render = (el, arr)=>{
      el.innerHTML = (arr||[]).map(it=>{
        const sym = escapeHtml(it.ticker||'');
        const ch = (it.change_pct!=null? `${Number(it.change_pct).toFixed(2)}%` : '');
        return `<li><strong>${sym}</strong> <span class="meta">${ch}</span></li>`;
      }).join('');
      if(!el.innerHTML) el.innerHTML = '<li class="meta">No data</li>';
    };
    render(most, j.most_active);
    render(gain, j.top_gainers);
    render(loss, j.top_losers);
    render(retail, j.retail_top5);
    if(trendingEl){
      const arts = j.trending_articles||[];
      trendingEl.innerHTML = arts.map(a=>{
        const t = escapeHtml(a.title||'');
        const u = a.url || '#';
        const pub = escapeHtml(a.publisher||'');
        const age = escapeHtml(a.published||'');
        return `<li><a href="${u}" target="_blank">${t}</a> <span class="meta">${pub}${(pub&&age)?' · ':''}${age}</span></li>`;
      }).join('');
      if(!trendingEl.innerHTML) trendingEl.innerHTML = '<li class="meta">No articles</li>';
    }
  }catch(e){
    most.innerHTML = '<li class="meta">Failed to load.</li>';
    gain.innerHTML = loss.innerHTML = retail.innerHTML = '<li class="meta">—</li>';
    if(trendingEl) trendingEl.innerHTML = '<li class="meta">—</li>';
  }
}

let __newsActTimer = null;
function newsActivityInit(){
  newsActivityLoad();
  if(__newsActTimer) clearInterval(__newsActTimer);
  __newsActTimer = setInterval(newsActivityLoad, 5 * 60 * 1000);
  const btn = document.getElementById('news-activity-refresh');
  if(btn){ btn.addEventListener('click', ()=> newsActivityLoad()); }
}

// Learning tab: simple gallery with SVG examples
let LEARNING_CACHE = null;

function svgRect(x,y,w,h,fill,stroke='none'){
  return `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" stroke="${stroke}" />`;
}
function svgLine(x1,y1,x2,y2,stroke,width=2){
  return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${stroke}" stroke-width="${width}" />`;
}
function renderCandle(cx, open, close, high, low, color){
  const bodyTop = Math.min(open, close);
  const bodyH = Math.max(2, Math.abs(close-open));
  const wickTop = high;
  const wickBot = low;
  const body = svgRect(cx-8, bodyTop, 16, bodyH, color);
  const wick = svgLine(cx, wickTop, cx, bodyTop, color, 2) + svgLine(cx, bodyTop+bodyH, cx, wickBot, color, 2);
  return wick + body;
}

function renderPatternSvg(key){
  // Render a simple representative variant per key
  const W=160, H=120, base=80;
  let g = '';
  if(key==='bullish_engulfing'){
    g += renderCandle(60, 70, 90, 60, 100, '#e74c3c'); // small red
    g += renderCandle(100, 95, 65, 60, 105, '#10b981'); // large green engulfing
  } else if(key==='bearish_engulfing'){
    g += renderCandle(60, 65, 95, 55, 105, '#10b981');
    g += renderCandle(100, 60, 90, 50, 110, '#e74c3c');
  } else if(key==='hammer'){
    g += renderCandle(80, 70, 72, 70, 110, '#10b981'); // tiny body, long lower wick
  } else if(key==='shooting_star'){
    g += renderCandle(80, 70, 68, 30, 68, '#e74c3c'); // tiny body, long upper wick
  } else if(key==='morning_star'){
    g += renderCandle(50, 60, 90, 55, 100, '#e74c3c');
    g += renderCandle(80, 78, 80, 70, 100, '#bdc3c7');
    g += renderCandle(110, 85, 60, 55, 95, '#10b981');
  } else if(key==='evening_star'){
    g += renderCandle(50, 90, 60, 55, 100, '#10b981');
    g += renderCandle(80, 58, 60, 40, 85, '#bdc3c7');
    g += renderCandle(110, 60, 90, 55, 100, '#e74c3c');
  } else if(key==='doji'){
    g += renderCandle(80, 70, 70, 40, 100, '#bdc3c7');
  } else if(key==='flag_bull'){
    // flag pole up then small channel
    g += svgLine(30, 100, 60, 40, '#10b981', 3);
    g += svgRect(70, 55, 50, 20, 'none', '#999');
  } else if(key==='flag_bear'){
    g += svgLine(30, 40, 60, 100, '#e74c3c', 3);
    g += svgRect(70, 45, 50, 20, 'none', '#999');
  } else if(key==='cup_handle'){
    g += svgLine(30, 80, 50, 60, '#999', 2)+svgLine(50,60,80,60,'#999',2)+svgLine(80,60,100,80,'#999',2);
    g += svgRect(100, 70, 30, 10, 'none', '#999');
  } else if(key==='head_shoulders'){
    g += svgLine(30,80,50,50,'#e74c3c',2)+svgLine(50,50,70,80,'#e74c3c',2)+svgLine(70,80,90,40,'#e74c3c',2)+svgLine(90,40,110,80,'#e74c3c',2)+svgLine(110,80,130,60,'#e74c3c',2);
  }
  return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${g}</svg>`;
}

// Compute a provisional trading plan from scan results (client-side approximation)
function computeProvisionalPlan(p){
  const atr = Number(p.atr14 || 0) || 0;
  const bl = (p.breakout_level!=null) ? Number(p.breakout_level) : null;
  const last = Number(p.last_price || 0) || 0;
  let entry_low, entry_high, stop_loss, target1, target2, rr1;
  try{
    if (bl && bl > 0){
      const buf = atr ? 0.1 * atr : Math.max(0.001 * bl, 0.01);
      entry_low = bl + buf;
      entry_high = bl + (atr ? Math.max(0.4 * atr, buf) : 0.5);
      stop_loss = bl - (atr ? 0.6 * atr : 0.5);
      target1 = bl + (atr ? 1.0 * atr : (entry_high - entry_low) * 3);
      target2 = bl + (atr ? 1.6 * atr : (entry_high - entry_low) * 6);
    } else if (last) {
      entry_low = last - (atr ? 0.1 * atr : 0.2);
      entry_high = last + (atr ? 0.1 * atr : 0.2);
      stop_loss = last - (atr ? 0.8 * atr : 0.5);
      target1 = last + (atr ? 1.6 * atr : 0.8);
      target2 = last + (atr ? 2.4 * atr : 1.2);
    }
    if (entry_low!=null && stop_loss!=null){
      const risk = entry_low - stop_loss;
      rr1 = (target1!=null && risk > 0) ? Number(((target1 - entry_low)/risk).toFixed(1)) : undefined;
    }
  }catch{}
  return { entry_low, entry_high, stop_loss, target1, target2, rr1 };
}

function getLearningGridCols(grid){
  try{
    const cs = window.getComputedStyle(grid);
    const tpl = cs.gridTemplateColumns || '';
    let count = (tpl.match(/[^ ]+/g) || []).length;
    if (!count || tpl.includes('none')){
      const cw = grid.clientWidth || 0;
      count = Math.max(1, Math.floor(cw / 280));
    }
    return count;
  }catch{ return 3; }
}

function renderLearning(list){
  const grid = $('#learning-grid');
  if(!grid) return;
  // No slicing; CSS controls visibility of first N rows
  const cards = list.map(p=>{
    const badge = `<span class="badge">${p.bias}</span>`;
    const svg = renderPatternSvg(p.key);
    const refs = (p.refs||[]).map(r=>`${r.title||''}`).join(' · ');
    const imgs = (p.examples||[]).map(ex=>`<figure class="learn-fig"><img loading="lazy" src="${ex.img}" alt="${p.name} example"><figcaption>${ex.title||''}</figcaption></figure>`).join('');
    return `<div class="card">
      <h4>${p.name} ${badge}</h4>
      <div class="meta">${p.kind} • ${p.structure}</div>
      <div class="learn-svg">${svg}</div>
      <div class="learn-gallery">${imgs}</div>
      <p>${p.description}</p>
      <div class="notice">Refs: ${refs || '—'}</div>
    </div>`;
  }).join('');
  grid.innerHTML = cards || '<div class="meta">No patterns</div>';
}

function applyLearningFilters(){
  if(!LEARNING_CACHE) return;
  const q = ($('#learning-q')?.value || '').trim().toLowerCase();
  const showBull = $('#learning-bull')?.checked;
  const showBear = $('#learning-bear')?.checked;
  const structure = $('#learning-structure')?.value || 'any';
  let list = LEARNING_CACHE.slice();
  if(q){ list = list.filter(p=> p.name.toLowerCase().includes(q) || (p.description||'').toLowerCase().includes(q)); }
  if (showBull && showBear) {
    // include all, including neutral
  } else {
    list = list.filter(p=> (p.bias==='bullish' && showBull) || (p.bias==='bearish' && showBear));
  }
  if(structure !== 'any'){ list = list.filter(p=> (p.structure||'')===structure); }
  renderLearning(list);
}

async function loadLearning(){
  try{
    const r = await fetch('/static/learning.json', { cache: 'no-store' });
    const j = await r.json();
    LEARNING_CACHE = j.patterns || [];
    applyLearningFilters();
  }catch{
    const grid = $('#learning-grid');
    if(grid) grid.innerHTML = '<div class="meta">Failed to load learning content</div>';
  }
}

function init(){
  const pageMode = document.body.dataset.pageMode || 'dynamic';
  const forcedTab = document.body.dataset.activeTab || (()=>{
    try{
      const params = new URLSearchParams(window.location.search);
      return params.get('tab');
    }catch{
      return null;
    }
  })();

  function runStaticBootstrap(tab){
    switch(tab){
      case 'docs':
        loadWeights();
        break;
      case 'learning':
        loadLearning();
        break;
      case 'agents':
      case 'agent-run':
        refreshAgents();
        break;
      case 'stats':
        loadStats();
        break;
      case 'api':
        loadApiSpec();
        break;
      default:
        break;
    }
  }

  // Menu (skip theme toggle / non-tab buttons)
  if(pageMode !== 'static'){
    const tabButtons = [];
    $$('.menu-item').forEach(btn=>{
      const tab = btn.dataset.tab;
      if(!tab || tab === '_none') return;
      tabButtons.push(btn);
      btn.addEventListener('click', ev=>{
        ev?.preventDefault?.();
        setActiveTab(tab);
        try{ localStorage.setItem('active_tab', tab); }catch{/* ignore */}
      });
    });
    const savedTab = forcedTab || (()=>{ try{ return localStorage.getItem('active_tab'); }catch{ return null; } })();
    if(savedTab && tabButtons.some(btn=>btn.dataset.tab===savedTab)){
      setActiveTab(savedTab);
    } else {
      setActiveTab('main');
    }
  } else if(forcedTab){
    setActiveTab(forcedTab);
    runStaticBootstrap(forcedTab);
  } else if(pageMode === 'static'){
    runStaticBootstrap('main');
  }
  // Health
  health();
  setInterval(health, 15000);
  // LLM switcher controls
  const pSel = $('#llm-provider');
  const mInp = $('#llm-model');
  const applyBtn = $('#llm-apply');
  if (pSel) pSel.addEventListener('change', ()=> pSel.dataset.userTouched = '1');
  if (mInp) mInp.addEventListener('input', ()=> mInp.dataset.userTouched = '1');
  if (applyBtn) applyBtn.addEventListener('click', async ()=>{
    const provider = (pSel?.value || 'mock');
    const model = (mInp?.value || '').trim();
    applyBtn.disabled = true; applyBtn.textContent = '...';
    try{
      const body = model ? { provider, model } : { provider };
      const r = await fetch('/api/admin/llm', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      if(!r.ok){ const t = await r.text(); throw new Error(t||'Failed'); }
      localStorage.setItem('llm_provider', provider);
      if(model) localStorage.setItem('llm_model', model); else localStorage.removeItem('llm_model');
      await health();
    }catch(e){ alert('Failed to update LLM: ' + (e.message||e)); }
    finally{ applyBtn.disabled = false; applyBtn.textContent = 'Apply'; }
  });
  // Load persisted LLM
  const savedProv = localStorage.getItem('llm_provider');
  const savedModel = localStorage.getItem('llm_model');
  if (savedProv && pSel) { pSel.value = savedProv; }
  if (savedModel && mInp) { mInp.value = savedModel; }
  // Forms
  $('#search-form')?.addEventListener('submit', doSearch);
  $('#fin-scan-form')?.addEventListener('submit', finScan);
  $('#fin-setups-form')?.addEventListener('submit', finSetups);
  $('#news-form')?.addEventListener('submit', doNews);
  // Stock tab init
  if(document.getElementById('tab-stock')){
    initStockTab();
  }
  // Chart tab init
  if(document.getElementById('tab-chart')){
    initChartTab();
  }
  // Agents feature
  async function refreshAgents(selIds=['agent-learn-select','agent-query-select']){
    try{
      const r = await fetch('/api/agents');
      const j = await r.json();
      selIds.forEach(id=>{
        const sel = $('#'+id);
        if(!sel) return;
        sel.innerHTML = (j.agents||[]).map(a=>`<option value="${a.id}">${a.name}</option>`).join('');
        // restore previous selection
        const key = id==='agent-learn-select'? 'last_agent_learn':'last_agent_query';
        const saved = localStorage.getItem(key);
        if(saved && sel.querySelector(`option[value="${saved}"]`)) sel.value = saved;
      });
      // Populate agent settings select if present
      const settingsSel = $('#agent-settings-select');
      if(settingsSel){
        settingsSel.innerHTML = (j.agents||[]).map(a=>`<option value="${a.id}">${a.name}</option>`).join('');
        const savedSettings = localStorage.getItem('last_agent_settings');
        if(savedSettings && settingsSel.querySelector(`option[value="${savedSettings}"]`)){
          settingsSel.value = savedSettings;
        } else if(!settingsSel.value && settingsSel.options.length){
          settingsSel.value = settingsSel.options[0].value;
        }
        if(settingsSel.value){ loadAgentSettings(settingsSel.value, (j.agents||[])); }
      }
      // Auto run selects
      const autoSel = $('#agent-auto-select');
      if(autoSel){
        autoSel.innerHTML = (j.agents||[]).map(a=>`<option value="${a.id}">${a.name}</option>`).join('');
        const savedAuto = localStorage.getItem('last_agent_auto');
        if(savedAuto && autoSel.querySelector(`option[value="${savedAuto}"]`)){
          autoSel.value = savedAuto;
        } else if(!autoSel.value && autoSel.options.length){
          autoSel.value = autoSel.options[0].value;
        }
      }
      // Render management table
      const listHost = $('#agent-list');
      if(listHost){
        if(!j.agents || !j.agents.length){ listHost.textContent='No agents yet.'; }
        else {
          const rows = j.agents.map(a=>{
            const count = (a.knowledge||[]).length;
            return `<tr data-id="${a.id}"><td>${a.name}</td><td>${a.description||''}</td><td>${count}</td><td><button data-act="del-agent" data-id="${a.id}" class="danger">Delete</button></td></tr>`;
          }).join('');
          listHost.innerHTML = `<table class="table"><thead><tr><th>Name</th><th>Description</th><th>Knowledge</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
        }
      }
      // Refresh knowledge list for current selected in learn tab
      const kSel = $('#agent-learn-select');
      if(kSel && kSel.value){ await loadKnowledge(kSel.value); }
    }catch(e){ console.warn('agents load failed', e); }
  }
  async function loadKnowledge(agentId){
    const host = $('#agent-knowledge-list');
    if(!host) return;
    host.textContent = 'Loading knowledge…';
    try{
      // reuse list agents then pick specific
      const r = await fetch('/api/agents');
      const j = await r.json();
      const agent = (j.agents||[]).find(a=>a.id===agentId);
      if(!agent){ host.textContent='Agent not found'; return; }
      if(!agent.knowledge || !agent.knowledge.length){ host.textContent='No knowledge entries yet.'; return; }
      const rows = agent.knowledge.slice().sort((a,b)=> new Date(b.created_at)-new Date(a.created_at)).map(en=>{
        const srcs = (en.sources||[]).slice(0,4).map(s=>`<a href="${s.url}" target="_blank">${s.title}</a>`).join(' • ');
        return `<tr data-entry="${en.id}"><td>${en.topic}</td><td>${en.summary.replace(/</g,'&lt;').slice(0,160)}${en.summary.length>160?'…':''}</td><td>${srcs}</td><td>${new Date(en.created_at).toLocaleString()}</td><td><button class="danger" data-act="del-knowledge" data-entry="${en.id}" data-agent="${agent.id}">✕</button></td></tr>`;
      }).join('');
      host.innerHTML = `<table class="table"><thead><tr><th>Topic</th><th>Summary</th><th>Sources</th><th>Added</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
    }catch(e){ host.textContent='Failed to load knowledge'; }
  }
  const agentCreateForm = $('#agent-create-form');
  agentCreateForm?.addEventListener('submit', async ev=>{
    ev.preventDefault();
    const name = $('#agent-name').value.trim();
    if(!name) return;
    const description = $('#agent-desc').value.trim();
    const btn = agentCreateForm.querySelector('button[type=submit]');
    btn.disabled = true; btn.textContent='...';
    try{
      const r = await fetch('/api/agents', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ name, description })});
      if(!r.ok){ throw new Error(await r.text()); }
      await refreshAgents();
      $('#agent-learn-output').textContent = 'Agent created.';
      agentCreateForm.reset();
    }catch(e){ alert('Create failed: '+e.message); }
    finally{ btn.disabled=false; btn.textContent='Create'; }
  });
  // ---------- Autonomous Run Logic ----------
  let currentRunId = null;
  let autoPollTimer = null;
  function renderRun(run){
    const host = $('#agent-auto-logs');
    if(!host) return;
    if(!run){ host.textContent='No run'; return; }
    const rows = (run.logs||[]).map(l=>{
      const msgTxt = l.message||'';
      const highlight = /fallback|quota|error/i.test(msgTxt) ? ' class="fallback-log"' : '';
      const msg = msgTxt ? `<div class="meta">${msgTxt.replace(/</g,'&lt;')}</div>`:'';
      const summary = l.summary? `<div class="run-summary">${l.summary.replace(/</g,'&lt;')}</div>`:'';
      const srcs = (l.sources||[]).map(s=>`<a href="${s.url}" target="_blank">${s.title}</a>`).join(' · ');
      return `<tr${highlight}><td>${l.step}</td><td>${l.subquery.replace(/</g,'&lt;')}</td><td>${srcs}</td><td>${summary}${msg}</td></tr>`;
    }).join('');
    host.innerHTML = `<table class="table"><thead><tr><th>Step</th><th>Subquery</th><th>Sources</th><th>Summary / Messages</th></tr></thead><tbody>${rows}</tbody></table>`;
  }
  async function pollRun(){
    const statusEl = $('#agent-auto-status');
    if(!currentRunId){ return; }
    try{
      const r = await fetch(`/api/agent-runs/${currentRunId}`);
      if(!r.ok){ throw new Error('Run not found'); }
      const run = await r.json();
      statusEl.textContent = `Status: ${run.status} (step ${run.current_step}/${run.max_steps})`;
      renderRun(run);
      const cancelBtn = $('#agent-auto-cancel');
      if(cancelBtn) cancelBtn.disabled = run.status!=='running';
      if(run.status==='running'){
        autoPollTimer = setTimeout(pollRun, 2500);
      } else {
        currentRunId = null;
      }
    }catch(e){ statusEl.textContent = 'Error polling run'; currentRunId=null; }
  }
  const autoForm = $('#agent-auto-form');
  autoForm?.addEventListener('submit', async ev=>{
    ev.preventDefault();
    if(currentRunId){ return; }
    const agentId = $('#agent-auto-select').value;
    const goal = $('#agent-auto-goal').value.trim();
    const max_steps = parseInt($('#agent-auto-steps').value||'3')||3;
    const statusEl = $('#agent-auto-status');
    statusEl.textContent = 'Starting run…';
    try{
      const r = await fetch(`/api/agents/${agentId}/auto-run`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ goal, max_steps }) });
      const j = await r.json();
      if(!r.ok){ throw new Error(j.detail||'Failed'); }
      currentRunId = j.id;
      renderRun(j);
      pollRun();
      const cancelBtn = $('#agent-auto-cancel');
      if(cancelBtn) cancelBtn.disabled=false;
    }catch(e){ statusEl.textContent = 'Error: '+e.message; }
  });
  $('#agent-auto-cancel')?.addEventListener('click', async ()=>{
    if(!currentRunId) return;
    try{ await fetch(`/api/agent-runs/${currentRunId}/cancel`, { method:'POST' }); }catch{}
    setTimeout(pollRun, 400);
  });
  const learnForm = $('#agent-learn-form');
  learnForm?.addEventListener('submit', async ev=>{
    ev.preventDefault();
    const agentId = $('#agent-learn-select').value;
    const topic = $('#agent-topic').value.trim();
    if(!agentId || !topic) return;
    localStorage.setItem('last_agent_learn', agentId);
    const max_sources = parseInt($('#agent-max-sources').value||'6')||6;
    const out = $('#agent-learn-output');
    out.textContent = 'Learning…';
    try{
      const r = await fetch(`/api/agents/${agentId}/learn`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ topic, max_sources })});
      const j = await r.json();
      if(!r.ok){ throw new Error(j.detail||'learn failed'); }
      out.innerHTML = `Learned: ${j.entry.topic}`;
      if(Array.isArray(j.candles) && j.candles.length){
        // Lazy load lightweight-charts from CDN if not loaded
        async function ensureChartLib(){
          if(window.LightweightCharts) return;
          await new Promise((res, rej)=>{
            const s = document.createElement('script');
            s.src = 'https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js';
            s.onload = ()=>res(); s.onerror = ()=>rej(new Error('chart lib load failed')); document.head.appendChild(s);
          });
        }
        try{
          await ensureChartLib();
          const wrap = document.createElement('div');
          wrap.style.marginTop='8px';
          const chartDiv = document.createElement('div');
          chartDiv.style.width='100%';
          chartDiv.style.maxWidth='720px';
          chartDiv.style.height='320px';
          chartDiv.style.border='1px solid var(--border)';
          chartDiv.style.borderRadius='6px';
          wrap.appendChild(chartDiv);
          out.appendChild(wrap);
          const chart = LightweightCharts.createChart(chartDiv, { layout:{ background:{ type:'solid', color:'transparent' }, textColor:'var(--fg)'}, grid:{ vertLines:{ color:'#4442', visible:false}, horzLines:{ color:'#4442', visible:false}}, timeScale:{ borderVisible:false}, rightPriceScale:{ borderVisible:false } });
          const candleSeries = chart.addCandlestickSeries();
          // Map backend candle objects to chart format
          const data = j.candles.map(c=>({ time: c.t.split('T')[0], open: c.o, high: c.h, low: c.l, close: c.c }));
          candleSeries.setData(data);
          chart.timeScale().fitContent();
        }catch(e){
          const errDiv = document.createElement('div');
          errDiv.className='meta';
          errDiv.textContent = 'Chart failed: ' + (e.message||e);
          out.appendChild(errDiv);
        }
      }
      $('#agent-topic').value='';
      await loadKnowledge(agentId);
    }catch(e){ out.textContent = 'Error: '+e.message; }
  });
  const queryForm = $('#agent-query-form');
  queryForm?.addEventListener('submit', async ev=>{
    ev.preventDefault();
    const agentId = $('#agent-query-select').value;
    const question = $('#agent-question').value.trim();
    if(!agentId || !question) return;
    localStorage.setItem('last_agent_query', agentId);
    localStorage.setItem('last_agent_question', question);
    const top_k = parseInt($('#agent-topk').value||'5')||5;
    const ans = $('#agent-answer');
    const usedDiv = $('#agent-used-entries');
    const citesDiv = $('#agent-citations');
    ans.textContent = 'Thinking…'; usedDiv.innerHTML='';
    if(citesDiv) citesDiv.textContent='';
    try{
      const r = await fetch(`/api/agents/${agentId}/query`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ question, top_k })});
      const j = await r.json();
      if(!r.ok){ throw new Error(j.detail||'query failed'); }
      ans.textContent = j.answer;
      usedDiv.innerHTML = (j.used_entries||[]).map(en=>`<div class="meta"><strong>${en.topic}</strong>: ${en.summary.replace(/</g,'&lt;').slice(0,140)}${en.summary.length>140?'…':''}</div>`).join('');
      if(citesDiv && j.citations && j.citations.length){
        const items = j.citations.map((c,i)=>`<li>[${i+1}] <a href="${c}" target="_blank">${c}</a></li>`).join('');
        citesDiv.innerHTML = `<strong>Citations</strong><ol class="compact">${items}</ol>`;
      }
    }catch(e){ ans.textContent='Error: '+e.message; }
  });
  // Change knowledge list on agent select
  $('#agent-learn-select')?.addEventListener('change', ev=>{ const id = ev.target.value; if(id) loadKnowledge(id); });
  // Persist agent settings selection
  $('#agent-settings-select')?.addEventListener('change', ev=>{ try{ localStorage.setItem('last_agent_settings', ev.target.value); }catch{} });
  // Persist auto-run selection and steps
  $('#agent-auto-select')?.addEventListener('change', ev=>{ try{ localStorage.setItem('last_agent_auto', ev.target.value); }catch{} });
  (function(){
    const steps = document.getElementById('agent-auto-steps');
    if(!steps) return;
    const saved = localStorage.getItem('agent_auto_steps');
    if(saved){ steps.value = saved; }
    steps.addEventListener('change', ev=>{ try{ localStorage.setItem('agent_auto_steps', ev.target.value); }catch{} });
  })();
  // Lazy load agents when entering agents or agent-run tabs
  function attachAgentLazy(tab){
    const btn = $$('.menu-item').find(b=>b.dataset.tab===tab);
    if(btn){ let loaded=false; btn.addEventListener('click', ()=>{ if(!loaded){ loaded=true; refreshAgents(); } }); }
  }
  attachAgentLazy('agents');
  attachAgentLazy('agent-run');
  attachAIAgentForm({
    formId: 'ai-agent-form',
    goalId: 'ai-agent-goal',
    contextId: 'ai-agent-context',
    prefsId: 'ai-agent-preferences',
    outputId: 'ai-agent-output',
    resetId: 'ai-agent-reset'
  });
  attachAIAgentForm({
    formId: 'ai-agent-run-form',
    goalId: 'ai-agent-run-goal',
    contextId: 'ai-agent-run-context',
    prefsId: 'ai-agent-run-preferences',
    outputId: 'ai-agent-run-output',
    resetId: 'ai-agent-run-reset'
  });
  // Stats tab lazy load
  function loadStats(){
    const over = document.getElementById('stats-overview');
    const list = document.getElementById('stats-agents');
    if(!over || !list) return;
    over.textContent = 'Loading stats…';
    list.textContent = 'Loading…';
  fetch('/api/stats/agents').then(r=>r.json()).then(j=>{
      if(j.total_agents==null){ over.textContent='No data'; return; }
      let sysHtml = '';
      if(j.system && j.system.available){
        const s = j.system;
        const mem = s.memory||{}; const net = s.network||{}; const proc = s.process||{};
        const fm = (n)=> (typeof n==='number'? (n>10_000_000? (n/1024/1024).toFixed(1)+' MB': n.toString()): '—');
        sysHtml = `<div class="meta" style="margin-top:6px;">
          <strong>System</strong>: CPU ${s.cpu_percent?.toFixed? s.cpu_percent.toFixed(1):s.cpu_percent}% / ${s.cpu_count} cores • `+
          `Mem ${fm(mem.used)}/${fm(mem.total)} (${mem.percent||'0'}%) • `+
          `BW out ${(net.bw_out_per_sec? (net.bw_out_per_sec/1024).toFixed(1)+' KB/s':'—')} in ${(net.bw_in_per_sec? (net.bw_in_per_sec/1024).toFixed(1)+' KB/s':'—')} • `+
          `Sess in ${net.incoming_sessions||0} out ${net.outgoing_sessions||0} • PID ${proc.pid}
        </div>`;
      }
      over.innerHTML = `<strong>Totals</strong>: Agents ${j.total_agents} • Knowledge ${j.total_knowledge_entries} • Runs ${j.total_runs} `+
        `• Tokens ${j.total_tokens} • Avg tokens/entry ${Number(j.avg_tokens_per_entry||0).toFixed(1)} `+
        `<div class="meta">Runs by status: ${Object.entries(j.runs_by_status||{}).map(([k,v])=>`${k}: ${v}`).join(' | ')}</div>` + sysHtml;
      const rows = (j.agents||[]).map(a=>{
        const r = a.runs||{}; const lu = a.last_updated? new Date(a.last_updated).toLocaleString(): '—';
        const lrun = a.last_run_at? new Date(a.last_run_at).toLocaleString(): '—';
        return `<tr><td>${a.name}</td><td>${a.knowledge_count}</td><td>${a.total_tokens}</td><td>${Number(a.avg_tokens).toFixed(1)}</td>`+
          `<td>${r.total||0}</td><td>${r.running||0}</td><td>${r.succeeded||0}</td><td>${r.failed||0}</td><td>${r.cancelled||0}</td>`+
          `<td>${lu}</td><td>${lrun}</td></tr>`; }).join('');
      list.innerHTML = `<table class="table"><thead><tr><th>Name</th><th>Knowledge</th><th>Tokens</th><th>AvgTok</th><th>Runs</th>`+
        `<th>Running</th><th>Succ</th><th>Fail</th><th>Cancel</th><th>Updated</th><th>Last Run</th></tr></thead><tbody>${rows}</tbody></table>`;
      const last = document.getElementById('stats-last-refresh');
      if(last){ last.textContent = 'Last refresh: ' + new Date().toLocaleString(); }
    }).catch(()=>{ over.textContent='Failed to load stats'; list.textContent='Error'; });
  }
  const statsBtn = $$('.menu-item').find(b=>b.dataset.tab==='stats');
  if(statsBtn){ let loaded=false; statsBtn.addEventListener('click', ()=>{ if(!loaded){ loaded=true; loadStats(); applyStatsIntervalFromUI(); } }); }

  // Stats auto-refresh controls
  let statsTimer = null;
  function setStatsInterval(sec){
    try{ localStorage.setItem('stats_refresh_interval_sec', String(sec)); }catch{}
    if(statsTimer){ clearInterval(statsTimer); statsTimer = null; }
    const s = Number(sec)||0;
    if(s>0){ statsTimer = setInterval(()=> loadStats(), s*1000); }
  }
  function applyStatsIntervalFromUI(){
    const sel = document.getElementById('stats-refresh-interval');
    if(!sel) return;
    const v = parseInt(sel.value||'0')||0;
    setStatsInterval(v);
  }
  const statsSel = document.getElementById('stats-refresh-interval');
  if(statsSel){
    const saved = localStorage.getItem('stats_refresh_interval_sec');
    if(saved!=null){ statsSel.value = saved; }
    statsSel.addEventListener('change', ()=> applyStatsIntervalFromUI());
  }
  const statsRefreshBtn = document.getElementById('stats-refresh-now');
  if(statsRefreshBtn){ statsRefreshBtn.addEventListener('click', ()=> loadStats()); }

  // -------- API Tab (OpenAPI Explorer) --------
  async function loadApiSpec(){
    const host = $('#api-endpoints');
    if(!host) return;
    host.textContent = 'Loading OpenAPI…';
    try {
      const r = await fetch('/openapi.json', { cache:'no-store' });
      if(!r.ok) throw new Error('Failed: '+r.status);
      const spec = await r.json();
      const paths = spec.paths || {};
      const rows = [];
      Object.entries(paths).forEach(([path, methods])=>{
        Object.entries(methods).forEach(([method, meta])=>{
          const m = method.toUpperCase();
            const summary = (meta.summary || meta.description || '').split('\n')[0];
            const opId = meta.operationId || '';
            // Extract first-level requestBody schema properties if present
            let fields = [];
            try {
              const rb = meta.requestBody?.content || {};
              const appJson = rb['application/json']?.schema;
              if(appJson?.properties){
                fields = Object.keys(appJson.properties).slice(0,6);
              }
            } catch {}
            const fieldStr = fields.length? `<div class="meta">Fields: ${fields.join(', ')}</div>`: '';
            rows.push({ method:m, path, summary, opId, fieldStr });
        });
      });
      rows.sort((a,b)=> a.path.localeCompare(b.path) || a.method.localeCompare(b.method));
      function render(filter=''){
        const filt = filter.trim().toLowerCase();
        const filtered = filt? rows.filter(r=> r.path.toLowerCase().includes(filt) || r.method.toLowerCase().includes(filt) || r.summary.toLowerCase().includes(filt) ): rows;
        if(!filtered.length){ host.innerHTML = '<div class="meta">No matching endpoints.</div>'; return; }
        host.innerHTML = `<table class="table"><thead><tr><th>Method</th><th>Path</th><th>Summary</th><th></th></tr></thead><tbody>` + 
          filtered.map(r=>`<tr class="api-row" data-path="${r.path}" data-method="${r.method}"><td><span class="badge">${r.method}</span></td><td>${r.path}</td><td>${r.summary||''}${r.fieldStr}</td><td><button class="mini" data-act="copy-curl" title="Copy cURL">⧉</button></td></tr>`).join('') + '</tbody></table>';
      }
      render();
      const filterInput = $('#api-filter');
      filterInput?.addEventListener('input', ()=> render(filterInput.value));
      $('#api-refresh')?.addEventListener('click', ()=> loadApiSpec());
      host.addEventListener('click', ev=>{
        const tr = ev.target.closest('tr.api-row');
        if(!tr) return;
        // Expand: fetch /openapi.json already loaded; show raw JSON for this op under row (toggle)
        const path = tr.dataset.path; const method = tr.dataset.method?.toLowerCase();
        if(!path || !method) return;
        const existing = tr.nextElementSibling;
        if(existing && existing.classList.contains('api-detail')){ existing.remove(); return; }
        // Build detail
        let detailHtml = '';
        try{
          const opMeta = spec.paths?.[path]?.[method] || {};
          detailHtml += '<div style="padding:8px 4px;">';
          if(opMeta.description){ detailHtml += `<div class=meta>${opMeta.description.replace(/</g,'&lt;')}</div>`; }
          // Parameters list
          if(Array.isArray(opMeta.parameters) && opMeta.parameters.length){
            detailHtml += '<div><strong>Parameters</strong><ul style="margin:4px 0;">' + opMeta.parameters.map(p=>`<li><code>${p.name}</code> (${p.in})${p.required? ' *':''}</li>`).join('') + '</ul></div>';
          }
          // Request body short schema
          const rb = opMeta.requestBody?.content?.['application/json']?.schema;
          if(rb?.properties){
            detailHtml += '<div><strong>Request Body</strong><ul style="margin:4px 0;">'+ Object.entries(rb.properties).slice(0,12).map(([k,v])=>`<li><code>${k}</code>${v?.type? ' : '+v.type:''}</li>`).join('') + '</ul></div>';
          }
          // Responses summary
          const res = opMeta.responses || {};
          const resKeys = Object.keys(res).slice(0,6);
            if(resKeys.length){
              detailHtml += '<div><strong>Responses</strong><ul style="margin:4px 0;">'+ resKeys.map(code=>`<li><code>${code}</code> ${(res[code].description||'').split('\n')[0]}</li>`).join('') + '</ul></div>';
            }
          detailHtml += '</div>';
        }catch(e){ detailHtml = '<div class="meta">Failed to build details</div>'; }
        // Add simple cURL example (assume JSON if POST/PUT/PATCH)
        const curlMethod = method.toUpperCase();
        const base = location.origin;
        let curl = `curl -X ${curlMethod} \"${base}${path}\"`;
        if(['POST','PUT','PATCH'].includes(curlMethod)){
          curl += ` -H 'Content-Type: application/json' -d '{ }'`;
        }
        detailHtml += `<div style=\"padding:6px 4px;border-top:1px solid #1c2733;\"><strong>cURL</strong><pre style=\"white-space:pre-wrap;font-size:12px;\" class=\"curl-block\">${curl}</pre><button class=\"mini copy-curl-inline\">Copy</button></div>`;
        const det = document.createElement('tr');
        det.className='api-detail';
        det.innerHTML = `<td colspan=\"4\" style=\"background:#0f141c;\">${detailHtml}</td>`;
        tr.insertAdjacentElement('afterend', det);
      });
      // Copy button handler (table level)
      host.addEventListener('click', ev=>{
        const btn = ev.target.closest('button[data-act="copy-curl"]');
        if(btn){
          const row = btn.closest('tr.api-row');
            if(!row) return;
            const method = row.dataset.method; const path = row.dataset.path; if(!method||!path) return;
            let cmd = `curl -X ${method} \"${location.origin}${path}\"`;
            if(['POST','PUT','PATCH'].includes(method)) cmd += " -H 'Content-Type: application/json' -d '{ }'";
            navigator.clipboard?.writeText(cmd).then(()=>{ btn.textContent='✓'; setTimeout(()=> btn.textContent='⧉', 1200); });
        }
        const inline = ev.target.closest('.copy-curl-inline');
        if(inline){
          const pre = inline.parentElement.querySelector('.curl-block');
          if(pre){
            const txt = pre.textContent||'';
            navigator.clipboard?.writeText(txt).then(()=>{ inline.textContent='Copied'; setTimeout(()=> inline.textContent='Copy', 1400); });
          }
        }
      });
    } catch(e){ host.textContent = 'Failed to load OpenAPI: ' + (e.message||e); }
  }
  const apiBtn = $$('.menu-item').find(b=>b.dataset.tab==='api');
  if(apiBtn){ let loaded=false; apiBtn.addEventListener('click', ()=>{ if(!loaded){ loaded=true; loadApiSpec(); } }); }

  if(pageMode === 'static'){
    const activeTab = document.body.dataset.activeTab || '';
    if(activeTab === 'learning'){ loadLearning(); }
    if(activeTab === 'docs'){ loadWeights(); }
    if(activeTab === 'stats'){ loadStats(); }
    if(activeTab === 'api'){ loadApiSpec(); }
    if(activeTab === 'agents' || activeTab === 'agent-run'){ refreshAgents(); }
  }
  // Delegated clicks for deletions
  document.body.addEventListener('click', async ev=>{
    const btn = ev.target.closest('button[data-act]');
    if(!btn) return;
    const act = btn.dataset.act;
    if(act==='del-agent'){
      const id = btn.dataset.id;
      if(!id) return; if(!confirm('Delete this agent and all its knowledge?')) return;
      btn.disabled = true; btn.textContent='...';
      try{
        const r = await fetch(`/api/agents/${id}`, { method:'DELETE' });
        if(!r.ok){ throw new Error(await r.text()); }
        await refreshAgents();
      }catch(e){ alert('Delete failed: '+(e.message||e)); }
    } else if(act==='del-knowledge'){
      const entryId = btn.dataset.entry; const agentId = btn.dataset.agent;
      if(!entryId || !agentId) return; if(!confirm('Delete this knowledge entry?')) return;
      btn.disabled = true; btn.textContent='...';
      try{
        const r = await fetch(`/api/agents/${agentId}/knowledge/${entryId}`, { method:'DELETE' });
        if(!r.ok){ throw new Error(await r.text()); }
        await loadKnowledge(agentId);
        await refreshAgents();
      }catch(e){ alert('Delete failed: '+(e.message||e)); }
    }
  });
  // Load specific agent settings into form
  function loadAgentSettings(agentId, agentsCache=null){
    try{
      let agent=null;
      if(agentsCache){ agent = (agentsCache||[]).find(a=>a.id===agentId); }
      const providerSel = $('#agent-settings-provider');
      const modelInp = $('#agent-settings-model');
      const promptTa = $('#agent-settings-prompt');
      if(!agent){ return; }
      providerSel.value = agent.llm_provider || '';
      modelInp.value = agent.llm_model || '';
      promptTa.value = agent.system_prompt || '';
    }catch(e){ /* silent */ }
  }
  $('#agent-settings-select')?.addEventListener('change', ev=>{
    const id = ev.target.value; if(id) refreshAgents([]); // triggers settings load
  });
  const settingsForm = $('#agent-settings-form');
  settingsForm?.addEventListener('submit', async ev=>{
    ev.preventDefault();
    const agentId = $('#agent-settings-select').value;
    if(!agentId) return;
    const provider = $('#agent-settings-provider').value.trim();
    const model = $('#agent-settings-model').value.trim();
    const system_prompt = $('#agent-settings-prompt').value.trim();
    const body = { llm_provider: provider||null, llm_model: model||null, system_prompt: system_prompt||null };
    const out = $('#agent-settings-output');
    out.textContent = 'Saving…';
    try{
      const r = await fetch(`/api/agents/${agentId}/settings`, { method:'PATCH', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      const j = await r.json();
      if(!r.ok){ throw new Error(j.detail||'Failed'); }
      out.textContent = 'Saved';
      await refreshAgents();
    }catch(e){ out.textContent = 'Error: '+e.message; }
  });
  // Weights editor (Docs)
  async function loadWeights(){
    const host = $('#weights-editor');
    if(!host) return;
    host.textContent = 'Loading…';
    try{
      const r = await fetch('/api/admin/weights');
      const j = await r.json();
      const w = j.weights || {};
      const keys = Object.keys(w);
      if(!keys.length){ host.textContent = 'No weights available.'; return; }
      const rows = keys.sort().map(k=>`<tr><td>${k}</td><td><input data-k="${k}" type="number" step="0.01" value="${w[k]}"></td></tr>`).join('');
      host.innerHTML = `<table class="table"><thead><tr><th>Feature</th><th>Weight</th></tr></thead><tbody>${rows}</tbody></table>`;
    }catch(e){ host.textContent = 'Failed to load weights'; }
  }
  async function saveWeights(){
    const host = $('#weights-editor');
    if(!host) return;
    const inputs = $$('input[data-k]', host);
    const weights = {};
    inputs.forEach(inp=>{ const k = inp.dataset.k; const v = parseFloat(inp.value); if(isFinite(v)) weights[k] = v; });
    const btn = $('#weights-save');
    if(btn){ btn.disabled = true; btn.textContent = 'Saving…'; }
    try{
      const r = await fetch('/api/admin/weights', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ weights }) });
      if(!r.ok){ const t = await r.text(); throw new Error(t||'Save failed'); }
      await loadWeights();
      alert('Weights updated');
    }catch(e){ alert('Failed to save weights: ' + (e.message||e)); }
    finally{ if(btn){ btn.disabled = false; btn.textContent = 'Save'; } }
  }
  $('#weights-refresh')?.addEventListener('click', loadWeights);
  $('#weights-save')?.addEventListener('click', saveWeights);
  const docsBtn = $$('.menu-item').find(b=>b.dataset.tab==='docs');
  if(docsBtn){ let loaded = false; docsBtn.addEventListener('click', ()=>{ if(!loaded){ loaded = true; loadWeights(); } }); }

  // Learning: wire filters and lazy load
  $('#learning-q')?.addEventListener('input', applyLearningFilters);
  $('#learning-bull')?.addEventListener('change', applyLearningFilters);
  $('#learning-bear')?.addEventListener('change', applyLearningFilters);
  $('#learning-structure')?.addEventListener('change', applyLearningFilters);
  const learnBtn = $$('.menu-item').find(b=>b.dataset.tab==='learning');
  if(learnBtn){
    let loaded = false;
    learnBtn.addEventListener('click', ()=>{ if(!loaded){ loaded = true; loadLearning(); } });
  }
  // Re-render learning on resize to maintain row skipping
  window.addEventListener('resize', ()=>{ if($('#tab-learning')?.classList.contains('active')) applyLearningFilters(); });
  // Copy-to-clipboard (About page)
  document.body.addEventListener('click', ev=>{
    const btn = ev.target.closest('button[data-copy]');
    if(!btn) return;
    const text = btn.getAttribute('data-copy');
    if(!text) return;
    if(!navigator.clipboard || !navigator.clipboard.writeText){
      alert('Clipboard API unavailable in this browser.');
      return;
    }
    navigator.clipboard.writeText(text).then(()=>{
      const orig = btn.textContent;
      btn.textContent = 'Copied!';
      setTimeout(()=> btn.textContent = orig, 1400);
    }).catch(()=> alert('Copy failed'));
  });
}

// ---- Chart page ----
let CHART_OBJ = null;
let CHART_PRICE = null;
let CHART_OVL = [];
let CHART_DATA = null;

function sma(values, len){
  const out=[]; let sum=0;
  for(let i=0;i<values.length;i++){
    sum += values[i];
    if(i>=len) sum -= values[i-len];
    out.push(i>=len-1 ? sum/len : null);
  }
  return out;
}
function ema(values, len){
  const out=[]; const k = 2/(len+1); let prev=null;
  for(let i=0;i<values.length;i++){
    const v = values[i];
    prev = prev==null ? v : (v - prev)*k + prev;
    out.push(prev);
  }
  return out;
}
function rsi(values, len){
  const out=[]; let gain=0, loss=0;
  for(let i=1;i<values.length;i++){
    const ch = values[i]-values[i-1];
    const g = Math.max(0,ch), l = Math.max(0,-ch);
    if(i<=len){ gain+=g; loss+=l; out.push(null); continue; }
    const avgG = (gain*(len-1)+g)/len;
    const avgL = (loss*(len-1)+l)/len;
    gain = avgG; loss = avgL;
    const rs = avgL===0 ? 100 : 100 - (100/(1+avgG/avgL));
    out.push(rs);
  }
  out.unshift(null); // align length
  return out;
}
function vwap(candles){
  const out=[]; let cumPV=0, cumVol=0;
  for(const c of candles){
    const tp = (c.high+c.low+c.close)/3;
    const v = c.volume||0;
    cumPV += tp*v; cumVol += v;
    out.push(cumVol? cumPV/cumVol : null);
  }
  return out;
}

async function loadChartData(sym){
  const r = await fetch(`/api/stock/chart/${sym}`);
  const j = await r.json();
  return j;
}

function ensureLwCharts(cb){
  if(window.LightweightCharts) return cb();
  let s = document.getElementById('lwcharts');
  if(!s){
    s = document.createElement('script');
    s.id='lwcharts';
    s.src='https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js';
    s.onload=cb; document.body.appendChild(s);
  } else {
    s.onload=cb; // if cached it will call immediately
  }
}

function drawChart(j){
  // Remove any existing chart instance to ensure only one candlestick view
  try{ if(window.CHART_OBJ && typeof window.CHART_OBJ.remove === 'function'){ window.CHART_OBJ.remove(); } }catch{}
  const el = document.getElementById('chart-canvas');
  el.innerHTML='';
  const c = LightweightCharts.createChart(el, { layout:{background:{color:'#101722'}, textColor:'#C3D1E0'}, width: el.clientWidth, height: 420 });
  const price = c.addCandlestickSeries();
  price.setData(j.candles||[]);
  CHART_OBJ = c; CHART_PRICE = price; CHART_OVL = []; CHART_DATA = j;
  // Update chart meta with ticker and last close
  try{
    const info = j && j.meta ? j.meta : {};
    const sym = (window.CHART_SYMBOL || info.symbol || '').toUpperCase();
    const last = info.last_close!=null ? Number(info.last_close).toFixed(2) : (j.candles && j.candles.length ? Number(j.candles[j.candles.length-1].close).toFixed(2) : '—');
    const elMeta = document.getElementById('chart-meta');
    if(elMeta){ elMeta.textContent = sym ? `${sym} • Last ${last}` : `Last ${last}`; }
  }catch{}
  window.addEventListener('resize', ()=>{ try{ c.applyOptions({ width: el.clientWidth }); }catch{} });
}

function addOverlayLine(name, values, color){
  const line = CHART_OBJ.addLineSeries({ color, lineWidth: 2, title: name });
  const data = (CHART_DATA.candles||[]).map((c,i)=> ({ time: c.time, value: values[i] }))
    .filter(p=> p.value!=null);
  line.setData(data);
  CHART_OVL.push(line);
}

function applyIndicator(){
  if(!CHART_OBJ || !CHART_DATA) return;
  // clear overlays
  for(const s of CHART_OVL){ try{ CHART_OBJ.removeSeries(s); }catch{} }
  CHART_OVL = [];
  const sel = document.getElementById('ind-select').value;
  const len = Number(document.getElementById('ind-len').value||20);
  const shortLen = Number(document.getElementById('ind-short').value||9);
  const longLen = Number(document.getElementById('ind-long').value||21);
  const closes = (CHART_DATA.candles||[]).map(c=> c.close);
  if(sel==='sma' || sel==='ma'){
    addOverlayLine('SMA', sma(closes, len), '#10b981');
  } else if(sel==='ema'){
    addOverlayLine('EMA', ema(closes, len), '#f59e0b');
  } else if(sel==='macross'){
    addOverlayLine('MA Short', sma(closes, shortLen), '#22c55e');
    addOverlayLine('MA Long', sma(closes, longLen), '#ef4444');
  } else if(sel==='rsi'){
    addOverlayLine('RSI', rsi(closes, len), '#60a5fa');
  } else if(sel==='vwap'){
    addOverlayLine('VWAP', vwap(CHART_DATA.candles||[]), '#a78bfa');
  }
}

function setIndControls(){
  const sel = document.getElementById('ind-select');
  const wrapLen = document.getElementById('ind-len-wrap');
  const wrapS = document.getElementById('ind-short-wrap');
  const wrapL = document.getElementById('ind-long-wrap');
  const val = sel.value;
  wrapLen.style.display = (val==='sma' || val==='ema' || val==='ma' || val==='rsi') ? '' : 'none';
  const isCross = (val==='macross');
  wrapS.style.display = isCross ? '' : 'none';
  wrapL.style.display = isCross ? '' : 'none';
}

function genPine(){
  const sel = document.getElementById('ind-select').value;
  const len = Number(document.getElementById('ind-len').value||20);
  const sL = Number(document.getElementById('ind-short').value||9);
  const lL = Number(document.getElementById('ind-long').value||21);
  let code = `//@version=5\nindicator("YGH ${sel.toUpperCase()}", overlay=true)\n`;
  if(sel==='sma' || sel==='ma'){
    code += `len = input.int(${len}, minval=2)\nplot(ta.sma(close, len), color=color.new(color.green, 0), title="SMA")\n`;
  } else if(sel==='ema'){
    code += `len = input.int(${len}, minval=2)\nplot(ta.ema(close, len), color=color.new(color.orange, 0), title="EMA")\n`;
  } else if(sel==='macross'){
    code += `short = input.int(${sL}, minval=2)\nlong = input.int(${lL}, minval=2)\nplot(ta.sma(close, short), color=color.new(color.green, 0), title="MA Short")\nplot(ta.sma(close, long), color=color.new(color.red, 0), title="MA Long")\n`;
  } else if(sel==='rsi'){
    code += `len = input.int(${len}, minval=2)\nr = ta.rsi(close, len)\nplot(r, color=color.new(color.blue, 0), title="RSI")\n`;
  } else if(sel==='vwap'){
    code += `plot(ta.vwap, color=color.new(color.purple, 0), title="VWAP")\n`;
  } else {
    code += `plot(close, color=color.new(color.gray, 50), title="Price")\n`;
  }
  document.getElementById('pine-code').value = code;
}

// --- Strategy: MA Cross + RSI filter + EMA trend ---
function runStrategy(){
  if(!CHART_DATA || !CHART_DATA.candles || CHART_DATA.candles.length<30){
    const s = document.getElementById('strat-summary'); if(s) s.textContent='Not enough data';
    return;
  }
  const candles = CHART_DATA.candles;
  const closes = candles.map(c=> c.close);
  // Params: short/long for MA cross (SMA), RSI len, EMA trend len, RSI thresholds
  const shortLen = Number(document.getElementById('ind-short')?.value||9);
  const longLen = Number(document.getElementById('ind-long')?.value||21);
  const rsiLen = Number(document.getElementById('ind-len')?.value||14);
  const emaLen = Number(document.getElementById('strat-ema-len')?.value || Math.max(10, Math.round((shortLen+longLen)/2)));
  const rsiBuy = Number(document.getElementById('strat-rsi-buy')?.value || 50);
  const rsiSell = Number(document.getElementById('strat-rsi-sell')?.value || 45);
  const feePct = Number(document.getElementById('strat-fee-pct')?.value || 0) / 100.0;
  const slipPct = Number(document.getElementById('strat-slip-pct')?.value || 0) / 100.0;
  const minHold = Math.max(0, Number(document.getElementById('strat-min-hold')?.value||0));
  const cooldownBars = Math.max(0, Number(document.getElementById('strat-cooldown')?.value||0));
  const showLabels = !!document.getElementById('strat-show-labels')?.checked;
  const labelStep = Math.max(1, Number(document.getElementById('strat-label-step')?.value||1));

  const sMA = sma(closes, shortLen);
  const lMA = sma(closes, longLen);
  const r = rsi(closes, rsiLen);
  const e = ema(closes, emaLen);

  // Signals: Buy when short crosses above long, RSI>50, price>EMA; Sell when short crosses below long or RSI<45 or price<EMA
  const buys = [];
  const sells = [];
  let position = null; // {entryIdx, entryPrice}
  let cooldown = 0;
  const trades = [];
  for(let i=1;i<candles.length;i++){
    if(cooldown>0){ cooldown -= 1; }
    const prevUp = sMA[i-1]!=null && lMA[i-1]!=null && sMA[i-1] > lMA[i-1];
    const nowUp = sMA[i]!=null && lMA[i]!=null && sMA[i] > lMA[i];
    const crossUp = sMA[i-1]!=null && lMA[i-1]!=null && sMA[i]!=null && lMA[i]!=null && !prevUp && nowUp;
    const crossDown = sMA[i-1]!=null && lMA[i-1]!=null && sMA[i]!=null && lMA[i]!=null && prevUp && !nowUp;
  const rsiOk = r[i]!=null && r[i] > rsiBuy;
  const rsiBad = r[i]!=null && r[i] < rsiSell;
    const price = closes[i];
    const trendUp = e[i]!=null && price > e[i];
    const trendDown = e[i]!=null && price < e[i];

    if(!position){
      if(cooldown===0 && crossUp && rsiOk && trendUp){
        position = { entryIdx: i, entryPrice: price };
        buys.push({ time: candles[i].time, position: candles[i].low || price, color: 'rgba(34,197,94,0.0)', shape: 'arrowUp', text: showLabels ? 'BUY' : '' });
      }
    } else {
      const heldBars = i - position.entryIdx;
      const canExit = (heldBars >= minHold) && (crossDown || rsiBad || trendDown);
      if(canExit){
        const entryAdj = position.entryPrice * (1 + slipPct);
        const exitAdj = price * (1 - slipPct);
        let pnl = (exitAdj - entryAdj) / entryAdj;
        if (feePct > 0){ pnl -= (feePct*2); }
        trades.push({ entryIdx: position.entryIdx, exitIdx: i, entry: position.entryPrice, exit: price, pnl });
        sells.push({ time: candles[i].time, position: candles[i].high || price, color: 'rgba(239,68,68,0.0)', shape: 'arrowDown', text: showLabels ? 'SELL' : '' });
        position = null;
        if(cooldownBars>0){ cooldown = cooldownBars; }
      }
    }
  }
  // Close any open trade at last bar
  if(position){
    const i = candles.length-1; const price = closes[i];
    const entryAdj = position.entryPrice * (1 + slipPct);
    const exitAdj = price * (1 - slipPct);
    let pnl = (exitAdj - entryAdj) / entryAdj;
    if (feePct > 0){ pnl -= (feePct*2); }
    trades.push({ entryIdx: position.entryIdx, exitIdx: i, entry: position.entryPrice, exit: price, pnl, openExit: true });
    sells.push({ time: candles[i].time, position: candles[i].close || price, color: 'rgba(239,68,68,0.0)', shape: 'arrowDown', text: 'EXIT' });
  }

  // Plot markers
  try{
    const markers = [];
    let bi = 0, si = 0;
    for(const b of buys){
      const lbl = (labelStep>1) ? ((bi++ % labelStep===0) ? 'Buy' : '') : 'Buy';
      markers.push({ time: b.time, position: 'belowBar', color: '#22c55e', shape: 'arrowUp', text: showLabels ? lbl : '' });
    }
    for(const s of sells){
      const lbl = (labelStep>1) ? ((si++ % labelStep===0) ? 'Sell' : '') : 'Sell';
      markers.push({ time: s.time, position: 'aboveBar', color: '#ef4444', shape: 'arrowDown', text: showLabels ? lbl : '' });
    }
    CHART_PRICE.setMarkers(markers);
  }catch{}

  // Metrics
  const pnlSum = trades.reduce((a,t)=> a + t.pnl, 0);
  const totalTrades = trades.length;
  const winRate = totalTrades ? (trades.filter(t=> t.pnl>0).length/totalTrades) : 0;
  const avgPnL = totalTrades ? pnlSum/totalTrades : 0;
  const totalReturn = trades.reduce((acc,t)=> acc * (1 + t.pnl), 1.0) - 1.0;
  const grossProfit = trades.filter(t=> t.pnl>0).reduce((a,t)=> a + t.pnl, 0);
  const grossLoss = trades.filter(t=> t.pnl<0).reduce((a,t)=> a + Math.abs(t.pnl), 0);
  const profitFactor = grossLoss>0 ? (grossProfit/grossLoss) : (grossProfit>0 ? Infinity : 0);

  // Equity curve and CAGR estimate (naive)
  let eq = 1.0; let peak = 1.0; let maxDD = 0.0; const pts = [];
  for(const t of trades){ eq *= (1 + t.pnl); peak = Math.max(peak, eq); maxDD = Math.max(maxDD, (peak - eq)/peak); pts.push(eq); }
  const years = Math.max(1/12, (candles.length/252));
  const cagr = Math.pow(eq, 1/years) - 1;

  const summary = `Trades ${totalTrades} • Win ${(winRate*100).toFixed(1)}% • AvgPnL ${(avgPnL*100).toFixed(2)}% • Total ${(totalReturn*100).toFixed(2)}% • PF ${Number.isFinite(profitFactor)? profitFactor.toFixed(2): '∞'} • CAGR ${(isFinite(cagr)? (cagr*100).toFixed(2):'—')}% • MaxDD ${(maxDD*100).toFixed(1)}%`;
  const sEl = document.getElementById('strat-summary'); if(sEl){ sEl.textContent = summary; }

  const out = document.getElementById('strat-out');
  if(out){
    const sym = (window.CHART_SYMBOL||'').toUpperCase();
    const rows = trades.map((t,idx)=>`<tr><td>${idx+1}</td><td>${candles[t.entryIdx].time}</td><td>${candles[t.exitIdx].time}</td><td>${t.entry.toFixed(2)}</td><td>${t.exit.toFixed(2)}</td><td>${(t.pnl*100).toFixed(2)}%</td><td>${sym}</td></tr>`).join('');
    out.innerHTML = rows ? `<table class="table"><thead><tr><th>#</th><th>Entry</th><th>Exit</th><th>EntryPx</th><th>ExitPx</th><th>PnL</th><th>Ticker</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="meta">No trades generated.</div>';
  }

  // Equity curve rendering
  try{
    const eqEl = document.getElementById('equity-canvas');
    if(eqEl && window.LightweightCharts){
      // Initialize or reuse equity chart for the current symbol; clear when symbol changes
      if(!window.EQ_SYMBOL) { try{ window.EQ_SYMBOL = window.CHART_SYMBOL || ''; }catch{} }
      if(!window.EQ_OBJ || (window.CHART_SYMBOL && window.EQ_SYMBOL !== window.CHART_SYMBOL)){
        eqEl.innerHTML = '';
        window.EQ_OBJ = LightweightCharts.createChart(eqEl, { layout:{background:{color:'#101722'}, textColor:'#C3D1E0'}, width: eqEl.clientWidth, height: 220 });
        window.EQ_SERIES = [];
        window.EQ_RUNS = [];
        window.EQ_SYMBOL = window.CHART_SYMBOL || '';
        window.addEventListener('resize', ()=>{ try{ window.EQ_OBJ.applyOptions({ width: eqEl.clientWidth }); }catch{} });
      }
      // Build cumulative equity curve for this run
      const eqData = trades.map((t)=> ({ time: candles[t.exitIdx].time, value: (1 + t.pnl) }));
      let acc = 1.0; const cum = eqData.map(p=> { acc *= p.value; return { time: p.time, value: acc }; });
      const series = window.EQ_OBJ.addLineSeries({ color:'#94a3b8', lineWidth:1.5 });
      series.setData(cum);
      if(!window.EQ_SERIES) window.EQ_SERIES = [];
      if(!window.EQ_RUNS) window.EQ_RUNS = [];
      window.EQ_SERIES.push(series);
      const perf = cum.length ? cum[cum.length-1].value : 1.0;
      window.EQ_RUNS.push({ perf });
      // Highlight best performer in green
      let bestIdx = -1, bestPerf = -Infinity;
      for(let i=0;i<window.EQ_RUNS.length;i++){
        const p = window.EQ_RUNS[i].perf;
        if(p>bestPerf){ bestPerf = p; bestIdx = i; }
      }
      for(let i=0;i<window.EQ_SERIES.length;i++){
        const isBest = (i===bestIdx);
        try{ window.EQ_SERIES[i].applyOptions({ color: isBest ? '#22c55e' : '#94a3b8', lineWidth: isBest ? 2.5 : 1.5 }); }catch{}
      }
    }
  }catch{}
}

function initChartTab(){
  const params = new URLSearchParams(location.search);
  const sym = (params.get('symbol') || localStorage.getItem('chart_symbol') || 'AAPL').toUpperCase();
  const inp = document.getElementById('chart-symbol');
  inp.value = sym;
  localStorage.setItem('chart_symbol', sym);
  const refresh = async ()=>{
    const s = inp.value.trim().toUpperCase();
    if(!s) return;
    localStorage.setItem('chart_symbol', s);
    ensureLwCharts(async ()=>{
      const data = await loadChartData(s);
      drawChart(data);
      try{ window.CHART_SYMBOL = s; }catch{}
      // Clear equity runs when symbol changes
      try{
        const eqEl = document.getElementById('equity-canvas');
        if(eqEl){ eqEl.innerHTML=''; }
        window.EQ_OBJ = null; window.EQ_SERIES = []; window.EQ_RUNS = []; window.EQ_SYMBOL = s;
        // Also ensure no stale overlays/markers carry over
        try{ if(window.CHART_PRICE && typeof window.CHART_PRICE.setMarkers === 'function'){ window.CHART_PRICE.setMarkers([]); } }catch{}
        CHART_OVL = [];
      }catch{}
    });
  };
  const testStrategyClick = async ()=>{
    const s = inp.value.trim().toUpperCase();
    if(!s) return;
    const needReload = (!window.CHART_SYMBOL) || (String(window.CHART_SYMBOL).toUpperCase() !== s) || (!window.CHART_DATA || !Array.isArray(window.CHART_DATA.candles));
    if(needReload){
      ensureLwCharts(async ()=>{
        const data = await loadChartData(s);
        drawChart(data);
        try{ window.CHART_SYMBOL = s; }catch{}
        // Clear equity runs when symbol changes
        try{
          const eqEl = document.getElementById('equity-canvas');
          if(eqEl){ eqEl.innerHTML=''; }
          window.EQ_OBJ = null; window.EQ_SERIES = []; window.EQ_RUNS = []; window.EQ_SYMBOL = s;
          try{ if(window.CHART_PRICE && typeof window.CHART_PRICE.setMarkers === 'function'){ window.CHART_PRICE.setMarkers([]); } }catch{}
          CHART_OVL = [];
        }catch{}
        // Apply current indicator selection for this ticker, then run strategy
        try{ applyIndicator(); }catch{}
        runStrategy();
      });
    } else {
      // Re-apply overlays for current ticker and run
      try{ applyIndicator(); }catch{}
      runStrategy();
    }
  };
  document.getElementById('chart-load-btn').addEventListener('click', refresh);
  document.getElementById('ind-apply-btn').addEventListener('click', applyIndicator);
  document.getElementById('pine-gen-btn').addEventListener('click', genPine);
  const pineStratBtn = document.getElementById('pine-gen-strat-btn');
  if(pineStratBtn){ pineStratBtn.addEventListener('click', ()=>{
    const code = genStrategyPine();
    const t = document.getElementById('pine-code'); if(t) t.value = code;
  }); }
  document.getElementById('pine-copy-btn').addEventListener('click', ()=>{
    const t = document.getElementById('pine-code');
    t.select(); document.execCommand('copy');
  });
  const stratBtn = document.getElementById('strat-test-btn');
  if(stratBtn){ stratBtn.addEventListener('click', testStrategyClick); }
  const clearRunsBtn = document.getElementById('strat-clear-runs-btn');
  if(clearRunsBtn){ clearRunsBtn.addEventListener('click', ()=>{
    try{
      const eqEl = document.getElementById('equity-canvas');
      if(eqEl){ eqEl.innerHTML = ''; }
      window.EQ_OBJ = null; window.EQ_SERIES = []; window.EQ_RUNS = [];
      // Keep EQ_SYMBOL same as current so subsequent runs reuse;
      if(window.CHART_SYMBOL){ window.EQ_SYMBOL = window.CHART_SYMBOL; }
    }catch{}
  }); }
  document.getElementById('ind-select').addEventListener('change', setIndControls);
  setIndControls();
  // Enter on symbol triggers Load + Test Strategy
  const symbolEl = document.getElementById('chart-symbol');
  if(symbolEl){
    symbolEl.addEventListener('keydown', (ev)=>{
      if(ev.key === 'Enter'){
        ev.preventDefault();
        (async ()=>{ await refresh(); await new Promise(r=> setTimeout(r, 50)); await testStrategyClick(); })();
      }
    });
  }
  // Restore strategy parameter settings
  try{
    ['strat-rsi-buy','strat-rsi-sell','strat-ema-len','strat-fee-pct','strat-slip-pct','strat-min-hold','strat-cooldown','strat-label-step','ind-short','ind-long','ind-len']
      .forEach(id=>{ const v = localStorage.getItem(id); if(v!=null){ const el = document.getElementById(id); if(el) el.value = v; } });
    const show = localStorage.getItem('strat-show-labels'); if(show!=null){ const cb = document.getElementById('strat-show-labels'); if(cb) cb.checked = show==='1'; }
  }catch{}
  // Persist on change
  ;['strat-rsi-buy','strat-rsi-sell','strat-ema-len','strat-fee-pct','strat-slip-pct','strat-min-hold','strat-cooldown','strat-label-step','ind-short','ind-long','ind-len']
    .forEach(id=>{ const el = document.getElementById(id); if(el){ el.addEventListener('change', ()=>{ try{ localStorage.setItem(id, el.value); }catch{} }); }});
  const cbLab = document.getElementById('strat-show-labels'); if(cbLab){ cbLab.addEventListener('change', ()=>{ try{ localStorage.setItem('strat-show-labels', cbLab.checked?'1':'0'); }catch{} }); }
  refresh();
}

function genStrategyPine(){
  const shortLen = Number(document.getElementById('ind-short')?.value||9);
  const longLen = Number(document.getElementById('ind-long')?.value||21);
  const rsiLen = Number(document.getElementById('ind-len')?.value||14);
  const emaLen = Number(document.getElementById('strat-ema-len')?.value||15);
  const rsiBuy = Number(document.getElementById('strat-rsi-buy')?.value||50);
  const rsiSell = Number(document.getElementById('strat-rsi-sell')?.value||45);
  const feePct = Number(document.getElementById('strat-fee-pct')?.value||0);
  return `//@version=5
strategy("YGH MAxRSI-EMA", overlay=true, initial_capital=10000, commission_type=strategy.commission.percent, commission_value=${feePct})
shortLen = input.int(${shortLen}, "SMA Short", minval=2)
longLen = input.int(${longLen}, "SMA Long", minval=2)
rsiLen = input.int(${rsiLen}, "RSI Len", minval=2)
emaLen = input.int(${emaLen}, "EMA Trend Len", minval=2)
rsiBuy = input.int(${rsiBuy}, "RSI Buy>", minval=1, maxval=99)
rsiSell = input.int(${rsiSell}, "RSI Sell<", minval=1, maxval=99)
smaS = ta.sma(close, shortLen)
smaL = ta.sma(close, longLen)
crossUp = ta.crossover(smaS, smaL)
crossDn = ta.crossunder(smaS, smaL)
r = ta.rsi(close, rsiLen)
e = ta.ema(close, emaLen)
buyCond = crossUp and (r > rsiBuy) and (close > e)
sellCond = crossDn or (r < rsiSell) or (close < e)
strategy.entry("Long", strategy.long, when=buyCond)
strategy.close("Long", when=sellCond)
plot(smaS, color=color.green, title="SMA Short")
plot(smaL, color=color.red, title="SMA Long")
plot(r, color=color.blue, title="RSI")
plot(e, color=color.orange, title="EMA")
`;
}

function bootApp(){
  try{ init(); }
  catch(err){
    console.error('UI init failed', err);
    try{
      const banner = document.createElement('div');
      banner.className = 'notice-banner';
      banner.style.marginTop = '16px';
      banner.textContent = `UI init failed: ${err && err.message ? err.message : err}`;
      document.body.prepend(banner);
    }catch{}
  }
}

if(document.readyState === 'loading'){
  document.addEventListener('DOMContentLoaded', bootApp);
} else {
  bootApp();
}
  // Restore last question when DOM ready (simple fallback if init runs first it will still set value)
  const restore = ()=>{
    // Restore agent question
    const q = localStorage.getItem('last_agent_question');
    if(q && $('#agent-question')) $('#agent-question').value = q;
    // Restore last search query
    try{
      const sq = localStorage.getItem('last_search_query');
      if(sq && $('#search-query')) $('#search-query').value = sq;
      const sv = localStorage.getItem('search_summarize');
      if(sv!=null && $('#search-summarize')) $('#search-summarize').checked = (sv === '1');
      // Show repeat button if we have a previous query
      const rep = $('#search-repeat');
      if(rep){ rep.style.display = sq ? 'inline-block' : 'none'; rep.addEventListener('click', ()=>{ if($('#search-form')) $('#search-form').dispatchEvent(new Event('submit', { cancelable:true })); }); }
      // Restore FIN-C Quick Scan
      const fsq = localStorage.getItem('fin_scan_tickers');
      if(fsq && $('#fin-scan-tickers')) $('#fin-scan-tickers').value = fsq;
      const fsi = localStorage.getItem('fin_scan_intraday');
      if(fsi!=null && $('#fin-scan-intraday')) $('#fin-scan-intraday').checked = (fsi === '1');
      // Restore FIN-C Setups
      const fst = localStorage.getItem('fin_setups_tickers');
      if(fst && $('#fin-tickers')) $('#fin-tickers').value = fst;
      const fsi2 = localStorage.getItem('fin_setups_intraday');
      if(fsi2!=null && $('#fin-intraday')) $('#fin-intraday').checked = (fsi2 === '1');
      const fsp = localStorage.getItem('fin_setups_plan');
      if(fsp && $('#fin-plan')) $('#fin-plan').value = fsp;
      const fsr = localStorage.getItem('fin_setups_risk');
      if(fsr && $('#fin-risk-atr')) $('#fin-risk-atr').value = fsr;
      const fsrr1 = localStorage.getItem('fin_setups_rr1');
      if(fsrr1 && $('#fin-rr1')) $('#fin-rr1').value = fsrr1;
  const fsrr2 = localStorage.getItem('fin_setups_rr2');
  if(fsrr2 && $('#fin-rr2')) $('#fin-rr2').value = fsrr2;
  // Restore News inputs
  const nq = localStorage.getItem('news_query'); if(nq && $('#news-query')) $('#news-query').value = nq;
  const nt = localStorage.getItem('news_topn'); if(nt && $('#news-topn')) $('#news-topn').value = nt;
  const ni = localStorage.getItem('news_intraday'); if(ni!=null && $('#news-intraday')) $('#news-intraday').checked = (ni === '1');
    }catch{}
  };
  restore();
  // Search: keyboard shortcut and clear button
  (function(){
    const form = document.getElementById('search-form');
    if(!form) return;
    const input = document.getElementById('search-query');
    const clearBtn = document.getElementById('search-clear');
    // Ctrl/Cmd+Enter submits
    input?.addEventListener('keydown', (e)=>{
      if((e.ctrlKey || e.metaKey) && e.key === 'Enter'){
        e.preventDefault();
        form.dispatchEvent(new Event('submit', { cancelable:true }));
      }
    });
    // Clear results button
    clearBtn?.addEventListener('click', ()=>{
      try{ localStorage.removeItem('last_search_query'); }catch{}
      document.getElementById('search-answer')?.replaceChildren();
      document.getElementById('search-sources')?.replaceChildren();
      document.getElementById('search-followups')?.replaceChildren();
      const meta = document.getElementById('search-meta'); if(meta) meta.textContent='';
    });
  })();

  // Lightweight toast helper (used for generic errors)
  window.__toast = function(msg){
    try{
      let host = document.getElementById('toast-host');
      if(!host){ host = document.createElement('div'); host.id='toast-host'; host.style.position='fixed'; host.style.bottom='16px'; host.style.right='16px'; host.style.zIndex='2000'; document.body.appendChild(host); }
      const t = document.createElement('div');
      t.textContent = msg;
      t.style.background = 'var(--card)'; t.style.border = '1px solid var(--border)'; t.style.color = 'var(--fg)'; t.style.padding = '8px 10px'; t.style.marginTop='8px'; t.style.borderRadius='6px'; t.style.boxShadow='0 4px 8px rgba(0,0,0,0.2)';
      host.appendChild(t);
      setTimeout(()=>{ try{ t.remove(); }catch{} }, 2400);
    }catch{}
  };
  // Inject theme styles & toggle (runs once after DOM ready registration)
  (function(){
    if(document.getElementById('theme-style')) return;
    const styleEl = document.createElement('style');
    styleEl.id='theme-style';
    styleEl.textContent = `:root{--bg:#ffffff;--fg:#1f2937;--card:#f8fafc;--accent:#2563eb;--border:#dbe1e8;--danger:#dc2626;}
    :root[data-theme=dark]{--bg:#0f172a;--fg:#e2e8f0;--card:#1e293b;--accent:#3b82f6;--border:#334155;--danger:#f87171;}
    body{background:var(--bg);color:var(--fg);}
    .card{background:var(--card);border:1px solid var(--border);border-radius:8px;}
    .table th,.table td{border-color:var(--border);} 
    .menu-item.active{background:var(--accent);color:#fff;}
    button.danger{background:var(--danger);color:#fff;border:none;padding:4px 8px;border-radius:4px;}
    button.danger:hover{filter:brightness(0.9);} 
    table.table tbody tr:nth-child(odd){background:color-mix(in srgb,var(--card),transparent 35%);} 
    `;
    document.head.appendChild(styleEl);
    const tbtn = document.getElementById('theme-toggle');
    if(tbtn){
      tbtn.addEventListener('click', ()=>{
        const cur = document.documentElement.dataset.theme==='dark'?'light':'dark';
        document.documentElement.dataset.theme = cur;
        document.body.className = cur;
        localStorage.setItem('theme_mode', cur);
      });
    }
  })();
