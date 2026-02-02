(function(){
  const qs = (s, r=document) => r.querySelector(s);
  const pretty = (obj) => `<pre>${typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2)}</pre>`;
  const safeFetch = async (url, opts={}) => {
    try {
      const res = await fetch(url, opts);
      const ct = res.headers.get('content-type') || '';
      const body = ct.includes('application/json') ? await res.json() : await res.text();
      if (!res.ok) throw new Error((body && body.error) || res.statusText || 'Request failed');
      return body;
    } catch (e) {
      return { error: e.message || String(e) };
    }
  };

  const init = () => {
    const tickers = qs('#sb-tickers');
    const interval = qs('#sb-interval');
    const run = qs('#sb-run');
    const out = qs('#sb-results');
    if (!run || !out) return;
    run.addEventListener('click', async () => {
      const list = (tickers && tickers.value ? tickers.value : 'AAPL,MSFT,NVDA').split(',').map(s=>s.trim()).filter(Boolean);
      const iv = (interval && interval.value) || '1d';
      const results = [];
      for (const t of list) {
        const r = await safeFetch('/api/levels', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ ticker: t, interval: iv }) });
        results.push({ ticker: t, response: r });
      }
      out.innerHTML = results.map(x => `<div class="card"><h4>${x.ticker}</h4>${pretty(x.response)}</div>`).join('');
    });
  };

  document.addEventListener('DOMContentLoaded', init);
})();
