(function(){
  const qs = (s, r=document) => r.querySelector(s);
  const qsa = (s, r=document) => Array.from(r.querySelectorAll(s));
  // Determine API base override: query params or saved setting
  const API_BASE = (() => {
    const p = new URLSearchParams(location.search);
    const base = p.get('apiBase');
    const port = p.get('apiPort');
    if (base) return base.replace(/\/$/, '');
    if (port) return `${location.protocol}//${location.hostname}:${port}`;
    try { const saved = localStorage.getItem('api_base'); if (saved) return saved.replace(/\/$/, ''); } catch {}
    return '';
  })();
  const apiUrl = (url) => {
    if (!API_BASE) return url;
    if (url.startsWith('/api') || url === '/openapi.json' || url.startsWith('/openapi.json')) {
      return `${API_BASE}${url}`;
    }
    return url;
  };
  const setTheme = (mode) => {
    document.documentElement.dataset.theme = mode;
    document.body.className = mode;
    localStorage.setItem('theme_mode', mode);
  };
  const initTheme = () => {
    const saved = localStorage.getItem('theme_mode') || 'light';
    setTheme(saved);
    const btn = qs('#theme-toggle');
    if (btn) btn.addEventListener('click', () => setTheme(document.body.className === 'light' ? 'dark' : 'light'));
  };

  const el = {
    health: () => qs('#health'),
    llmBadge: () => qs('#llm-badge'),
    llmProvider: () => qs('#llm-provider'),
    llmModel: () => qs('#llm-model'),
    llmApply: () => qs('#llm-apply'),
    apiTarget: () => qs('#api-target'),
    apiApply: () => qs('#api-apply'),
    stockModePill: () => qs('#stock-mode-pill'),
    progress: () => qs('#global-progress .bar'),
  };

  const progress = {
    start(){ const b = el.progress(); if (b) { b.style.width = '10%'; b.parentElement.style.display = 'block'; }},
    tick(p){ const b = el.progress(); if (b) b.style.width = p + '%';},
    done(){ const b = el.progress(); if (b) { b.style.width = '100%'; setTimeout(()=>{ b.parentElement.style.display='none'; b.style.width='0%'; }, 250);} }
  };

  const safeFetch = async (url, opts={}) => {
    try {
      progress.start();
      const res = await fetch(apiUrl(url), { cache: 'no-store', ...opts });
      progress.tick(70);
      const ct = res.headers.get('content-type') || '';
      const body = ct.includes('application/json') ? await res.json() : await res.text();
      progress.done();
      if (!res.ok) throw new Error((body && body.error) || res.statusText || 'Request failed');
      return body;
    } catch (e) {
      progress.done();
      return { error: e.message || String(e) };
    }
  };

  // Lightweight local cache for history candles (per ticker/period/interval)
  const HISTORY_CACHE_KEY = 'finc_history_cache_v1';
  const loadHistoryCache = () => {
    try { return JSON.parse(localStorage.getItem(HISTORY_CACHE_KEY) || '{}'); } catch { return {}; }
  };
  const saveHistoryCache = (obj) => {
    try { localStorage.setItem(HISTORY_CACHE_KEY, JSON.stringify(obj)); } catch {}
  };
  const mergeCandles = (a=[], b=[]) => {
    const map = new Map();
    a.forEach(c => c && map.set(c.ts, c));
    b.forEach(c => c && map.set(c.ts, c));
    return Array.from(map.values()).sort((x,y) => x.ts - y.ts);
  };

  const updateHealth = async () => {
    const h = el.health(); if (!h) return;
    h.textContent = 'Checking…';
    const res = await safeFetch('/health');
    if (res && res.status === 'ok') h.textContent = 'OK'; else h.textContent = res.error || 'Unavailable';
  };

  const loadLLMControls = () => {
    const provider = el.llmProvider();
    const model = el.llmModel();
    const badge = el.llmBadge();
    const apply = el.llmApply();
    const saved = JSON.parse(localStorage.getItem('llm_settings') || '{}');
    if (provider && saved.provider) provider.value = saved.provider;
    if (model && saved.model) model.value = saved.model;
    const renderBadge = () => { if (badge) badge.textContent = `LLM: ${(provider && provider.value) || 'mock'} › ${(model && model.value) || 'gpt-4o-mini'}`; };
    renderBadge();
    if (apply) apply.addEventListener('click', async () => {
      const body = {
        provider: provider ? provider.value : 'mock',
        model: model ? model.value : 'gpt-4o-mini'
      };
      localStorage.setItem('llm_settings', JSON.stringify(body));
      renderBadge();
      // Update backend LLM runtime settings
      await safeFetch('/api/admin/llm', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
    });
  };

  const pretty = (obj) => `<pre>${typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2)}</pre>`;
  const setHTML = (sel, html) => { const n = qs(sel); if (n) n.innerHTML = html; };

  const loadAPISwitcher = () => {
    const targetSel = el.apiTarget();
    const applyBtn = el.apiApply();
    const pill = el.stockModePill();
    const setPill = (base) => { if (pill) pill.textContent = `API: ${base ? base : 'same-origin'}`; };
    let saved = null;
    try { saved = localStorage.getItem('api_base') || null; } catch {}
    // Default to 8000 if nothing set and no query override
    const p = new URLSearchParams(location.search);
    if (!saved && !p.get('apiBase') && !p.get('apiPort')) {
      saved = `${location.protocol}//127.0.0.1:8000`;
      try { localStorage.setItem('api_base', saved); } catch {}
    }
    if (targetSel) {
      targetSel.value = saved || '';
    }
    setPill(saved);
    if (applyBtn) {
      applyBtn.addEventListener('click', () => {
        const v = targetSel ? targetSel.value.trim() : '';
        try { if (v) localStorage.setItem('api_base', v); else localStorage.removeItem('api_base'); } catch {}
        setPill(v);
        // optional reload to ensure all modules pick up change
        location.reload();
      });
    }
  };

  // API Page: Live OpenAPI introspection (supports backend override via query)
  const initAPIExplorer = () => {
    const host = qs('#api-endpoints');
    const filterInput = qs('#api-filter');
    const refreshBtn = qs('#api-refresh');
    if (!host) return;

    const getApiBase = () => {
      const p = new URLSearchParams(location.search);
      const override = p.get('apiBase');
      const port = p.get('apiPort');
      if (override) return override.replace(/\/$/, '');
      if (port) return `${location.protocol}//${location.hostname}:${port}`;
      return '';
    };

    let cache = { paths: {} };

    const render = (spec) => {
      const paths = spec && spec.paths ? spec.paths : {};
      const q = (filterInput && filterInput.value || '').toLowerCase();
      const items = [];
      const methods = ['get','post','put','patch','delete','options','head'];
      Object.keys(paths).sort().forEach(path => {
        const ops = paths[path];
        methods.forEach(m => {
          if (!ops[m]) return;
          const op = ops[m];
          const summary = (op.summary || op.operationId || '').toString();
          const text = `${m.toUpperCase()} ${path} ${summary}`.toLowerCase();
          if (q && !text.includes(q)) return;
          items.push(`<tr class="api-row">
            <td><span class="badge">${m.toUpperCase()}</span></td>
            <td><strong>${path}</strong></td>
            <td class="meta">${summary || ''}</td>
          </tr>`);
        });
      });
      host.innerHTML = `<div class="meta">Total routes: ${Object.keys(paths).length}</div>
        <table class="table"><tbody>${items.join('') || '<tr><td class="meta">No endpoints.</td></tr>'}</tbody></table>`;
    };

    const loadApiSpec = async () => {
      const base = getApiBase();
      const url = (base ? `${base}/openapi.json` : '/openapi.json');
      const r = await safeFetch(url);
      cache = r || { paths: {} };
      render(cache);
    };

    if (filterInput) filterInput.addEventListener('input', () => render(cache));
    if (refreshBtn) refreshBtn.addEventListener('click', () => loadApiSpec());
    loadApiSpec();
  };

  // Page: Main (AI Search on index.html)
  const initMain = () => {
    console.log('[initMain] initializing search handler...');
    const form = qs('#search-form');
    const query = qs('#search-query');
    const summarize = qs('#search-summarize');
    const answer = qs('#search-answer');
    const sources = qs('#search-sources');
    const followups = qs('#search-followups');
    const meta = qs('#search-meta');
    const spinner = qs('#search-spinner');
    const clearBtn = qs('#search-clear');
    const repeatBtn = qs('#search-repeat');
    
    console.log('[initMain] form=', form, 'query=', query);
    if (!form || !query) { console.warn('[initMain] no form or query element, skipping'); return; }
    
    let lastQuery = '';
    
    const renderSources = (results) => {
      if (!results || !results.length) return '<li class="meta">No sources found.</li>';
      return results
        .filter(s => s && s.url && !/example\.com/i.test(s.url))
        .map(s => {
          const url = s.url || '';
          const title = s.title || url;
          const snippet = s.snippet || '';
          let host = '';
          try { const u = new URL(url); host = u.hostname; } catch {}
          return `<li>
            <a href="${url}" target="_blank" rel="noopener noreferrer">${title}</a>
            ${host ? ` <span class="badge subtle">${host}</span>` : ''}
            ${snippet ? `<div class="meta" style="margin-top:4px;">${snippet}</div>` : ''}
          </li>`;
        }).join('');
    };
    
    const doSearch = async (ev) => {
      console.log('[doSearch] triggered, event=', ev);
      if (ev) ev.preventDefault();
      const q = (query.value || '').trim();
      console.log('[doSearch] query=', q);
      if (!q) return;
      
      lastQuery = q;
      if (repeatBtn) repeatBtn.style.display = 'inline-block';
      if (spinner) spinner.style.display = 'inline-block';
      if (answer) answer.innerHTML = '<div class="meta">Searching…</div>';
      if (sources) sources.innerHTML = '';
      if (followups) followups.innerHTML = '';
      if (meta) meta.textContent = '';
      
      try {
        const body = {
          query: q,
          top_n: 6,
          summarize: !!(summarize && summarize.checked)
        };
        
        // Use search_v2 endpoint
        console.log('[doSearch] calling /api/search_v2 with body=', body);
        let r = await safeFetch('/api/search_v2', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        });
        console.log('[doSearch] search_v2 response=', r);
        
        // Fallback to GET /api/search if search_v2 fails
        if (r && r.error) {
          const params = new URLSearchParams({ q: q, top_n: '6', summarize_sources: String(body.summarize) });
          r = await safeFetch(`/api/search?${params.toString()}`);
        }
        
        // Display results
        const results = (r && r.results) || (r && r.sources) || [];
        const summaries = (r && r.summaries) || (r && r.summary) || '';
        const suggestions = (r && r.suggestions) || (r && r.follow_up_questions) || [];
        
        if (meta) meta.textContent = `Query: ${q} • ${results.length} result${results.length !== 1 ? 's' : ''} • ${new Date().toLocaleTimeString()}`;
        
        if (answer) {
          if (summaries) {
            answer.innerHTML = `<div class="summary">${typeof summaries === 'string' ? summaries : JSON.stringify(summaries)}</div>`;
          } else if (results.length) {
            // Generate a simple summary from snippets
            const snippets = results.slice(0, 3).map(s => s.snippet || s.title || '').filter(Boolean);
            answer.innerHTML = `<div class="summary">${snippets.join(' … ')}</div>`;
          } else {
            answer.innerHTML = '<div class="meta">No answer generated.</div>';
          }
        }
        
        if (sources) sources.innerHTML = renderSources(results);
        
        if (followups) {
          if (suggestions.length) {
            followups.innerHTML = suggestions.map(s => `<li class="chip">${s}</li>`).join('');
          } else {
            followups.innerHTML = '<li class="meta">No follow-up suggestions.</li>';
          }
        }
        
      } catch (e) {
        if (answer) answer.innerHTML = `<div class="meta error">Error: ${e.message || e}</div>`;
      } finally {
        if (spinner) spinner.style.display = 'none';
      }
    };
    
    form.addEventListener('submit', doSearch);
    
    if (clearBtn) clearBtn.addEventListener('click', () => {
      if (query) query.value = '';
      if (answer) answer.innerHTML = '';
      if (sources) sources.innerHTML = '';
      if (followups) followups.innerHTML = '';
      if (meta) meta.textContent = '';
      if (repeatBtn) repeatBtn.style.display = 'none';
    });
    
    if (repeatBtn) repeatBtn.addEventListener('click', () => {
      if (lastQuery && query) {
        query.value = lastQuery;
        form.dispatchEvent(new Event('submit', { cancelable: true }));
      }
    });
  };

  // Page: Docs (weights editor)
  const initDocs = () => {
    const wrap = qs('#weights-editor'); if (!wrap) return;
    const refresh = qs('#weights-refresh');
    const save = qs('#weights-save');
    const render = (data) => { wrap.innerHTML = pretty(data || { info: 'No data (endpoint not available)' }); };
    const fetchWeights = async () => { const r = await safeFetch('/api/admin/weights'); render(r); };
    const saveWeights = async () => {
      const example = { rank_score: { trend: 0.5, volume: 0.3, momentum: 0.2 } };
      const r = await safeFetch('/api/admin/weights', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(example) });
      render(r);
    };
    if (refresh) refresh.addEventListener('click', fetchWeights);
    if (save) save.addEventListener('click', saveWeights);
    render();
  };

  // Page: API - simple web search viewer
  const initAPISearch = () => {
    const q = qs('#search-query');
    const n = qs('#search-topn');
    const btn = qs('#search-run');
    const out = qs('#search-results');
    if (!btn || !out) return;
    const renderSources = (sources) => {
      if (!sources || !sources.length) return '<div class="meta">No sources found.</div>';
      const rows = sources.map(s => {
        const url = s.url || '';
        const title = s.title || url;
        try { var u = new URL(url); var host = u.hostname; } catch { var host = ''; }
        return `<div class="card" style="margin-bottom:6px;">
          <div><a href="${url}" target="_blank" rel="noopener noreferrer">${title}</a></div>
          <div class="meta">${host}</div>
        </div>`;
      }).join('');
      return rows;
    };
    btn.addEventListener('click', async () => {
      const query = (q && q.value) || 'Nasdaq market activity';
      const topn = parseInt((n && n.value) || '6', 10);
      const r = await safeFetch(`/api/search?q=${encodeURIComponent(query)}&top_n=${topn}`);
      if (r && r.sources) {
        out.innerHTML = renderSources(r.sources);
      } else {
        out.innerHTML = pretty(r);
      }
    });
  };

  // Page: FIN-C
  const initFINC = () => {
    // Ensure candlestick controller is registered when the financial plugin is loaded via CDN.
    const ensureCandleRegistered = () => {
      try {
        if (!window.Chart) return;
        const needRegister = !window.Chart.registry.controllers.get('candlestick');
        const hasGlobals = window.CandlestickController && window.CandlestickElement && window.FinancialScale;
        if (needRegister && hasGlobals) {
          window.Chart.register(
            window.CandlestickController,
            window.OhlcController,
            window.CandlestickElement,
            window.OhlcElement,
            window.FinancialScale
          );
        }
      } catch (e) {
        console.warn('Candlestick registration skipped:', e);
      }
    };
    ensureCandleRegistered();
    const investorPalette = ['#34d399', '#60a5fa', '#f472b6', '#facc15', '#a78bfa'];
    const ensureInvestorBlocksPlugin = () => {
      if (!window.Chart || window.Chart.__investorBlocksPlugin) return;
      const investorBlocksPlugin = {
        id: 'investorBlocks',
        afterDatasetsDraw(chart) {
          if (!chart.$showInstitutionalBlocks) return;
          const payload = chart.$investorBlocks;
          if (!payload || typeof payload.lookup !== 'function') return;
          const meta = chart.getDatasetMeta(0);
          if (!meta || !meta.data || !meta.data.length) return;
          const ctx = chart.ctx;
          const opts = chart.$investorBlockOptions || {};
          const blockWidth = opts.width || 12;
          const maxHeight = opts.height || 36;
          const gap = typeof opts.gap === 'number' ? opts.gap : 2;
          ctx.save();
          meta.data.forEach(element => {
            const raw = element && element.$context ? element.$context.raw : null;
            const tsMs = raw && (raw.tsMs || raw.ts || raw.x);
            if (!tsMs) return;
            const block = payload.lookup(tsMs);
            if (!block || !block.segments || !block.segments.length) return;
            const total = block.totalPercent || block.segments.reduce((sum, seg) => sum + (seg.percent || 0), 0);
            if (!total) return;
            const candleWidth = element.width || element._width || (element._model && element._model.width) || 8;
            const xBase = (element.x || 0) + (candleWidth / 2) + 4;
            let yCursor = chart.chartArea.bottom - gap;
            block.segments.forEach(seg => {
              const portion = (seg.percent || 0) / total;
              if (portion <= 0) return;
              const h = Math.max(3, maxHeight * portion);
              const yTop = yCursor - h;
              ctx.fillStyle = seg.color || '#4ade80';
              ctx.fillRect(xBase, yTop, blockWidth, h);
              yCursor = yTop - gap;
            });
          });
          ctx.restore();
        }
      };
      window.Chart.register(investorBlocksPlugin);
      window.Chart.__investorBlocksPlugin = true;
    };
    ensureInvestorBlocksPlugin();

    const res = qs('#finc-results'); if (!res) return;
    const t = qs('#ticker'); const i = qs('#interval'); const p = qs('#period');
    const chartPeriod = qs('#chart-period');
    const chartInterval = qs('#chart-interval');
    const chartLiveToggle = qs('#chart-live');
    const chartLiveFreq = qs('#chart-live-freq');
    const chartInstitutionalToggle = qs('#chart-institutional');
    const chartUseDb = qs('#chart-use-db');
    const chartClearCache = qs('#chart-clear-cache');
    const chartOhlc = qs('#finc-chart-ohlc');
    const chartUpdate = qs('#chart-update');
    const btnQuote = qs('#fetch-quote');
    const btnUpsert = qs('#db-upsert');
    const btnForecast = qs('#run-forecast');
    const btnSetups = qs('#fetch-setups');
    const btnLevels = qs('#fetch-levels');
    const btnFinviz = qs('#fetch-finviz');
    const btnTop10 = qs('#top10-refresh');
    const topOp = qs('#top10-op');
    const topPrice = qs('#top10-price');
    const topApply = qs('#top10-apply');
    const topPill = qs('#top10-filter-pill');
    const topBull = qs('#top10-bullish');
    const topBear = qs('#top10-bearish');
    const topBullStatus = qs('#top10-bullish-status');
    const topBearStatus = qs('#top10-bearish-status');
    const subtabBtns = qsa('.subtab-btn');
    const chartWrap = qs('#finc-chart-wrap');
    const chartCanvas = qs('#finc-chart');
    const chartStatus = qs('#finc-chart-status');
    const institutionalWrap = qs('#finc-institutional-wrap');
    const institutionalSummary = qs('#institutional-summary');
    const institutionalTopHolders = qs('#institutional-top-holders');
    let chart;
    let chartLiveTimer = null;
    let historyPollTimer = null;
    let lastRenderedCandles = [];
    let institutionalFocus = null;
    const HOLDINGS_CACHE_TTL = 180000;
    let holdingsCache = { symbol: null, fetchedAt: 0, data: null };
    const shouldShowInstitutional = () => !chartInstitutionalToggle || chartInstitutionalToggle.checked;
    const syncInstitutionalVisibility = () => {
      if (!institutionalWrap) return;
      institutionalWrap.style.display = shouldShowInstitutional() ? '' : 'none';
      if (chart) {
        chart.$showInstitutionalBlocks = shouldShowInstitutional();
        if (typeof chart.draw === 'function') chart.draw();
      }
    };
    syncInstitutionalVisibility();

    const stopLive = () => { if (chartLiveTimer) { clearTimeout(chartLiveTimer); chartLiveTimer = null; } };
    const stopHistoryPoll = () => { if (historyPollTimer) { clearTimeout(historyPollTimer); historyPollTimer = null; } };
    const liveEnabled = () => chartLiveToggle && chartLiveToggle.checked;
    const liveDelayMs = () => {
      const v = chartLiveFreq && chartLiveFreq.value ? parseInt(chartLiveFreq.value, 10) : 15;
      return (Number.isNaN(v) ? 15 : v) * 1000;
    };
    const render = (data) => res.innerHTML = pretty(data);
    const setActiveSubtab = (name) => {
      subtabBtns.forEach(b => b.classList.toggle('active', b.dataset.subtab === name));
      if (chartWrap) chartWrap.style.display = (name === 'chart') ? '' : 'none';
    };

    // Build a reference sources list for the given ticker
    const buildTickerSources = (sym) => {
      const t = (sym || '').toUpperCase();
      const list = [
        { title: 'Yahoo Finance — Quote', url: `https://finance.yahoo.com/quote/${t}` },
        { title: 'Yahoo Finance — Key Statistics', url: `https://finance.yahoo.com/quote/${t}/key-statistics` },
        { title: 'Yahoo Finance — Profile', url: `https://finance.yahoo.com/quote/${t}/profile` },
        { title: 'Yahoo Finance — News', url: `https://finance.yahoo.com/quote/${t}/news` },
        { title: 'Nasdaq — Market Activity', url: `https://www.nasdaq.com/market-activity/stocks/${t.toLowerCase()}` },
        { title: 'NYSE — Listing Page', url: `https://www.nyse.com/quote/XNYS:${t}` },
        { title: 'Investor Relations', url: `https://investors.dwavesys.com/` },
        { title: 'SEC EDGAR — Filings', url: `https://www.sec.gov/edgar/search/#/q=${encodeURIComponent(t)}` },
        { title: 'Bloomberg — Quote', url: `https://www.bloomberg.com/quote/${t}:US` },
        { title: 'MarketWatch — Quote', url: `https://www.marketwatch.com/investing/stock/${t.toLowerCase()}` },
        { title: 'TradingView — Charts', url: `https://www.tradingview.com/symbols/NYSE-${t}/` },
        { title: 'Finviz — Snapshot', url: `https://finviz.com/quote.ashx?t=${t}` },
      ];
      const items = list.map(s => {
        let host = '';
        try { const u = new URL(s.url); host = u.hostname; } catch {}
        return `<li><a href="${s.url}" target="_blank" rel="noopener noreferrer">${s.title}</a>${host?` <span class=\"badge subtle\">${host}</span>`:''}</li>`;
      }).join('');
      return `<div class="card"><h3>Sources</h3><ul class="list">${items}</ul></div>`;
    };

    const renderSummary = (q) => {
      const d = (q && q.details) || {};
      return `
        <div class="grid two">
          <div class="card"><strong>Previous Close:</strong> ${d.previous_close}</div>
          <div class="card"><strong>Open:</strong> ${d.open}</div>
          <div class="card"><strong>Bid:</strong> ${d.bid} x ${d.bid_size}</div>
          <div class="card"><strong>Ask:</strong> ${d.ask} x ${d.ask_size}</div>
          <div class="card"><strong>Day's Range:</strong> ${d.day_range}</div>
          <div class="card"><strong>52 Week Range:</strong> ${d.year_range}</div>
          <div class="card"><strong>Volume:</strong> ${d.volume}</div>
          <div class="card"><strong>Avg. Volume:</strong> ${d.average_volume}</div>
          <div class="card"><strong>Market Cap (intraday):</strong> ${d.market_cap}</div>
          <div class="card"><strong>Beta (5Y Monthly):</strong> ${d.beta_5y}</div>
          <div class="card"><strong>PE Ratio (TTM):</strong> ${d.pe_ratio_ttm ?? '--'}</div>
          <div class="card"><strong>EPS (TTM):</strong> ${d.eps_ttm ?? '--'}</div>
          <div class="card"><strong>Earnings Date:</strong> ${d.earnings_date ?? '--'}</div>
          <div class="card"><strong>Forward Dividend & Yield:</strong> ${(d.forward_dividend ?? '--')} / ${(d.forward_yield ?? '--')}</div>
          <div class="card"><strong>Ex-Dividend Date:</strong> ${d.ex_dividend_date ?? '--'}</div>
          <div class="card"><strong>1y Target Est:</strong> ${d.target_mean_price ?? '--'}</div>
        </div>
        <div class="card"><strong>Current (${q.currency || ''}):</strong> ${q.current}</div>
      `;
    };

    const renderNews = async (symbol) => {
      const r = await safeFetch(`/api/news?ticker=${encodeURIComponent(symbol)}`);
      const items = (r && r.items) || [];
      if (!items.length) { return '<div class="meta">No news.</div>'; }
      return items.map(n => `<div class="card"><a href="${n.url}" target="_blank" rel="noopener noreferrer">${n.title||n.url}</a><div class="meta">${n.publisher||''}</div></div>`).join('');
    };

    let currentSymbol = 'NVDA';
    const handleChartClick = (event) => {
      if (!chart || !chartCanvas) return;
      const elements = chart.getElementsAtEventForMode(event, 'nearest', { intersect: false }, false);
      if (!elements.length) {
        if (institutionalFocus !== null) {
          institutionalFocus = null;
          if (holdingsCache.data) {
            updateInstitutionalCards(holdingsCache.data, currentSymbol, { focusTs: null });
          }
        }
        return;
      }
      const idx = elements[0].index;
      const candle = lastRenderedCandles[idx];
      if (!candle) return;
      institutionalFocus = candle.ts * 1000;
      if (holdingsCache.data) {
        updateInstitutionalCards(holdingsCache.data, currentSymbol, { focusTs: institutionalFocus });
      }
    };
    const bindChartClickHandler = () => {
      if (chartCanvas && !chartCanvas.__fincClickBound) {
        chartCanvas.addEventListener('click', handleChartClick);
        chartCanvas.__fincClickBound = true;
      }
    };
    bindChartClickHandler();

    const renderChart = async (symbol) => {
      const prevSymbol = currentSymbol;
      currentSymbol = symbol || currentSymbol || 'NVDA';
      if (prevSymbol && prevSymbol !== currentSymbol) {
        institutionalFocus = null;
        if (holdingsCache.data && holdingsCache.symbol === currentSymbol) {
          updateInstitutionalCards(holdingsCache.data, currentSymbol, { focusTs: null });
        }
      }
      const interval = (chartInterval && chartInterval.value) || (i && i.value) || '1d';
      const period = (chartPeriod && chartPeriod.value) || (p && p.value) || '1mo';
      const preferDb = chartUseDb && chartUseDb.checked;
      const cacheKey = `${currentSymbol}|${period}|${interval}`;
      const cache = loadHistoryCache();
      const cachedCandles = (cache[cacheKey] && cache[cacheKey].candles) || [];
      let candles = cachedCandles;

      const historyBody = { ticker: currentSymbol, period, interval };
      if (preferDb) historyBody.source = 'cache';
      const r = await safeFetch(`/api/stock/history` , { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(historyBody) });
      if (r && r.error && !candles.length) {
        if (chartStatus) chartStatus.textContent = `Error: ${r.error}`;
        return;
      }
      const usedPeriod = (r && r.period) || period;
      const usedInterval = (r && r.interval) || interval;
      if (chartPeriod && r && r.period) chartPeriod.value = r.period;
      if (chartInterval && r && r.interval) chartInterval.value = r.interval;
      if (r && !r.error && r.candles) {
        candles = mergeCandles(cachedCandles, r.candles);
        cache[cacheKey] = { candles, updated_at: Date.now() };
        saveHistoryCache(cache);
      }
      
      if (!candles.length) {
        console.warn('[renderChart] No candle data received');
        if (chartStatus) chartStatus.textContent = 'No candle data received.';
        return;
      }
      
      // Sort by timestamp to keep x-axis ordered
      const ordered = candles.slice().sort((a, b) => a.ts - b.ts);
      lastRenderedCandles = ordered;
      const last = ordered[ordered.length - 1];

      // Format labels for line fallback
      const labels = ordered.map(c => {
        const d = new Date(c.ts * 1000);
        const isIntraday = ['1m','2m','5m','10m','15m','30m','60m','1h'].includes(usedInterval);
        return isIntraday
          ? d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' })
          : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
      });
      
      // Show the chart wrapper
      if (chartWrap) chartWrap.style.display = '';
      
      // Try candlestick chart if financial plugin available, fallback to line chart
      const hasCandlestick = window.Chart && window.Chart.registry && 
                             window.Chart.registry.controllers && 
                             window.Chart.registry.controllers.get('candlestick');
      
      if (hasCandlestick) {
        // Use candlestick chart
        const data = ordered.map(c => ({ x: c.ts * 1000, o: c.Open, h: c.High, l: c.Low, c: c.Close, tsMs: c.ts * 1000 }));
        if (!chart && chartCanvas && window.Chart) {
          const ctx = chartCanvas.getContext('2d');
          chart = new Chart(ctx, {
            type: 'candlestick',
            data: { datasets: [{ label: `${symbol}`, data }] },
            options: { 
              responsive: true,
              plugins: { legend: { display: false }, title: { display: true, text: `${symbol} Price History (${usedPeriod}, ${usedInterval} candles)`, color: '#fff' } }, 
              scales: { 
                x: { type: 'timeseries', ticks: { color: '#9aa4af' }, time: { displayFormats: { minute: 'MMM d, HH:mm', hour: 'MMM d, HH:mm', day: 'MMM d' } } }, 
                y: { ticks: { color: '#9aa4af' } } 
              } 
            }
          });
          chart.$investorBlockOptions = { width: 12, height: 40, gap: 3 };
        } else if (chart) {
          chart.data.datasets[0].data = data;
          chart.data.datasets[0].label = `${currentSymbol}`;
          if (chart.options && chart.options.plugins && chart.options.plugins.title) {
            chart.options.plugins.title.text = `${symbol} Price History (${usedPeriod}, ${usedInterval} candles)`;
          }
          chart.update();
        }
      } else {
        // Fallback: Line chart with Close prices
        const closeData = ordered.map(c => c.Close);
        const highData = ordered.map(c => c.High);
        const lowData = ordered.map(c => c.Low);
        
        if (!chart && chartCanvas && window.Chart) {
          const ctx = chartCanvas.getContext('2d');
          chart = new Chart(ctx, {
            type: 'line',
            data: {
              labels: labels,
              datasets: [
                { 
                  label: `${symbol} Close`, 
                  data: closeData, 
                  borderColor: '#4ade80', 
                  backgroundColor: 'rgba(74, 222, 128, 0.1)',
                  fill: false,
                  tension: 0.1
                },
                { 
                  label: 'High', 
                  data: highData, 
                  borderColor: '#60a5fa', 
                  borderDash: [5, 5],
                  fill: false,
                  tension: 0.1
                },
                { 
                  label: 'Low', 
                  data: lowData, 
                  borderColor: '#f87171', 
                  borderDash: [5, 5],
                  fill: false,
                  tension: 0.1
                }
              ]
            },
            options: { 
              responsive: true,
              plugins: { 
                legend: { display: true, labels: { color: '#9aa4af' } },
                title: { display: true, text: `${symbol} Price History (${period}, ${interval} candles)`, color: '#fff' }
              }, 
              scales: { 
                x: { ticks: { color: '#9aa4af' }, grid: { color: 'rgba(255,255,255,0.1)' } }, 
                y: { ticks: { color: '#9aa4af' }, grid: { color: 'rgba(255,255,255,0.1)' } } 
              } 
            }
          });
        } else if (chart) {
          chart.data.labels = labels;
          chart.data.datasets[0].data = closeData;
          chart.data.datasets[0].label = `${currentSymbol} Close`;
          if (chart.data.datasets[1]) chart.data.datasets[1].data = highData;
          if (chart.data.datasets[2]) chart.data.datasets[2].data = lowData;
          chart.options.plugins.title.text = `${symbol} Price History (${usedPeriod}, ${usedInterval} candles)`;
          chart.update();
        }
      }

      if (chartStatus) {
        const src = (r && r.source) ? r.source : 'live';
        const note = (r && r.note) ? ` • ${r.note}` : '';
        const liveNote = liveEnabled() ? ` • live ${liveDelayMs()/1000}s` : '';
        const tsText = ` • updated ${new Date().toLocaleTimeString()}`;
        chartStatus.textContent = `Chart: ${currentSymbol} • ${usedPeriod} • ${usedInterval} • ${src}${note}${liveNote}${tsText}`;
      }
      if (chartOhlc && last) {
        const fmt = (v) => (usedInterval.endsWith('m') || usedInterval.endsWith('h') || last.Close < 10) ? Number(v).toFixed(3) : Number(v).toFixed(2);
        chartOhlc.textContent = `O ${fmt(last.Open)}  H ${fmt(last.High)}  L ${fmt(last.Low)}  C ${fmt(last.Close)}  Vol ${last.Volume}`;
      }
      if (chart) {
        chart.$showInstitutionalBlocks = shouldShowInstitutional();
        if (holdingsCache.data && holdingsCache.symbol === currentSymbol) {
          chart.$investorBlocks = holdingsCache.data.__blocks || null;
        }
        if (typeof chart.draw === 'function') chart.draw();
      }

      // If live mode is on, schedule the next refresh
      stopLive();
      stopHistoryPoll();
      if (liveEnabled()) {
        chartLiveTimer = setTimeout(async () => { await renderChart(currentSymbol); }, liveDelayMs());
      } else {
        // Background incremental update every 30s to keep cache warm
        historyPollTimer = setTimeout(async () => { await renderChart(currentSymbol); }, 30000);
      }
    };

    const renderStats = (d) => {
      const s = d.statistics || {}; const entries = Object.entries(s);
      if (!entries.length) return '<div class="meta">No statistics available.</div>';
      return entries.map(([k,v]) => `<div class="card"><strong>${k}</strong>: ${v}</div>`).join('');
    };
    const renderProfile = (d) => {
      const p = d.profile || {}; const entries = Object.entries(p);
      if (!entries.length) return '<div class="meta">No profile available.</div>';
      return entries.map(([k,v]) => `<div class="card"><strong>${k}</strong>: ${v}</div>`).join('');
    };
    const renderFinancials = (d) => {
      const f = d.financials || {}; const entries = Object.entries(f);
      if (!entries.length) return '<div class="meta">No financials available.</div>';
      return entries.map(([k,v]) => `<div class="card"><strong>${k}</strong>: ${v}</div>`).join('');
    };
    const renderAnalysis = async (symbol) => {
      const body = { ticker: symbol, interval: (i && i.value) || '1d' };
      const r = await safeFetch('/api/scan-to-setups', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      return pretty(r);
    };
    const parseNumeric = (value) => {
      if (value === null || value === undefined) return 0;
      const num = parseFloat(String(value).replace(/[^0-9.-]/g, ''));
      return Number.isNaN(num) ? 0 : num;
    };
    const formatMagnitude = (value) => {
      const num = Number(value) || 0;
      const abs = Math.abs(num);
      if (abs >= 1e9) return `${(num / 1e9).toFixed(2)}B`;
      if (abs >= 1e6) return `${(num / 1e6).toFixed(2)}M`;
      if (abs >= 1e3) return `${(num / 1e3).toFixed(1)}K`;
      return num.toFixed(0);
    };
    const formatPercent = (value, withSign = true) => {
      if (!Number.isFinite(value)) return '--';
      const prefix = value > 0 && withSign ? '+' : '';
      return `${prefix}${value.toFixed(1)}%`;
    };
    const parseRowDate = (row) => {
      if (!row) return null;
      const raw = row['Date'] || row.date || row.asOfDate || row.reportDate || '';
      if (!raw) return null;
      const parsed = Date.parse(raw);
      if (!Number.isNaN(parsed)) return parsed;
      const parts = raw.match(/(\d{1,2})[\/](\d{1,2})[\/](\d{2,4})/);
      if (parts) {
        const mm = parts[1].padStart(2, '0');
        const dd = parts[2].padStart(2, '0');
        const yy = parts[3].length === 2 ? `20${parts[3]}` : parts[3];
        const iso = `${yy}-${mm}-${dd}`;
        const alt = Date.parse(iso);
        if (!Number.isNaN(alt)) return alt;
      }
      return null;
    };
    const buildHoldingsDateIndex = (rows = []) => {
      const map = new Map();
      rows.forEach(row => {
        const ts = parseRowDate(row);
        if (!ts) return;
        const key = new Date(ts).toISOString().slice(0, 10);
        if (!map.has(key)) map.set(key, []);
        map.get(key).push(row);
      });
      const keys = Array.from(map.keys()).sort((a, b) => Date.parse(a) - Date.parse(b));
      return { map, keys };
    };
    const prepareInvestorBlocks = (payload) => {
      const rows = (payload && payload.rows) || [];
      if (!rows.length) return null;
      const byStamp = new Map();
      rows.forEach(row => {
        const ts = parseRowDate(row);
        if (!ts) return;
        if (!byStamp.has(ts)) byStamp.set(ts, []);
        byStamp.get(ts).push(row);
      });
      if (!byStamp.size) return null;
      const keys = Array.from(byStamp.keys()).sort((a, b) => a - b);
      const palette = investorPalette || ['#34d399', '#60a5fa', '#f472b6', '#facc15', '#a78bfa'];
      const map = new Map();
      keys.forEach(ts => {
        const dateRows = byStamp.get(ts) || [];
        const total = dateRows.reduce((sum, row) => sum + parseNumeric(row['Shares Held'] || row.sharesHeld), 0);
        if (!total) return;
        const segments = dateRows
          .slice()
          .sort((a, b) => parseNumeric(b['Shares Held'] || b.sharesHeld) - parseNumeric(a['Shares Held'] || a.sharesHeld))
          .slice(0, 4)
          .map((row, idx) => ({
            name: row['Owner Name'] || row.ownerName || row.owner || row.holder || 'Unknown',
            percent: (parseNumeric(row['Shares Held'] || row.sharesHeld) / total) * 100,
            shares: parseNumeric(row['Shares Held'] || row.sharesHeld),
            color: palette[idx % palette.length]
          }));
        if (segments.length) {
          const totalPercent = segments.reduce((sum, seg) => sum + (seg.percent || 0), 0);
          map.set(ts, { segments, totalPercent, label: new Date(ts).toLocaleDateString() });
        }
      });
      if (!map.size) return null;
      const lookup = (tsMs) => {
        if (!keys.length) return null;
        const target = typeof tsMs === 'number' ? tsMs : Date.parse(tsMs);
        if (!Number.isFinite(target)) return null;
        let bestTs = null;
        let bestDiff = Infinity;
        keys.forEach(key => {
          const diff = Math.abs(key - target);
          if (diff < bestDiff) {
            bestDiff = diff;
            bestTs = key;
          }
        });
        if (bestTs === null) return null;
        return map.get(bestTs) || null;
      };
      return { map, keys, lookup };
    };
    const selectHoldingsRowsForTs = (payload, focusTs) => {
      const rows = (payload && payload.rows) || [];
      if (!rows.length || !focusTs) return { rows, label: null };
      if (!payload.__dateIndex) payload.__dateIndex = buildHoldingsDateIndex(rows);
      const idx = payload.__dateIndex || { map: new Map(), keys: [] };
      if (!idx.keys.length) return { rows, label: null };
      const target = focusTs;
      let bestKey = null;
      let bestDiff = Number.POSITIVE_INFINITY;
      idx.keys.forEach(key => {
        const stamp = Date.parse(key);
        if (Number.isNaN(stamp)) return;
        const diff = Math.abs(stamp - target);
        if (diff < bestDiff) {
          bestDiff = diff;
          bestKey = key;
        }
      });
      if (!bestKey) return { rows, label: null };
      return { rows: idx.map.get(bestKey) || rows, label: new Date(bestKey).toLocaleDateString(), key: bestKey };
    };
    const updateInstitutionalCards = (payload, symbol, opts = {}) => {
      if (!institutionalWrap) return;
      const allRows = Array.isArray(payload && payload.rows) ? payload.rows.filter(Boolean) : [];
      const appliedFocus = typeof opts.focusTs === 'number' ? opts.focusTs : institutionalFocus;
      const selection = appliedFocus ? selectHoldingsRowsForTs(payload, appliedFocus) : { rows: allRows, label: null };
      const rows = (selection.rows && selection.rows.length) ? selection.rows : allRows;
      const focusLabel = selection.label && rows.length ? selection.label : null;
      syncInstitutionalVisibility();
      if (!rows.length) {
        if (institutionalSummary) institutionalSummary.innerHTML = `<h3>Institutional Knowledge</h3><div class="meta">No institutional filings were found for ${symbol}.</div>`;
        if (institutionalTopHolders) institutionalTopHolders.innerHTML = `<h3>Top Holders</h3><div class="meta">No institutional holders for ${symbol}.</div>`;
        return;
      }
      const totalShares = rows.reduce((sum, row) => sum + parseNumeric(row['Shares Held'] || row.sharesHeld), 0);
      const netChange = rows.reduce((sum, row) => sum + parseNumeric(row['Change (Shares)'] || row.changeShares), 0);
      const pctSamples = rows
        .map(row => parseNumeric(row['Change (%)'] || row.sharesPercent))
        .filter(val => Number.isFinite(val) && val !== 0);
      const avgPct = pctSamples.length ? pctSamples.reduce((sum, val) => sum + val, 0) / pctSamples.length : 0;
      const sortedRows = rows
        .slice()
        .sort((a, b) => parseNumeric(b['Shares Held'] || b.sharesHeld) - parseNumeric(a['Shares Held'] || a.sharesHeld));
      const topHolders = focusLabel ? sortedRows : sortedRows.slice(0, 5);
      const topThreeShares = topHolders
        .slice(0, 3)
        .reduce((sum, row) => sum + parseNumeric(row['Shares Held'] || row.sharesHeld), 0);
      const concentration = totalShares ? (topThreeShares / totalShares) * 100 : 0;
      const lastStamp = rows.reduce((latest, row) => {
        const stamp = Date.parse(row['Date'] || row.date || row.asOfDate || '');
        if (Number.isNaN(stamp)) return latest;
        return latest === null ? stamp : Math.max(latest, stamp);
      }, null);
      const direction = netChange > 0 ? 'Accumulation' : netChange < 0 ? 'Distribution' : 'Neutral';
      const directionColor = netChange > 0 ? '#4ade80' : netChange < 0 ? '#f87171' : '#9aa4af';
      if (institutionalSummary) {
        institutionalSummary.innerHTML = `
          <h3>Institutional Knowledge</h3>
          <div class="meta">Ticker ${symbol} • ${rows.length} holder${rows.length === 1 ? '' : 's'}${focusLabel ? ` • filings on ${focusLabel}` : ''}${lastStamp && !focusLabel ? ` • last report ${new Date(lastStamp).toLocaleDateString()}` : ''}</div>
          <div class="grid two" style="gap:12px;margin-top:8px;">
            <div>
              <div class="meta">Shares Held</div>
              <div style="font-weight:600;font-size:1.25rem;">${formatMagnitude(totalShares)} sh</div>
            </div>
            <div>
              <div class="meta">Net Flow</div>
              <div style="font-weight:600;font-size:1.25rem;color:${directionColor};">${netChange >= 0 ? '+' : ''}${formatMagnitude(netChange)} sh</div>
            </div>
            <div>
              <div class="meta">Top 3 Concentration</div>
              <div style="font-weight:600;">${formatPercent(concentration, false)}</div>
            </div>
            <div>
              <div class="meta">Avg. Change</div>
              <div style="font-weight:600;">${formatPercent(avgPct)}</div>
            </div>
          </div>
          <div class="meta" style="margin-top:8px;">${focusLabel ? 'Focus: candle selection • ' : ''}Signal: ${direction} • Source: ${(payload && payload.source) || 'Nasdaq'} • Click empty chart space to reset.</div>
        `;
      }
      if (institutionalTopHolders) {
        const blocks = topHolders.map(row => {
          const owner = row['Owner Name'] || row.ownerName || row.owner || row.holder || 'Unknown';
          const rawShares = parseNumeric(row['Shares Held'] || row.sharesHeld);
          const shares = formatMagnitude(rawShares);
          const delta = parseNumeric(row['Change (Shares)'] || row.changeShares);
          const pctChange = row['Change (%)'] || row.sharesPercent || '';
          const sampleDate = row['Date'] || row.date || '';
          const deltaText = delta ? `${delta > 0 ? '+' : ''}${formatMagnitude(delta)} sh` : null;
          const meta = [sampleDate || null, pctChange || null, deltaText || null].filter(Boolean).join(' • ');
          const ownershipPct = totalShares ? (rawShares / totalShares) * 100 : 0;
          const pctLabel = ownershipPct ? formatPercent(ownershipPct, false) : '—';
          const barWidth = Math.min(100, Math.max(5, ownershipPct));
          return `<div class="holder-block" style="padding:10px 0;border-bottom:1px solid rgba(255,255,255,0.08);">
            <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;">
              <strong style="flex:1;">${owner}</strong>
              <span style="font-size:0.95rem;">${shares} sh</span>
            </div>
            <div style="display:flex;gap:8px;align-items:center;margin-top:6px;">
              <div style="flex:1; height:8px; border-radius:999px; overflow:hidden; background:rgba(255,255,255,0.08);">
                <div style="height:100%; width:${barWidth}%; background:linear-gradient(90deg,#34d399,#22d3ee);"></div>
              </div>
              <span class="meta" style="min-width:48px;text-align:right;">${pctLabel}</span>
            </div>
            <div class="meta" style="margin-top:4px;">${meta || '—'}</div>
          </div>`;
        }).join('');
        institutionalTopHolders.innerHTML = `
          <h3 style="margin:0 0 8px 0;">${focusLabel ? `Investors on ${focusLabel}` : 'Investor Blocks'}</h3>
          <div>${blocks || '<div class="meta">No institutional holders.</div>'}</div>
        `;
      }
    };
    const getHoldingsData = async (symbol, options = {}) => {
      const target = (symbol || currentSymbol || 'NVDA').toUpperCase();
      const rowsPerPage = options.rowsPerPage || 200;
      const force = options.force === true;
      const withinTtl = Date.now() - holdingsCache.fetchedAt < HOLDINGS_CACHE_TTL;
      if (!force && holdingsCache.symbol === target && holdingsCache.data && withinTtl) {
        return holdingsCache.data;
      }
      const body = { ticker: target, page: 1, rows_per_page: rowsPerPage };
      const data = await safeFetch('/api/stock/holdings', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      if (data && !data.error) {
        data.__dateIndex = buildHoldingsDateIndex(data.rows || []);
        data.__blocks = prepareInvestorBlocks(data);
        holdingsCache = { symbol: target, fetchedAt: Date.now(), data };
      }
      return data;
    };
    const loadInstitutionalKnowledge = async (symbol, opts = {}) => {
      if (!institutionalWrap) return null;
      const target = (symbol || currentSymbol || 'NVDA').toUpperCase();
      const allowUI = opts.ignoreToggle === true || shouldShowInstitutional();
      syncInstitutionalVisibility();
      if (allowUI && opts.showSpinner !== false) {
        if (institutionalSummary) institutionalSummary.innerHTML = `<h3>Institutional Knowledge</h3><div class="meta">Loading insights for ${target}…</div>`;
        if (institutionalTopHolders) institutionalTopHolders.innerHTML = `<h3>Top Holders</h3><div class="meta">Loading…</div>`;
      }
      const data = await getHoldingsData(target, { force: opts.force === true });
      if (!data || data.error) {
        if (allowUI) {
          const message = (data && data.error) || 'Unable to load holdings.';
          if (institutionalSummary) institutionalSummary.innerHTML = `<h3>Institutional Knowledge</h3><div class="meta error">${message}</div>`;
          if (institutionalTopHolders) institutionalTopHolders.innerHTML = `<h3>Top Holders</h3><div class="meta">No institutional disclosures.</div>`;
        }
        if (chart) {
          chart.$investorBlocks = null;
          if (typeof chart.draw === 'function') chart.draw();
        }
        return null;
      }
      const focusTs = opts.focusTs !== undefined ? opts.focusTs : institutionalFocus;
      updateInstitutionalCards(data, target, { focusTs });
      if (chart) {
        chart.$investorBlocks = data.__blocks || null;
        chart.$showInstitutionalBlocks = shouldShowInstitutional();
        chart.$investorBlockOptions = chart.$investorBlockOptions || { width: 12, height: 36, gap: 2 };
        if (typeof chart.draw === 'function') chart.draw();
      }
      return data;
    };
    const renderHoldingsTable = (data) => {
      const cols = (data && data.columns) || [];
      const rows = (data && data.rows) || [];
      const src = data && data.url ? `<a href="${data.url}" target="_blank" rel="noopener noreferrer">Nasdaq</a>` : 'Nasdaq';

      // Persist state for pagination/search
      window.__holdingsState = {
        cols,
        rows,
        page: 1,
        pageSize: 15,
        filter: '',
        source: src,
        note: (data && data.note) || ''
      };

      const render = () => {
        const st = window.__holdingsState || { rows: [], cols: [] };
        const term = (st.filter || '').toLowerCase();
        const filtered = term
          ? st.rows.filter(r => Object.values(r || {}).some(v => String(v || '').toLowerCase().includes(term)))
          : st.rows;
        const pages = Math.max(1, Math.ceil(filtered.length / st.pageSize));
        const page = Math.min(Math.max(1, st.page), pages);
        const start = (page - 1) * st.pageSize;
        const pageRows = filtered.slice(start, start + st.pageSize);

        const header = st.cols.length ? `<tr>${st.cols.map(c => `<th>${c}</th>`).join('')}</tr>` : '';
        const bodyRows = pageRows.map(r => {
          const cells = st.cols.length ? st.cols.map(c => `<td>${(r && r[c]) || ''}</td>`) : Object.values(r || {}).map(v => `<td>${v}</td>`);
          return `<tr>${cells.join('')}</tr>`;
        }).join('');

        const pagesHtml = (() => {
          if (pages <= 12) {
            return Array.from({ length: pages }, (_, idx) => idx + 1)
              .map(n => `<button class="chip ${n===page?'active':''} holdings-page-btn" data-page="${n}">${n}</button>`)
              .join('');
          }
          // Compact pagination: first, window around current, last
          const nums = new Set([1,2,pages-1,pages,page-1,page,page+1,page+2,page-2]);
          const ordered = Array.from(nums).filter(n=>n>=1 && n<=pages).sort((a,b)=>a-b);
          return ordered.map((n, idx) => {
            const prev = idx>0 ? ordered[idx-1] : null;
            const gap = prev && n - prev > 1;
            const gapHtml = gap ? '<span class="meta">…</span>' : '';
            return `${gapHtml}<button class="chip ${n===page?'active':''} holdings-page-btn" data-page="${n}">${n}</button>`;
          }).join('');
        })();

        const info = `<div class="meta">Source: ${st.source}${st.note ? ` (${st.note})` : ''} • ${filtered.length} row(s) • Page ${page}/${pages}</div>`;
        const table = filtered.length
          ? `<table class="table"><thead>${header}</thead><tbody>${bodyRows}</tbody></table>`
          : `<div class="meta">No institutional holdings found${st.note ? ` (${st.note})` : ''}. Source: ${st.source}</div>`;

        const controls = `<div class="row" style="gap:8px;flex-wrap:wrap;align-items:center;">
          <button id="holdings-search-btn" title="Search holdings">🔍</button>
          <input id="holdings-search" type="text" placeholder="Filter holdings" value="${st.filter || ''}" style="min-width:180px;">
          <button id="holdings-search-run" title="Run filter">Search</button>
          <span style="flex:1"></span>
          <div class="pagination" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">${pagesHtml}</div>
        </div>`;

        return `${info}${controls}<div class="table-wrap">${table}</div>`;
      };

      // Expose a single updater the handlers can call
      window.__holdingsRender = () => {
        const host = document.getElementById('finc-results');
        if (!host) return;
        host.innerHTML = render();
        const st = window.__holdingsState || {};
        const onSearch = () => {
          const input = document.getElementById('holdings-search');
          st.filter = input ? input.value.trim() : '';
          st.page = 1;
          window.__holdingsRender();
        };
        const searchBtn = document.getElementById('holdings-search-btn');
        const searchRun = document.getElementById('holdings-search-run');
        if (searchBtn) searchBtn.onclick = onSearch;
        if (searchRun) searchRun.onclick = onSearch;
        const searchInput = document.getElementById('holdings-search');
        if (searchInput) searchInput.onkeydown = (e) => { if (e.key === 'Enter') { onSearch(); } };
        document.querySelectorAll('.holdings-page-btn').forEach(btn => {
          btn.onclick = () => {
            const p = parseInt(btn.getAttribute('data-page') || '1', 10);
            st.page = Number.isNaN(p) ? 1 : p;
            window.__holdingsRender();
          };
        });
      };

      // Initial render
      setTimeout(() => window.__holdingsRender(), 0);
      return '<div class="meta">Loading holdings…</div>';
    };
    const renderHoldings = async (symbol, opts = {}) => {
      const data = await getHoldingsData(symbol, { force: opts.force === true, rowsPerPage: opts.rowsPerPage || 200 });
      if (!data || data.error) {
        if (chart) {
          chart.$investorBlocks = null;
          if (typeof chart.draw === 'function') chart.draw();
        }
        return `<div class="meta error">${(data && data.error) || 'Unable to load holdings.'}</div>`;
      }
      updateInstitutionalCards(data, (symbol || currentSymbol || 'NVDA').toUpperCase(), { focusTs: institutionalFocus });
      if (chart) {
        chart.$investorBlocks = data.__blocks || null;
        chart.$showInstitutionalBlocks = shouldShowInstitutional();
        if (typeof chart.draw === 'function') chart.draw();
      }
      return renderHoldingsTable(data);
    };

    const renderFinvizTable = (data) => {
      const rows = (data && data.rows) || [];
      if (!rows.length) return '<div class="meta">No Finviz snapshot.</div>';
      const trs = rows.map(r => {
        const cells = (r || []).map(c => `<td><div class="meta">${c && c.label ? c.label : ''}</div><div>${c && c.value ? c.value : ''}</div></td>`).join('');
        return `<tr>${cells}</tr>`;
      }).join('');
      const url = (data && data.url) || '';
      const link = url ? `<a href="${url}" target="_blank" rel="noopener noreferrer">Open Finviz</a>` : '';
      const peers = (data && Array.isArray(data.peers)) ? data.peers : [];
      const held = (data && Array.isArray(data.held_by)) ? data.held_by : [];
      const chips = (arr, label) => arr.length ? `<div class="row" style="gap:6px;flex-wrap:wrap;"><strong>${label}:</strong>${arr.map(x=>`<span class="badge subtle">${x}</span>`).join('')}</div>` : '';
      return `<div class="card"><div class="row" style="justify-content:space-between;align-items:center;"><strong>Finviz Snapshot</strong>${link ? `<span class="meta">${link}</span>` : ''}</div>${chips(peers,'Peers')}${chips(held,'Held by')}<div class="table-wrap"><table class="table">${trs}</table></div></div>`;
    };

    // Attach subtab button handlers (moved outside btnQuote so they work independently)
    subtabBtns.forEach(b => b.onclick = async () => {
      const symbol = (t && t.value) || currentSymbol || 'NVDA';
      const name = b.dataset.subtab;
      setActiveSubtab(name);
      if (name === 'summary') {
        res.innerHTML = '<div class="meta">Fetching quote…</div>';
        const q = await safeFetch('/api/stock/quote', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ ticker: symbol }) });
        res.innerHTML = renderSummary(q || {});
      }
      else if (name === 'details') {
        res.innerHTML = '<div class="meta">Fetching quote…</div>';
        const q = await safeFetch('/api/stock/quote', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ ticker: symbol }) });
        res.innerHTML = pretty(q || {});
      }
      else if (name === 'news') {
        // Use Yahoo Finance-backed endpoint only; allow running without prior quote
        res.innerHTML = '<div class="meta">Fetching Yahoo Finance news…</div>';
        try {
          const sym = (t && t.value) || symbol || 'NVDA';
          const yn = await safeFetch(`/api/news?ticker=${encodeURIComponent(sym)}&top_n=12`);
          const items = (yn && yn.items) ? yn.items.filter(n => n && n.url && !/example\.com/i.test(n.url)) : [];
          if (!items.length) { res.innerHTML = '<div class="meta">No news.</div>'; return; }
          // Build Perplexity-style summary + sources
          const normalize = s => (s||'').toLowerCase();
          const titles = items.map(n => n.title || n.url);
          const text = titles.join('. ');
          const kwords = [
            'earnings','guidance','forecast','revenue','profit','margin','upgrade','downgrade',
            'price','target','ai','chip','gpu','partnership','acquisition','lawsuit','regulatory'
          ];
          const signals = kwords.map(k => ({ k, count: (text.match(new RegExp(`\\b${k}\\b`, 'gi'))||[]).length }));
          const topSignals = signals.filter(s => s.count>0).sort((a,b)=>b.count-a.count).slice(0,4);
          const summaryBullets = [];
          if (topSignals.length) {
            topSignals.forEach(s => summaryBullets.push(`• ${s.k[0].toUpperCase()+s.k.slice(1)} appears in ${s.count} headline${s.count>1?'s':''}.`));
          } else {
            // Fallback: top headlines as bullets
            titles.slice(0,4).forEach(ti => summaryBullets.push(`• ${ti}`));
          }
          const sources = items.map(n => {
            let host = '';
            try { const u = new URL(n.url); host = u.hostname; } catch {}
            return `<li><a href="${n.url}" target="_blank" rel="noopener noreferrer">${n.title||n.url}</a>${host?` <span class=\"badge subtle\">${host}</span>`:''}</li>`;
          }).join('');
          const refs = buildTickerSources(sym);
          res.innerHTML = `
            <div class="card">
              <h3>Summary</h3>
              <div class="meta">Ticker: ${sym}</div>
              <ul class="list">${summaryBullets.map(b=>`<li>${b}</li>`).join('')}</ul>
            </div>
            <div class="card">
              <h3>Sources</h3>
              <ul class="list">${sources}</ul>
            </div>
            ${refs}
          `;
        } catch (e) {
          const sym = (t && t.value) || symbol || 'NVDA';
          res.innerHTML = buildTickerSources(sym);
        }
      }
      else if (name === 'chart') { 
        res.innerHTML = '<div class="meta">📈 Chart rendered below. Select period/interval and click Update Chart to refresh.</div>'; 
        if (chartWrap) chartWrap.style.display = ''; 
        await renderChart(symbol); 
        await loadInstitutionalKnowledge(symbol, { showSpinner: true, focusTs: institutionalFocus });
      }
      else if (name === 'statistics') { res.innerHTML = '<div class="meta">Statistics available via detailed providers.</div>'; }
      else if (name === 'profile') { res.innerHTML = '<div class="meta">Profile available via detailed providers.</div>'; }
      else if (name === 'financials') { res.innerHTML = '<div class="meta">Financials available via detailed providers.</div>'; }
      else if (name === 'holdings') {
        const sym = (t && t.value) || symbol || 'NVDA';
        res.innerHTML = '<div class="meta">Loading institutional holdings…</div>';
        res.innerHTML = await renderHoldings(sym);
      }
      else if (name === 'analysis') { res.innerHTML = await renderAnalysis(symbol); }
    });

    if (btnQuote) btnQuote.addEventListener('click', async () => {
      const symbol = (t && t.value) || 'NVDA';
      institutionalFocus = null;
      // Fetch comprehensive quote/details from backend
      const q = await safeFetch('/api/stock/quote', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ ticker: symbol }) });
      // Default to show Summary
      setActiveSubtab('summary');
      res.innerHTML = renderSummary(q || {});
      // Auto-render chart data silently
      await renderChart(symbol);
      await loadInstitutionalKnowledge(symbol, { force: true, focusTs: institutionalFocus });
    });

    const fetchFinvizSnapshot = async () => {
      const sym = (t && t.value) || currentSymbol || 'NVDA';
      if (res) res.innerHTML = '<div class="meta">Loading Finviz snapshot…</div>';
      const data = await safeFetch(`/api/finviz/snapshot?ticker=${encodeURIComponent(sym)}`);
      if (!data || data.error) {
        if (res) res.innerHTML = `<div class="meta error">${(data && data.error) || 'Unable to load Finviz snapshot.'}</div>`;
        return;
      }
      if (res) res.innerHTML = renderFinvizTable(data);
    };
    if (btnFinviz) btnFinviz.addEventListener('click', fetchFinvizSnapshot);

    const renderDbUpsertResult = (payload, sym) => {
      if (!payload || payload.error) {
        return `<div class="card"><div class="meta error">${(payload && payload.error) || 'Database update failed.'}</div></div>`;
      }
      const note = payload.note ? ` • ${payload.note}` : '';
      const preds = payload.predictions || {};
      const baseCard = `
        <div class="card">
          <h3 style="margin-top:0;">Database Update</h3>
          <div class="meta">Ticker ${sym || ''} • ${payload.upserted || 0} candle${(payload.upserted||0)===1?'':'s'} written${note}</div>
          <div class="meta">Predicted range ${preds.pred_low ?? '--'} → ${preds.pred_high ?? '--'} • Last close ${preds.last_close ?? '--'}</div>
        </div>`;
      const rows = Array.isArray(payload.recent_candles) ? payload.recent_candles : [];
      if (!rows.length) {
        return baseCard + '<div class="meta">No cached candles found for this ticker yet.</div>';
      }
      const formatPrice = (val) => {
        if (val === null || val === undefined || Number.isNaN(Number(val))) return '--';
        return Number(val).toFixed(2);
      };
      const formatVolume = (val) => {
        if (val === null || val === undefined || Number.isNaN(Number(val))) return '--';
        return Number(val).toLocaleString();
      };
      const fmtTs = (ts, iso) => {
        if (iso) return iso;
        const num = Number(ts);
        if (!Number.isFinite(num)) return '--';
        return new Date(num * 1000).toLocaleString();
      };
      const bodyRows = rows
        .map(row => `<tr>
            <td>${fmtTs(row.ts, row.ts_iso)}</td>
            <td>${formatPrice(row.open)}</td>
            <td>${formatPrice(row.high)}</td>
            <td>${formatPrice(row.low)}</td>
            <td>${formatPrice(row.close)}</td>
            <td>${formatVolume(row.volume)}</td>
          </tr>`)
        .join('');
      const table = `
        <div class="card">
          <h3 style="margin-top:0;">Latest candles in SQLite</h3>
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr><th>Timestamp</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr>
              </thead>
              <tbody>${bodyRows}</tbody>
            </table>
          </div>
        </div>`;
      return baseCard + table;
    };

    if (btnUpsert) btnUpsert.addEventListener('click', async () => {
      const body = { ticker: t && t.value || 'NVDA', period: '3mo', interval: i && i.value || '1d' };
      if (res) res.innerHTML = '<div class="meta">Running database update…</div>';
      const r = await safeFetch('/api/stock/upsert', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      if (res) {
        res.innerHTML = renderDbUpsertResult(r, body.ticker);
      }
    });
    if (btnForecast) btnForecast.addEventListener('click', async () => {
      const body = { ticker: t && t.value || 'NVDA', period: '3mo', interval: i && i.value || '1d' };
      const r = await safeFetch('/api/stock/forecast', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      render(r);
    });
    if (btnSetups) btnSetups.addEventListener('click', async () => {
      const body = { ticker: t && t.value || 'NVDA', interval: i && i.value || '1d' };
      const r = await safeFetch('/api/scan-to-setups', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      render(r);
    });
    if (btnLevels) btnLevels.addEventListener('click', async () => {
      const body = { ticker: t && t.value || 'NVDA', interval: i && i.value || '1d' };
      const r = await safeFetch('/api/levels', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      render(r);
    });

    if (chartUpdate) chartUpdate.addEventListener('click', async () => {
      const sym = (t && t.value) || currentSymbol || 'NVDA';
      setActiveSubtab('chart');
      if (chartWrap) chartWrap.style.display = '';
      if (res) res.innerHTML = '<div class="meta">Updating chart…</div>';
      await renderChart(sym);
      await loadInstitutionalKnowledge(sym, { showSpinner: false, focusTs: institutionalFocus });
    });

    if (chartClearCache) chartClearCache.addEventListener('click', async () => {
      try { localStorage.removeItem(HISTORY_CACHE_KEY); } catch {}
      if (chartStatus) chartStatus.textContent = 'Chart cache cleared';
      stopLive();
      stopHistoryPoll();
      if (!chart) return;
      const sym = (t && t.value) || currentSymbol || 'NVDA';
      if (res) res.innerHTML = '<div class="meta">Cache cleared. Refreshing chart…</div>';
      await renderChart(sym);
      await loadInstitutionalKnowledge(sym, { force: true, showSpinner: false, focusTs: institutionalFocus });
    });

    // Live-update chart when range/interval is changed (if already rendered)
    const tryAutoUpdate = async () => {
      if (!chart) return;
      const sym = (t && t.value) || currentSymbol || 'NVDA';
      if (chartStatus) chartStatus.textContent = 'Updating chart…';
      await renderChart(sym);
    };
    if (chartPeriod) chartPeriod.addEventListener('change', tryAutoUpdate);
    if (chartInterval) chartInterval.addEventListener('change', tryAutoUpdate);
    if (chartLiveToggle) chartLiveToggle.addEventListener('change', async () => {
      if (!chart) return;
      if (liveEnabled()) {
        if (chartStatus) chartStatus.textContent = 'Live on…';
        await renderChart(currentSymbol);
      } else {
        stopLive();
        if (chartStatus) chartStatus.textContent = 'Live off';
      }
    });
    if (chartLiveFreq) chartLiveFreq.addEventListener('change', async () => {
      if (!chart) return;
      if (liveEnabled()) {
        if (chartStatus) chartStatus.textContent = 'Updating chart…';
        await renderChart(currentSymbol);
      }
    });
    if (chartInstitutionalToggle) chartInstitutionalToggle.addEventListener('change', async () => {
      syncInstitutionalVisibility();
      if (chartInstitutionalToggle.checked) {
        await loadInstitutionalKnowledge(currentSymbol, { showSpinner: false, ignoreToggle: true, focusTs: institutionalFocus });
      }
    });
    if (chartUseDb) chartUseDb.addEventListener('change', async () => {
      if (!chart) return;
      if (chartStatus) chartStatus.textContent = chartUseDb.checked ? 'Loading cached chart…' : 'Loading live chart…';
      await renderChart(currentSymbol);
    });

    const renderTop10 = (lst) => {
      if (!lst || !lst.length) return '<div class="meta">(no data)</div>';
      return `<table class="table">
        <thead><tr><th>Ticker</th><th>Prev</th><th>Close</th><th>%Chg</th></tr></thead>
        <tbody>
          ${lst.map(r => {
            const pct = typeof r.pct_change === 'number' ? r.pct_change.toFixed(2) : r.pct_change;
            const color = parseFloat(pct) >= 0 ? 'color:#4ade80' : 'color:#f87171';
            return `<tr><td><strong>${r.ticker}</strong></td><td>${r.prev_close}</td><td>${r.close}</td><td style="${color}">${pct}%</td></tr>`;
          }).join('')}
        </tbody>
      </table>`;
    };
    const fallbackTop10 = () => {
      const names = ['NVDA','AAPL','MSFT','AMZN','GOOGL','META','TSLA','AMD','AVGO','NFLX'];
      return names.map((t, idx) => ({
        ticker: t,
        prev_close: '--',
        close: '--',
        pct_change: (idx % 2 === 0 ? 2.5 + idx * 0.1 : -2.1 - idx * 0.1).toFixed(2),
      }));
    };
    const fetchTop10 = async () => {
      console.log('[fetchTop10] fetching...');
      if (topBull) topBull.innerHTML = '<div class="meta">Loading...</div>';
      if (topBear) topBear.innerHTML = '<div class="meta">Loading...</div>';
      if (topBullStatus) topBullStatus.textContent = 'Refreshing…';
      if (topBearStatus) topBearStatus.textContent = 'Refreshing…';
      try {
        const op = topOp && topOp.value ? topOp.value : '';
        const priceVal = topPrice && topPrice.value ? parseFloat(topPrice.value) : null;
        const qsParams = new URLSearchParams({ limit: '10' });
        if (op) qsParams.set('price_op', op);
        if (priceVal !== null && !Number.isNaN(priceVal)) qsParams.set('price', String(priceVal));
        const r = await safeFetch(`/api/stock/top10?${qsParams.toString()}`);
        console.log('[fetchTop10] response=', r);
        if (r && r.bullish && r.bearish) {
          if (topBull) topBull.innerHTML = renderTop10(r.bullish);
          if (topBear) topBear.innerHTML = renderTop10(r.bearish);
          const when = r.generated_at || new Date().toISOString();
          const cacheNote = r.cache_age_sec !== undefined ? ` • cache age ${r.cache_age_sec}s` : '';
          if (topBullStatus) topBullStatus.textContent = `Updated ${new Date(when).toLocaleTimeString()}${cacheNote}`;
          if (topBearStatus) topBearStatus.textContent = `Updated ${new Date(when).toLocaleTimeString()}${cacheNote}`;
          if (topPill) {
            const meta = r.price_filter;
            if (meta && meta.op && meta.value !== undefined && meta.value !== null) {
              topPill.style.display = '';
              const label = meta.op === 'lt' ? '<' : meta.op === 'gt' ? '>' : '=';
              topPill.textContent = `price ${label} ${meta.value}`;
            } else {
              topPill.style.display = 'none';
            }
          }
        } else if (r && r.error) {
          if (topBull) topBull.innerHTML = `<div class="meta error">${r.error}</div>`;
          if (topBear) topBear.innerHTML = renderTop10(fallbackTop10());
          if (topBullStatus) topBullStatus.textContent = 'Top 10 API error';
          if (topBearStatus) topBearStatus.textContent = 'Showing fallback data';
        } else {
          if (topBull) topBull.innerHTML = renderTop10(fallbackTop10());
          if (topBear) topBear.innerHTML = renderTop10(fallbackTop10());
          if (topBullStatus) topBullStatus.textContent = 'Showing fallback data';
          if (topBearStatus) topBearStatus.textContent = 'Showing fallback data';
        }
      } catch (e) {
        console.error('[fetchTop10] error:', e);
        if (topBull) topBull.innerHTML = renderTop10(fallbackTop10());
        if (topBear) topBear.innerHTML = renderTop10(fallbackTop10());
        if (topBullStatus) topBullStatus.textContent = 'Fetch failed, using fallback';
        if (topBearStatus) topBearStatus.textContent = 'Fetch failed, using fallback';
      }
    };
    if (btnTop10) btnTop10.addEventListener('click', fetchTop10);
    if (topApply) topApply.addEventListener('click', fetchTop10);
    // Auto-load top10 on page init and when window regains focus (clicking back to this tab)
    fetchTop10();
    window.addEventListener('focus', fetchTop10);
  };

  // Page: News
  const initNews = () => {
    const q = qs('#news-query'); const cb = qs('#summarize-sources');
    const btn = qs('#news-search'); const out = qs('#news-results');
    const dq = qs('#discover-query'); const di = qs('#use-intraday'); const dn = qs('#discover-topn');
    const dbtn = qs('#discover-run'); const dout = qs('#discover-results');
    const renderSources = (sources) => {
      if (!sources || !sources.length) return '<div class="meta">No sources found.</div>';
      const rows = sources
        .filter(s => s && s.url && !/example\.com/i.test(s.url))
        .map(s => {
          const url = s.url || '';
          const title = s.title || url;
          let host = '';
          try { const u = new URL(url); host = u.hostname; } catch {}
          return `<div class="card" style="margin-bottom:6px;">
            <div><a href="${url}" target="_blank" rel="noopener noreferrer">${title}</a></div>
            <div class="meta">${host}</div>
          </div>`;
        }).join('');
      return rows || '<div class="meta">No sources found.</div>';
    };
    if (btn && out) btn.addEventListener('click', async () => {
      const body = { query: (q && q.value) || 'AI chips momentum', summarize_sources: !!(cb && cb.checked), top_n: 6 };
      // Prefer search_v2 for better results; fallback to GET /api/search
      let r = await safeFetch('/api/search_v2', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      if (r && r.error) {
        const params = new URLSearchParams({ q: body.query, top_n: String(body.top_n), summarize_sources: String(body.summarize_sources) });
        r = await safeFetch(`/api/search?${params.toString()}`);
      }
      const sources = (r && r.results) || (r && r.sources) || [];
      out.innerHTML = sources.length ? renderSources(sources) : pretty(r);
    });
    if (dbtn && dout) dbtn.addEventListener('click', async () => {
      const body = { query: (dq && dq.value) || 'semiconductor rally', top_n: parseInt((dn && dn.value) || '3', 10), use_intraday: !!(di && di.checked) };
      const r = await safeFetch('/api/discover-stocks', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      const sources = (r && r.sources) || [];
      const tickers = (r && r.tickers) || [];
      const header = tickers.length ? `<div class="card"><strong>Discovered tickers:</strong> ${tickers.join(', ')}</div>` : '';
      dout.innerHTML = header + renderSources(sources);
    });
  };

  // Page: Market
  const initMarket = () => {
    const btn = qs('#market-refresh'); const out = qs('#market-activity'); if (!btn || !out) return;
    const run = async () => {
      const latest = await safeFetch('/api/market/nasdaq/latest');
      const full = await safeFetch('/api/market/nasdaq/activity');
      out.innerHTML = `<div>${pretty(latest)}</div><div>${pretty(full)}</div>`;
    };
    btn.addEventListener('click', run);
  };

  // Page: Top Stocks
  const initTopStocks = () => {
    const bull = qs('#top-bullish'); const bear = qs('#top-bearish');
    const lim = qs('#top-limit'); const btn = qs('#top-refresh');
    if (!bull || !bear) return;
    const renderTop = (lst) => {
      if (!lst || !lst.length) return '<div class="meta">No data.</div>';
      return `<table class="table">
        <thead><tr><th>Ticker</th><th>Prev</th><th>Close</th><th>%</th></tr></thead>
        <tbody>${lst.map(r => `<tr><td>${r.ticker}</td><td>${r.prev_close}</td><td>${r.close}</td><td>${r.pct_change}</td></tr>`).join('')}</tbody>
      </table>`;
    };
    const run = async () => {
      const limit = parseInt((lim && lim.value) || '10', 10);
      const r = await safeFetch(`/api/stock/top10?limit=${limit}`);
      if (r && r.bullish && r.bearish) {
        bull.innerHTML = renderTop(r.bullish);
        bear.innerHTML = renderTop(r.bearish);
      } else {
        bull.innerHTML = pretty(r);
        bear.innerHTML = '';
      }
    };
    if (btn) btn.addEventListener('click', run);
    run();
  };

  // Page: Stock
  const initStock = () => {
    const t = qs('#stock-ticker'); const latest = qs('#stock-latest'); const synth = qs('#stock-synthetic'); const out = qs('#stock-result');
    if (!out) return;
    const runLatest = async () => {
      const r = await safeFetch(`/api/stock/latest?ticker=${encodeURIComponent((t && t.value) || 'NVDA')}`);
      out.innerHTML = pretty(r);
    };
    const runSynth = async () => {
      const r = await safeFetch(`/api/stock/synthetic?ticker=${encodeURIComponent((t && t.value) || 'NVDA')}`);
      out.innerHTML = pretty(r);
    };
    if (latest) latest.addEventListener('click', runLatest);
    if (synth) synth.addEventListener('click', runSynth);
  };

  // Page: Agents / Agent Run (minimal stubs)
  const initAgents = () => {
    const agentList = qs('#agent-list');
    const agentLearnSelect = qs('#agent-learn-select');
    const agentSettingsSelect = qs('#agent-settings-select');
    const agentAutoSelect = qs('#agent-auto-select');
    const agentAutoLogs = qs('#agent-auto-logs');
    const agentKnowledgeList = qs('#agent-knowledge-list');
    const agentLearnForm = qs('#agent-learn-form');
    const agentCreateForm = qs('#agent-create-form');
    const agentSettingsForm = qs('#agent-settings-form');
    const aiAgentForm = qs('#ai-agent-form');
    const agentQueryForm = qs('#agent-query-form');
    const agentQuerySelect = qs('#agent-query-select');
    const agentAnswer = qs('#agent-answer');
    const agentCitations = qs('#agent-citations');
    const agentUsedEntries = qs('#agent-used-entries');

    const refreshAgents = async () => {
      const r = await safeFetch('/api/agents');
      const agents = r && r.agents ? r.agents : [];
      const opts = agents.map(a => `<option value="${a.id}">${a.name}</option>`).join('');
      if (agentLearnSelect) agentLearnSelect.innerHTML = `<option value="">(select)</option>` + opts;
      if (agentSettingsSelect) agentSettingsSelect.innerHTML = `<option value="">(select)</option>` + opts;
      if (agentAutoSelect) agentAutoSelect.innerHTML = `<option value="">(select)</option>` + opts;
      if (agentQuerySelect) agentQuerySelect.innerHTML = `<option value="">(select)</option>` + opts;
      if (agentList) {
        agentList.innerHTML = agents.length ? agents.map(a => `
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
            <div><strong>${a.name}</strong><div class="meta">${a.description||''}</div></div>
            <div style="display:flex;gap:6px;" data-agent-id="${a.id}">
              <button data-id="${a.id}" class="btn-view">View</button>
              <button data-id="${a.id}" class="btn-delete">Delete</button>
              <span class="confirm-area" style="display:none; align-items:center; gap:6px;">
                <button class="btn-confirm">Confirm</button>
                <button class="btn-cancel">Cancel</button>
              </span>
            </div>
          </div>`).join('') : 'No agents yet.';
        // attach handlers
        qsa('.btn-view', agentList).forEach(b => b.addEventListener('click', async (ev)=>{
          const id = ev.currentTarget.dataset.id;
          const k = await safeFetch(`/api/agents/${id}/knowledge`);
          if (agentKnowledgeList) agentKnowledgeList.innerHTML = pretty(k);
        }));
        // Delete with inline confirm UI
        qsa('.btn-delete', agentList).forEach(b => b.addEventListener('click', async (ev)=>{
          const container = ev.currentTarget.parentElement;
          const confirmArea = container.querySelector('.confirm-area');
          if (!confirmArea) return;
          container.querySelector('.btn-delete').style.display = 'none';
          confirmArea.style.display = 'inline-flex';
          const onCancel = () => {
            confirmArea.style.display = 'none';
            container.querySelector('.btn-delete').style.display = '';
          };
          const onConfirm = async () => {
            const id = ev.currentTarget.dataset.id;
            await safeFetch(`/api/agents/${id}`, { method:'DELETE' });
            refreshAgents();
          };
          confirmArea.querySelector('.btn-cancel').addEventListener('click', onCancel, { once: true });
          confirmArea.querySelector('.btn-confirm').addEventListener('click', onConfirm, { once: true });
        }));
      }
    };

    if (agentCreateForm) {
      agentCreateForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const name = qs('#agent-name').value;
        const desc = qs('#agent-desc').value;
        const r = await safeFetch('/api/agents', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ name, description: desc }) });
        if (r && r.ok) {
          qs('#agent-name').value = '';
          qs('#agent-desc').value = '';
          refreshAgents();
        }
      });
    }

    if (agentLearnForm) {
      agentLearnForm.addEventListener('submit', async (e)=>{
        e.preventDefault();
        const aid = (agentLearnSelect && agentLearnSelect.value) || '';
        const topic = qs('#agent-topic').value || '';
        const maxSources = parseInt(qs('#agent-max-sources').value || '3', 10);
        if (!aid) { alert('Select an agent'); return; }
        // Use search_v2 to discover sources with snippets
        const searchRes = await safeFetch('/api/search_v2', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ query: topic, top_n: maxSources }) });
        const results = (searchRes && searchRes.results) ? searchRes.results : [];
        const out = [];
        for (const r of results) {
          const url = r.url;
          let teach = null;
          if (url) {
            teach = await safeFetch(`/api/agents/${aid}/teach`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ url }) });
          }
          if (!teach || teach.error) {
            const text = r.snippet || r.title || url || topic;
            teach = await safeFetch(`/api/agents/${aid}/teach`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ text }) });
          }
          out.push({ url, teach });
        }
        const node = qs('#agent-learn-output'); if (node) node.innerHTML = pretty(out);
      });
    }

    // Modular AI Agent run (local orchestration using search_v2)
    if (aiAgentForm) {
      aiAgentForm.addEventListener('submit', async (e)=>{
        e.preventDefault();
        const goal = qs('#ai-agent-goal').value || '';
        const context = qs('#ai-agent-context').value || '';
        const prefs = qs('#ai-agent-preferences').value || '';
        const out = [];
        const s = await safeFetch('/api/search_v2', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ query: goal, top_n: 5, summarize_sources: true }) });
        out.push({ step: 'search', result: s });
        const summary = (s.results || []).map(r => r.snippet || r.title).join('\n');
        out.push({ step: 'summary', text: summary });
        const node = qs('#ai-agent-output'); if (node) node.innerHTML = pretty(out);
      });
    }

    // Autonomous run: orchestrate teach+run cycles against a selected agent
    if (qs('#agent-auto-form')) {
      const autoForm = qs('#agent-auto-form');
      const autoCancel = qs('#agent-auto-cancel');
      let autoCancelFlag = false;
      autoForm.addEventListener('submit', async (e)=>{
        e.preventDefault();
        autoCancelFlag = false;
        if (autoCancel) autoCancel.disabled = false;
        const aid = (agentAutoSelect && agentAutoSelect.value) || '';
        const goal = qs('#agent-auto-goal').value || '';
        const maxSteps = parseInt(qs('#agent-auto-steps').value || '3', 10);
        if (!aid) { alert('Select an agent'); return; }
        agentAutoLogs.innerHTML = '';
        for (let step=1; step<=maxSteps; step++) {
          if (autoCancelFlag) break;
          const qtext = `${goal} (step ${step})`;
          const s = await safeFetch('/api/search_v2', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ query: qtext, top_n: 3 }) });
          agentAutoLogs.innerHTML += `<div class="card"><strong>Step ${step} - search</strong>${pretty(s)}</div>`;
          for (const src of (s.results||[])) {
              const url = src.url;
              let teach = null;
              if (url) {
                teach = await safeFetch(`/api/agents/${aid}/teach`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ url }) });
              }
              if (!teach || teach.error) {
                const text = src.snippet || src.title || url || qtext;
                teach = await safeFetch(`/api/agents/${aid}/teach`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ text }) });
              }
              agentAutoLogs.innerHTML += `<div class="meta">Teach: ${pretty(teach)}</div>`;
            }
          const run = await safeFetch(`/api/agents/${aid}/run`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ query: qtext, top_n: 3 }) });
          agentAutoLogs.innerHTML += `<div class="card"><strong>Step ${step} - run</strong>${pretty(run)}</div>`;
        }
        if (autoCancel) autoCancel.disabled = true;
      });
      if (autoCancel) autoCancel.addEventListener('click', ()=>{ autoCancelFlag = true; autoCancel.disabled = true; });
    }

    if (agentQueryForm) {
      agentQueryForm.addEventListener('submit', async (e)=>{
        e.preventDefault();
        const aid = (agentQuerySelect && agentQuerySelect.value) || '';
        const q = qs('#agent-question').value || '';
        const topk = parseInt(qs('#agent-topk').value || '3', 10);
        if (!aid) { alert('Select an agent'); return; }
        const r = await safeFetch(`/api/agents/${aid}/query`, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ question: q, top_k: topk }) });
        if (agentAnswer) agentAnswer.innerHTML = `<div class="card">${pretty(r.answer)}</div>`;
        const urls = (r.citations || []);
        const used = (r.used_entries || []);
        // Render citations with favicon + domain + title/snippet via metadata
        if (agentCitations) {
          const items = [];
          for (const u of urls) {
            try {
              const meta = await safeFetch(`/api/url/meta?url=${encodeURIComponent(u)}`);
              const title = meta.title || u;
              const host = meta.domain || '';
              const fav = meta.favicon || '';
              const desc = meta.description || '';
              items.push(`<div class="card" style="display:flex;gap:10px;align-items:flex-start;margin-bottom:8px;">
                ${fav ? `<img src="${fav}" alt="" style="width:16px;height:16px;object-fit:contain;margin-top:3px;" />` : ''}
                <div style="flex:1;">
                  <div><a href="${u}" target="_blank" rel="noopener noreferrer">${title}</a></div>
                  <div class="meta">${host ? `<span class="badge subtle">${host}</span>` : ''}</div>
                  ${desc ? `<div class="meta" style="margin-top:4px;">${desc}</div>` : ''}
                </div>
              </div>`);
            } catch (e) {
              items.push(`<div class="card"><a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a></div>`);
            }
          }
          agentCitations.innerHTML = items.join('') || '<div class="meta">No citations.</div>';
        }
        if (agentUsedEntries) {
          // Show the knowledge entries used
          const blocks = used.map(ent => `<div class="card"><div><strong>${ent.topic}</strong></div><div class="meta">${(ent.summary || '').slice(0, 280)}${(ent.summary||'').length>280?'…':''}</div></div>`);
          agentUsedEntries.innerHTML = blocks.join('') || '<div class="meta">No entries used.</div>';
        }
      });
    }

    // initial load
    refreshAgents();
  };

  // Boot
  document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    updateHealth();
    loadLLMControls();
    loadAPISwitcher();
    initMain();
    initDocs();
    initAPIExplorer();
    initAPISearch();
    initFINC();
    initNews();
    initMarket();
    initStock();
    const activeTab = document.body.dataset.activeTab || '';
    if (activeTab === 'top') initTopStocks();
    initAgents();
  });
})();
