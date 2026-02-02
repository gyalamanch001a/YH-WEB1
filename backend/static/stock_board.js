
(function(){
const $=s=>document.querySelector(s);
const tickersEl = $('#tickers');
const watchlistEl = $('#watchlist');
const addSymbolInput = $('#addSymbol');
const addSymbolBtn = $('#addSymbolBtn');
const delSymbolBtn = $('#delSymbolBtn');
const searchEl = $('#search');
const intervalSel = $('#intervalSel');
const timeframeSel = $('#timeframeSel');
const refreshBtn = $('#refreshBtn');
const ohlcEl = $('#ohlc');
let chart, macdChart, candleSeries, currentSymbol=null, activeIndicators=new Set();
let watchlist = [];
let watchlistFiltered = null; // null = no filter
let watchlistFilterValue = '';
let _wlFlushTimer = null, _wlDirty=false;
let _wlPlaceholder = null; // placeholder div for drag position
let sma20Series=null, ema20Series=null; // overlay line series
let macdSeries=null, macdSignalSeries=null, macdHistSeries=null, bbUpperSeries=null, bbLowerSeries=null;
let ws=null;
let allowSyntheticFallback = true;
const stockModeBanner = document.getElementById('stock-mode-banner-board');
// Virtual scrolling state for tickers
let _allTickers=[], _pageSize=120, _page=0, _virtMode=true, _observer=null, _loadedCount=0;

async function fetchJSON(url, opts){
  const r = await fetch(url, opts||{});
  if(!r.ok) throw new Error(await r.text());
  return r.json();
}

function debounce(fn, ms){
  let t; return (...args)=>{ clearTimeout(t); t=setTimeout(()=>fn(...args), ms); };
}

function restoreIndicators(){
  try{
    const raw=localStorage.getItem('activeIndicators');
    if(raw){
      JSON.parse(raw).forEach(k=>activeIndicators.add(k));
    }
  }catch{}
}
function persistIndicators(){
  try{ localStorage.setItem('activeIndicators', JSON.stringify([...activeIndicators])); }catch{}
}

function restoreFallbackPreference(){
  try{
    const raw = localStorage.getItem('allowSyntheticFallback');
    if(raw === null) allowSyntheticFallback = true;
    else allowSyntheticFallback = raw === 'true' || raw === true;
  }catch{
    allowSyntheticFallback = true;
  }
  const toggle = document.getElementById('allowFallbackToggle');
  if(toggle){ toggle.checked = allowSyntheticFallback; }
}

function persistFallbackPreference(){
  try{ localStorage.setItem('allowSyntheticFallback', allowSyntheticFallback ? 'true' : 'false'); }catch{}
}

async function updateStockModeBanner(){
  if(!stockModeBanner) return;
  try{
    const health = await fetchJSON('/api/health');
    const mode = (health.stock_mode || '').toLowerCase();
    let message = '';
    if(mode === 'synthetic'){
      const cooldown = health.stock_fail_cooldown_sec;
      message = `⚠️ Global stock mode is set to synthetic for development/testing${typeof cooldown === 'number' ? ` (fail cooldown ${cooldown}s)` : ''}. Remove STOCK_SYNTHETIC to restore live quotes.`;
    } else {
      const sourceMap = await fetchJSON('/api/stock/source_map');
      const syntheticSymbols = Object.entries(sourceMap||{}).filter(([,_v])=> _v && _v.synthetic);
      if(syntheticSymbols.length){
        const listPreview = syntheticSymbols.slice(0,6).map(([sym])=>sym).join(', ');
        const suffix = syntheticSymbols.length > 6 ? ', …' : '';
        message = `⚠️ Synthetic fallback active for ${syntheticSymbols.length} symbol${syntheticSymbols.length===1?'':'s'} (${listPreview}${suffix}).`;
      }
    }
    if(message){
      stockModeBanner.textContent = message;
      stockModeBanner.style.display = 'flex';
    } else {
      stockModeBanner.style.display = 'none';
      stockModeBanner.textContent = '';
    }
  }catch(err){
    console.warn('Stock mode banner update failed', err);
  }
}

async function loadTickers(){
  try{
    // Phase 1: if endpoint missing fallback static list
    let list=[];
    try{ list = (await fetchJSON('/api/stock/tickers')).tickers||[]; }
    catch{ list = ['AAPL','MSFT','NVDA','AMZN','TSLA','META']; }
  _allTickers=list.slice(); _page=0; _loadedCount=0;
  if(_virtMode){ renderTickerVirtualReset(); }
  else { renderTickerPage(); }
    const applyFilter=()=>{
      const q = searchEl.value.trim().toUpperCase();
      if(!q){ _allTickers=list.slice(); _page=0; if(_virtMode){ renderTickerVirtualReset(); } else { renderTickerPage(); } return; }
      _allTickers=list.filter(t=>t.includes(q)); _page=0; if(_virtMode){ renderTickerVirtualReset(); } else { renderTickerPage(); }
    };
    searchEl.oninput=debounce(applyFilter, 180);
    updateStockModeBanner();
  }catch(e){ console.warn('Ticker load failed', e); }
}

function saveWatchlist(){
  try{ localStorage.setItem('watchlistTickers', JSON.stringify(watchlist)); }catch{}
}
function inWatchlist(sym){ return watchlist.includes((sym||'').toUpperCase()); }
function loadWatchlist(){
  try{ const raw = localStorage.getItem('watchlistTickers'); if(raw){ watchlist = JSON.parse(raw).filter(s=>typeof s==='string'); } }catch{}
  renderWatchlist();
  refreshTickerStars();
}
async function syncServerWatchlist(){
  try{
    const r = await fetchJSON('/api/stock/watchlist');
    if(r && Array.isArray(r.watchlist)){
      // merge preserving local ordering preference: local first then any new server symbols appended
      const serverList = r.watchlist.map(s=>s.toUpperCase());
      const setLocal = new Set(watchlist);
      const merged = [...watchlist];
      serverList.forEach(s=>{ if(!setLocal.has(s)) merged.push(s); });
      watchlist = merged;
      saveWatchlist();
      renderWatchlist();
      refreshTickerStars();
      // If server missing some local symbols, push full merged order back (idempotent)
      if(serverList.length !== merged.length || serverList.some((s,i)=>s!==merged[i])){
        try{ await fetchJSON('/api/stock/watchlist/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbols:watchlist})}); }catch{}
      }
    }
  }catch(e){ /* silent */ }
}

function wireBulkImport(){
  const btn = document.getElementById('bulkImportBtn');
  const ta = document.getElementById('bulkSymbols');
  if(!btn || !ta) return;
  btn.onclick=async()=>{
    const text = ta.value.trim();
    if(!text) return;
    let parts = text.split(/[\s,;]+/).map(s=>s.toUpperCase().trim()).filter(Boolean);
    // Deduplicate preserving first occurrence
    const seen=new Set(); parts = parts.filter(p=>{ if(seen.has(p)) return false; seen.add(p); return true; });
    if(!parts.length) return;
    // Use import endpoint (merge) for efficiency
    try{
      const res = await fetchJSON('/api/stock/watchlist/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbols:parts, mode:'merge'})});
      if(res && Array.isArray(res.watchlist)){
        watchlist = res.watchlist.slice();
        saveWatchlist();
        renderWatchlist();
        refreshTickerStars();
      } else {
        // fallback: add individually
        for(const sym of parts){ addToWatchlist(sym); }
      }
    }catch(e){
      console.warn('Bulk import via /import failed, fallback each add', e);
      for(const sym of parts){ addToWatchlist(sym); }
    }
    ta.value='';
    loadTickers();
  };
}
function renderWatchlist(){
  if(!watchlistEl) return;
  watchlistEl.innerHTML='';
  const arr = watchlistFiltered!==null ? watchlistFiltered : watchlist;
  arr.forEach((sym, vidx)=>{
    const realIndex = watchlist.indexOf(sym);
    const d=document.createElement('div');
    d.textContent=sym;
    d.draggable = (watchlistFiltered===null); // disable drag if filtering
    d.dataset.index=realIndex;
    d.style.padding='6px 10px'; d.style.borderBottom='1px solid #1b2834'; d.style.cursor='pointer';
    if(sym===currentSymbol) d.classList.add('active');
    d.onclick=()=>{ currentSymbol=sym; [...tickersEl.children].forEach(c=>c.classList.remove('active')); [...watchlistEl.children].forEach(c=>c.classList.remove('active')); d.classList.add('active'); loadHistory(); };
    if(d.draggable){
      d.addEventListener('dragstart', ev=>{
        ev.dataTransfer.setData('text/plain', realIndex.toString());
        d.style.opacity='0.4';
        if(!_wlPlaceholder){
          _wlPlaceholder=document.createElement('div');
          _wlPlaceholder.style.height='4px';
          _wlPlaceholder.style.background='#4b85b5';
          _wlPlaceholder.style.margin='0 4px';
          _wlPlaceholder.style.borderRadius='2px';
        }
      });
      d.addEventListener('dragend', ()=>{ d.style.opacity=''; if(_wlPlaceholder?.parentNode){ _wlPlaceholder.parentNode.removeChild(_wlPlaceholder); } });
      d.addEventListener('dragover', ev=>{
        ev.preventDefault();
        const bounds=d.getBoundingClientRect();
        const mid = bounds.top + bounds.height/2;
        const parent = d.parentNode;
        if(!_wlPlaceholder) return;
        if(ev.clientY < mid){
          if(d.previousSibling !== _wlPlaceholder){ parent.insertBefore(_wlPlaceholder,d); }
        }else{
          if(d.nextSibling !== _wlPlaceholder){ parent.insertBefore(_wlPlaceholder, d.nextSibling); }
        }
      });
      d.addEventListener('drop', ev=>{
        ev.preventDefault();
        const from = parseInt(ev.dataTransfer.getData('text/plain'),10);
        if(isNaN(from)) return;
        let toIndex = Array.from(watchlistEl.children).indexOf(d);
        // adjust for placeholder position
        if(_wlPlaceholder && _wlPlaceholder.parentNode){
          const phIndex = Array.from(watchlistEl.children).indexOf(_wlPlaceholder);
          if(phIndex >=0) toIndex = phIndex;
        }
        if(from===toIndex) return;
        const item = watchlist.splice(from,1)[0];
        watchlist.splice(toIndex,0,item);
        saveWatchlist();
        _wlDirty=true; scheduleWatchlistFlush();
        renderWatchlist();
      });
    }
    watchlistEl.appendChild(d);
  });
}
function addToWatchlist(sym){
  sym=(sym||'').toUpperCase().trim(); if(!sym) return; if(!watchlist.includes(sym)){ watchlist.push(sym); saveWatchlist(); renderWatchlist(); }
}
function removeFromWatchlist(sym){
  sym=(sym||'').toUpperCase().trim(); const i=watchlist.indexOf(sym); if(i>=0){ watchlist.splice(i,1); saveWatchlist(); renderWatchlist(); }
}
function wireAddDelete(){
  if(addSymbolBtn){
    addSymbolBtn.onclick=async()=>{
      const raw = addSymbolInput.value.trim().toUpperCase();
      if(!raw) return;
      let addedResp=null;
      try{ addedResp = await fetchJSON('/api/stock/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:raw})}); }
      catch(e){ console.warn('Add failed', e); }
      addToWatchlist(raw);
      // If no current symbol or user explicitly added one, switch focus and fetch its history
      currentSymbol = raw;
      addSymbolInput.value='';
      loadTickers();
      // Attempt immediate history load so chart reflects newly added data (backend now fetches on add)
      try{ await loadHistory(); }catch(_e){ /* ignore */ }
    };
  }
  if(delSymbolBtn){
    delSymbolBtn.onclick=async()=>{
      const raw = (addSymbolInput.value.trim() || currentSymbol || '').toUpperCase();
      if(!raw) return;
      try{ await fetchJSON('/api/stock/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:raw})}); }catch(e){ console.warn('Remove failed', e); }
      removeFromWatchlist(raw); if(currentSymbol===raw) currentSymbol=null; loadTickers();
    };
  }
}
function renderTickerVirtualReset(){
  tickersEl.innerHTML='';
  _loadedCount=0;
  loadNextTickerChunk();
  ensureObserver();
}
function loadNextTickerChunk(){
  if(_loadedCount >= _allTickers.length) return;
  const slice=_allTickers.slice(_loadedCount, _loadedCount+_pageSize);
  slice.forEach(sym=>{
    const d=document.createElement('div');
    if(sym===currentSymbol) d.classList.add('active');
    // Star element for watchlist toggle
    const star=document.createElement('span');
    star.textContent = inWatchlist(sym)?'★':'☆';
    star.style.marginRight='6px';
    star.style.cursor='pointer';
    star.style.color = inWatchlist(sym)?'#d4a72c':'#58666f';
    star.onclick=async(ev)=>{
      ev.stopPropagation();
      try{
        if(inWatchlist(sym)){
          removeFromWatchlist(sym);
          try{ await fetchJSON('/api/stock/watchlist/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:sym})}); }catch(e){ /* non-fatal */ }
        } else {
          addToWatchlist(sym);
          try{ await fetchJSON('/api/stock/watchlist/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:sym})}); }catch(e){ /* non-fatal */ }
        }
      }finally{
        star.textContent = inWatchlist(sym)?'★':'☆';
        star.style.color = inWatchlist(sym)?'#d4a72c':'#58666f';
      }
    };
    const label=document.createElement('span');
    label.textContent=sym;
    d.appendChild(star);
    d.appendChild(label);
    d.onclick=()=>{ currentSymbol=sym; [...tickersEl.children].forEach(c=>c.classList.remove('active')); d.classList.add('active'); loadHistory(); };
    tickersEl.appendChild(d);
  });
  if(!_allTickers.includes(currentSymbol) && slice.length && _loadedCount===0){ currentSymbol=slice[0]; tickersEl.firstChild.classList.add('active'); loadHistory(); }
  _loadedCount += slice.length;
}
function ensureObserver(){
  if(_observer) return;
  const sentinel=document.getElementById('tickerSentinel');
  if(!sentinel) return;
  _observer = new IntersectionObserver(entries=>{
    entries.forEach(e=>{
      if(e.isIntersecting){
        loadNextTickerChunk();
      }
    });
  }, {root: tickersEl, threshold: 0});
  _observer.observe(sentinel);
}

function refreshTickerStars(){
  if(!tickersEl) return;
  tickersEl.querySelectorAll('div').forEach(div=>{
    const sym = (div.textContent||'').trim().split(/\s+/)[0];
    const star = div.querySelector('span.wl-star') || div.firstChild; // first child is star
    if(star && star.nodeType===1){
      const s = sym.replace(/[^A-Z0-9.]/g,'');
      if(inWatchlist(s)){
        star.textContent='★'; star.style.color='#d4a72c';
      } else {
        star.textContent='☆'; star.style.color='#58666f';
      }
    }
  });
}

function scheduleWatchlistFlush(){
  clearTimeout(_wlFlushTimer);
  _wlFlushTimer = setTimeout(async()=>{
    if(!_wlDirty) return;
    _wlDirty=false;
    try{ await fetchJSON('/api/stock/watchlist/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbols:watchlist})}); }catch{}
  }, 500);
}

function wireWatchlistFilter(){
  const f=document.getElementById('watchlistFilter');
  if(!f) return;
  f.addEventListener('input', ()=>{
    watchlistFilterValue = f.value.trim().toUpperCase();
    if(!watchlistFilterValue){ watchlistFiltered=null; }
    else { watchlistFiltered = watchlist.filter(s=>s.includes(watchlistFilterValue)); }
    renderWatchlist();
  });
}

function wireWatchlistExtraButtons(){
  const exp=document.getElementById('wlExportBtn');
  const merge=document.getElementById('wlLegacyMergeBtn');
  if(exp){
    exp.onclick=async()=>{
      try{
        const r = await fetch('/api/stock/watchlist/export');
        if(!r.ok) throw new Error('export failed');
        const blob = await r.blob();
        const url = URL.createObjectURL(blob);
        const a=document.createElement('a');
        a.href=url; a.download='watchlist.json'; document.body.appendChild(a); a.click(); a.remove();
        setTimeout(()=>URL.revokeObjectURL(url),2000);
      }catch(e){ console.warn('Export failed', e); }
    };
  }
  if(merge){
    merge.onclick=async()=>{
      merge.disabled=true; merge.textContent='…';
      try{
        const r=await fetch('/api/stock/watchlist/legacy_merge',{method:'POST'});
        if(r.ok){ const j=await r.json(); if(j.watchlist){ watchlist=j.watchlist; saveWatchlist(); renderWatchlist(); refreshTickerStars(); } }
      }catch(e){ console.warn('Legacy merge failed', e); }
      finally{ merge.disabled=false; merge.textContent='⇄'; }
    };
  }
}

function ensureChart(){
  if(chart) return;
  chart = LightweightCharts.createChart(document.getElementById('chartWrap'),{
    layout:{background:{color:'#0f141b'},textColor:'#cbd2d8'},
    grid:{vertLines:{color:'#1d2832'},horzLines:{color:'#1d2832'}},
    rightPriceScale:{borderVisible:false},
    timeScale:{borderVisible:false}
  });
  candleSeries = chart.addCandlestickSeries();
  chart.subscribeCrosshairMove(param=>{
    if(!param?.time) return;
    const d = param.seriesData.get(candleSeries);
    if(!d) return;
    ohlcEl.innerHTML=`<b>${currentSymbol}</b> O:${fmt(d.open)} H:${fmt(d.high)} L:${fmt(d.low)} C:<b>${fmt(d.close)}`;
  });
  // MACD chart
  macdChart = LightweightCharts.createChart(document.getElementById('macdWrap'),{
    layout:{background:{color:'#0f141b'},textColor:'#b8c2c9'},
    grid:{vertLines:{color:'#1d2832'},horzLines:{color:'#1d2832'}},
    rightPriceScale:{borderVisible:false},
    timeScale:{borderVisible:false},
    height:130
  });
}

function fmt(v){ return (v==null||isNaN(v))?'-':Number(v).toFixed(2); }

async function loadHistory(){
  if(!currentSymbol) return;
  ensureChart();
  const tfMap={day:'5d',week:'1mo',month:'3mo',year:'1y',all:'max'};
  const rawTf=timeframeSel.value;
  const mappedTf=tfMap[rawTf]||rawTf;
  const intervalValue = intervalSel.value;
  let url=`/api/stock/history?symbol=${encodeURIComponent(currentSymbol)}&interval=${intervalValue}&timeframe=${mappedTf}`;
  // Always request rsi14 & atr14 for mini metrics even if user hasn't toggled badges
  const reqInd = new Set(activeIndicators);
  reqInd.add('rsi14');
  reqInd.add('atr14');
  // If macd requested ensure macdsignal & macdhist also fetched
  if(reqInd.has('macd')){ reqInd.add('macdsignal'); reqInd.add('macdhist'); }
  // If any bollinger element requested fetch all 3
  if(reqInd.has('bbupper')||reqInd.has('bblower')||reqInd.has('bbmid')){
    reqInd.add('bbupper'); reqInd.add('bblower'); reqInd.add('bbmid');
  }
  url += `&fallback=${allowSyntheticFallback ? 'true' : 'false'}`;
  url += `&indicators=${encodeURIComponent([...reqInd].join(','))}`;
  try{
    const data = await fetchJSON(url);
    const reason = data.fallback_reason || data.fallback;
    const fallbackRequested = data.fallback_requested ?? allowSyntheticFallback;
    const fallbackUsed = data.fallback_used ?? Boolean(reason);
    // Fallback badge handling
    let fbEl = document.getElementById('fallbackBadge');
    if(!fbEl){
      fbEl = document.createElement('div');
      fbEl.id='fallbackBadge';
      fbEl.style.position='absolute';
      fbEl.style.top='8px';
      fbEl.style.right='12px';
      fbEl.style.padding='4px 10px';
      fbEl.style.fontSize='11px';
      fbEl.style.borderRadius='999px';
      fbEl.style.fontWeight='600';
      fbEl.style.background='linear-gradient(135deg,#f7b267,#f57c00)';
      fbEl.style.color='#1c1309';
      fbEl.style.boxShadow='0 6px 16px rgba(245,124,0,0.35)';
      fbEl.style.letterSpacing='0.04em';
      fbEl.style.textTransform='uppercase';
      fbEl.style.display='none';
      fbEl.style.pointerEvents='none';
      const wrap = document.getElementById('chartWrap') || document.body;
      if(getComputedStyle(wrap).position==='static'){ wrap.style.position='relative'; }
      wrap.appendChild(fbEl);
    }
    if(fallbackUsed || reason){
      const labelMap = {
        synthetic_intraday: 'Synthetic Intraday',
        empty_intraday: 'No Live Intraday',
        fallback_disabled: 'Fallback Off'
      };
      const titles = {
        synthetic_intraday: 'Generated from daily candles due to rate limits',
        empty_intraday: 'No live intraday data or cached fallback available',
        fallback_disabled: 'Synthetic fallback disabled for this request'
      };
      const key = reason || (fallbackRequested === false ? 'fallback_disabled' : 'fallback');
      fbEl.textContent = labelMap[key] || 'Fallback';
      fbEl.title = titles[key] || '';
      fbEl.style.display='inline-flex';
      fbEl.style.border='1px solid rgba(255,255,255,0.25)';
      fbEl.style.boxShadow='0 12px 24px rgba(245,124,0,0.45)';
      fbEl.animate([
        { transform:'translateY(0)', opacity:0.8 },
        { transform:'translateY(-2px)', opacity:1 }
      ],{ duration:320, easing:'ease-out', fill:'forwards' });
    }else if(fallbackRequested === false){
      fbEl.textContent='Fallback Off';
      fbEl.title='Synthetic fallback disabled';
      fbEl.style.display='inline-flex';
      fbEl.style.border='1px solid rgba(255,255,255,0.12)';
      fbEl.style.boxShadow='0 8px 18px rgba(120,144,156,0.25)';
    }else{
      fbEl.style.display='none';
    }
    // Backend already returns epoch seconds in c.time; no division needed. Accept either 't' or 'time'.
    const candles=(data.candles||data.data||[]).map(c=>({time: (c.t||c.time), open:c.o||c.open, high:c.h||c.high, low:c.l||c.low, close:c.c||c.close}));
    candleSeries.setData(candles);
    // Handle overlay indicators (simple moving averages)
    if(data.indicators){
      if('sma20' in data.indicators){
        if(!sma20Series) sma20Series = chart.addLineSeries({color:'#ffaa00', lineWidth:1});
        const arr = data.indicators.sma20;
        sma20Series.setData(candles.map((c,i)=>({time:c.time, value: arr && arr[i]!=null ? Number(arr[i]) : NaN})));    
      } else if(sma20Series){ sma20Series.setData([]); }
      if('ema20' in data.indicators){
        if(!ema20Series) ema20Series = chart.addLineSeries({color:'#4aa3ff', lineWidth:1});
        const arr = data.indicators.ema20;
        ema20Series.setData(candles.map((c,i)=>({time:c.time, value: arr && arr[i]!=null ? Number(arr[i]) : NaN})));
      } else if(ema20Series){ ema20Series.setData([]); }
      // MACD on separate pane
      if(activeIndicators.has('macd')){
        if(!macdSeries) macdSeries = macdChart.addLineSeries({color:'#9b59b6', lineWidth:1});
        if(!macdSignalSeries) macdSignalSeries = macdChart.addLineSeries({color:'#e67e22', lineWidth:1});
        if(!macdHistSeries) macdHistSeries = macdChart.addHistogramSeries({color:'#3d6fa5', priceFormat:{type:'price', precision:4, minMove:0.0001}, base:0});
        const macdArr = data.indicators.macd || [];
        const sigArr = data.indicators.macdsignal || [];
        const histArr = data.indicators.macdhist || [];
        macdSeries.setData(candles.map((c,i)=>({time:c.time, value: macdArr && macdArr[i]!=null ? Number(macdArr[i]) : NaN})));
        macdSignalSeries.setData(candles.map((c,i)=>({time:c.time, value: sigArr && sigArr[i]!=null ? Number(sigArr[i]) : NaN})));
        macdHistSeries.setData(candles.map((c,i)=>({time:c.time, value: histArr && histArr[i]!=null ? Number(histArr[i]) : 0})));    
      } else {
        if(macdSeries) macdSeries.setData([]);
        if(macdSignalSeries) macdSignalSeries.setData([]);
        if(macdHistSeries) macdHistSeries.setData([]);
      }
      // Bollinger Bands
      if('bbupper' in data.indicators && 'bblower' in data.indicators){
        if(!bbUpperSeries) bbUpperSeries = chart.addLineSeries({color:'#777', lineWidth:1});
        if(!bbLowerSeries) bbLowerSeries = chart.addLineSeries({color:'#777', lineWidth:1});
        const up = data.indicators.bbupper; const lo = data.indicators.bblower;
        bbUpperSeries.setData(candles.map((c,i)=>({time:c.time, value: up && up[i]!=null ? Number(up[i]) : NaN})));
        bbLowerSeries.setData(candles.map((c,i)=>({time:c.time, value: lo && lo[i]!=null ? Number(lo[i]) : NaN})));
      } else {
        if(bbUpperSeries) bbUpperSeries.setData([]);
        if(bbLowerSeries) bbLowerSeries.setData([]);
      }
    } else {
      if(sma20Series) sma20Series.setData([]);
      if(ema20Series) ema20Series.setData([]);
  if(macdSeries) macdSeries.setData([]);
  if(macdSignalSeries) macdSignalSeries.setData([]);
  if(macdHistSeries) macdHistSeries.setData([]);
      if(bbUpperSeries) bbUpperSeries.setData([]);
      if(bbLowerSeries) bbLowerSeries.setData([]);
    }
    if(data.ohlc){
      const o=data.ohlc;
      ohlcEl.innerHTML=`<b>${o.symbol}</b> Prev:${fmt(o.prev_close)} O:${fmt(o.open)} H:${fmt(o.high)} L:${fmt(o.low)} C:<b>${fmt(o.last_close)}</b> Int:${o.interval||intervalSel.value} TF:${o.timeframe||timeframeSel.value}`;
      // Mini metrics
      if(data.indicators){
        const idxLast = candles.length-1;
        const rsiArr = data.indicators.rsi14 || data.indicators.RSI14;
        const atrArr = data.indicators.atr14 || data.indicators.ATR14;
        if(rsiArr && rsiArr[idxLast]!=null) $('#miniRSI').textContent = fmt(rsiArr[idxLast]);
        if(atrArr && atrArr[idxLast]!=null){
          const val = Number(atrArr[idxLast]);
          $('#miniATR').textContent = fmt(val);
          if(o.last_close){
            const stop = Number(o.last_close) - 1.2 * val;
            $('#miniATRStop').textContent = fmt(stop);
          }
        }
      }
    }
    updateStockModeBanner();
  // RSI / ATR reserved for future panel (Phase 2)
  }catch(e){
    ohlcEl.textContent='Load failed: '+e.message;
  }
}

function wireIndicators(){
  document.querySelectorAll('#indList .badge').forEach(b=>{
    const name=b.dataset.ind.toLowerCase();
    if(activeIndicators.has(name)) b.classList.add('active');
    b.onclick=()=>{
      if(activeIndicators.has(name)){ activeIndicators.delete(name); b.classList.remove('active'); }
      else { activeIndicators.add(name); b.classList.add('active'); }
      persistIndicators();
      loadHistory();
    };
  });
}

async function loadPerf(){
  try{
    const r = await fetchJSON('/api/stock/perf');
    $('#perfTrain').textContent = r.training ? `${r.training.done}/${r.training.total}` : '-';
    $('#perfNarr').textContent = r.narr_cache ? `${r.narr_cache.entries}` : '-';
    $('#perfHits').textContent = r.narr_cache ? r.narr_cache.hits : '-';
    $('#perfMiss').textContent = r.narr_cache ? r.narr_cache.misses : '-';
  }catch(e){ /* silent */ }
}

// ---- Growth Panel ----
async function loadGrowth(){
  try{
    const g = await fetchJSON('/api/stock/growth?timeframe=3mo&limit=100');
    const bull = $('#bullishList'); const bear=$('#bearishList'); const top=$('#growthTop');
    bull.innerHTML=''; bear.innerHTML=''; top.innerHTML='';
    g.bullish.slice(0,25).forEach(sym=>{ const li=document.createElement('li'); li.textContent=sym; bull.appendChild(li); });
    g.bearish.slice(0,25).forEach(sym=>{ const li=document.createElement('li'); li.textContent=sym; bear.appendChild(li); });
    g.rows.slice(0,30).forEach(r=>{ const li=document.createElement('li'); li.textContent=`${r.ticker} ${fmt(r.growth)}%`; top.appendChild(li); });
  }catch(e){ console.warn('Growth load failed', e); }
}

// ---- Alerts Panel ----
async function loadAlerts(){
  try{
    const r = await fetchJSON('/api/stock/alerts');
    const wrap = $('#alertsList'); wrap.innerHTML='';
    r.alerts.forEach(a=>{
      const row=document.createElement('div');
      row.style.display='flex'; row.style.alignItems='center'; row.style.gap='6px';
      const txt=document.createElement('span');
      txt.textContent=`#${a.id||'?'} ${a.symbol} ${a.condition} ${a.value}${a.triggered_at?(' ✅'):''}`;
      const del=document.createElement('button');
      del.textContent='✕'; del.style.fontSize='10px'; del.style.padding='2px 4px'; del.title='Delete alert';
      del.onclick=async()=>{
        if(!a.id) return; 
        try{ await fetchJSON(`/api/stock/alerts/${a.id}`,{method:'DELETE'}); loadAlerts(); }catch(e){ console.warn('Delete failed', e); }
      };
      row.appendChild(txt); row.appendChild(del); wrap.appendChild(row);
    });
  }catch(e){ console.warn('Alerts load failed', e); }
}

async function addAlert(){
  const symbol=$('#alertSymbol').value.trim().toUpperCase() || currentSymbol;
  const condition=$('#alertCond').value;
  const value=parseFloat($('#alertValue').value);
  const note=$('#alertNote').value.trim()||null;
  if(!symbol || isNaN(value)) return;
  try{
    await fetchJSON('/api/stock/alerts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol,condition,value,note})});
    loadAlerts();
  }catch(e){ console.warn('Add alert failed', e); }
}

function startAlertsSocket(){
  try{
    ws = new WebSocket(((location.protocol==='https:')?'wss':'ws')+'://'+location.host+'/api/stock/alerts/ws');
    ws.onmessage=(ev)=>{
      try{
        const msg=JSON.parse(ev.data);
        if(msg.type==='alerts.triggered'){
          const log=$('#alertsLog');
          msg.alerts.forEach(a=>{
            const line=`Triggered ${a.symbol} ${a.condition} ${a.value}`;
            const div=document.createElement('div'); div.textContent=line; log.prepend(div);
          });
          loadAlerts();
        }
      }catch(_e){}
    };
    ws.onclose=()=>{ setTimeout(startAlertsSocket, 5000); };
  }catch(e){ console.warn('WS failed', e); }
}

// ---- Event Wiring for new panels ----
$('#addAlertBtn')?.addEventListener('click', addAlert);
$('#reloadAlertsBtn')?.addEventListener('click', loadAlerts);

// Startup secondary loads
loadGrowth();
loadAlerts();
startAlertsSocket();
setInterval(loadGrowth, 60_000);
setInterval(loadAlerts, 25_000);

refreshBtn.onclick=()=> loadHistory();
intervalSel.onchange=()=> loadHistory();
timeframeSel.onchange=()=> loadHistory();

restoreIndicators();
loadWatchlist();
syncServerWatchlist();
wireAddDelete();
wireWatchlistFilter();
wireWatchlistExtraButtons();
wireBulkImport();
loadTickers();
wireIndicators();
setInterval(loadPerf, 8000);
loadPerf();
// ---- Dropdown toggles for Indicators & Alerts (moved panels) ----
function setupDropdown(id, btnId){
  const dd = document.getElementById(id); const btn = document.getElementById(btnId);
  if(!dd || !btn) return;
  function hide(){ dd.style.display='none'; }
  function toggle(){ dd.style.display = (dd.style.display==='block') ? 'none':'block'; }
  btn.addEventListener('click', (e)=>{ e.stopPropagation(); toggle(); });
  dd.addEventListener('click', e=> e.stopPropagation());
  document.addEventListener('click', hide);
  dd.querySelectorAll('[data-close]')?.forEach(b=> b.addEventListener('click', hide));
}
setupDropdown('indicatorsDropdown','indicatorsMenuBtn');
setupDropdown('alertsDropdown','toolsMenuBtn');
// Re-wire indicators after moving them into dropdown
wireIndicators();

restoreFallbackPreference();
document.getElementById('allowFallbackToggle')?.addEventListener('change', e=>{
  allowSyntheticFallback = e.target.checked;
  persistFallbackPreference();
  loadHistory();
});

// Optional: Bulk Train All button support if present in another UI referencing this board
const bulkTrainBtn = document.getElementById('stock-train-btn');
if(bulkTrainBtn && !bulkTrainBtn.dataset._wired){
  bulkTrainBtn.dataset._wired='1';
  bulkTrainBtn.addEventListener('click', async()=>{
    bulkTrainBtn.disabled=true; const orig=bulkTrainBtn.textContent; bulkTrainBtn.textContent='Training…';
    try{ const r= await fetchJSON('/api/stock/train/all',{method:'POST'}); console.log('bulk train', r); }
    catch(e){ console.warn('Bulk train failed', e); }
    finally{ setTimeout(()=>{ bulkTrainBtn.disabled=false; bulkTrainBtn.textContent=orig; }, 1500); }
  });
}
})();