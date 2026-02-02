import time, json, sys, os
import httpx

PORT = int(os.environ.get('DEMO_PORT', '8000'))  # default to primary server port
BASE = f'http://127.0.0.1:{PORT}'
SYMBOL = os.environ.get('DEMO_SYMBOL', 'AAPL')

def post(path, payload=None):
    with httpx.Client(timeout=30) as c:
        r = c.post(BASE+path, json=payload)
        return r.status_code, r.text, (r.headers.get('content-type') or '')

def get(path):
    with httpx.Client(timeout=30) as c:
        r = c.get(BASE+path)
        return r.status_code, r.text

def main():
    print('--- RESET (full) ---')
    print(post('/api/stock/reset', {'clear_models': True, 'clear_predictions': True, 'clear_tickers': True}))

    print('\n--- ADD ---')
    print(post('/api/stock/add', {'symbol': SYMBOL}))

    print('\n--- FORCE LIVE FETCH (one-off) ---')
    code, body, _ = post('/api/stock/fetch', {'symbol': SYMBOL, 'force_live': True})
    print(code, body[:300])
    if code != 200:
        print('Fetch failed, aborting.')
        sys.exit(1)

    print('\n--- SOURCE MAP AFTER FETCH ---')
    sc, smap_txt = get('/api/stock/source_map')
    print(sc, smap_txt[:400])
    live_ok = False
    try:
        smap = json.loads(smap_txt)
        meta = smap.get(SYMBOL, {})
        if meta.get('source') == 'live' and meta.get('synthetic') is False:
            live_ok = True
    except Exception:
        pass
    if not live_ok:
        print('ERROR: Source map does not indicate live data for', SYMBOL)
        sys.exit(2)

    print('\n--- TRAIN ---')
    print(post('/api/stock/train'))

    print('\n--- POLL TRAINING ---')
    for i in range(45):  # allow a bit more time
        sc, txt = get('/api/stock/list')
        try:
            js = json.loads(txt)
        except Exception:
            print('Bad JSON', txt[:200])
            break
        training = js.get('training')
        prog = js.get('progress', {})
        print(f'POLL {i:02d} training={training} progress={prog.get("done")}/{prog.get("total")} items={len(js.get("items", []))}')
        if not training:
            break
        time.sleep(1)
    else:
        print('Training did not complete in allotted time')
        sys.exit(3)

    print('\n--- FINAL LIST (truncated) ---')
    sc, txt = get('/api/stock/list')
    print(sc)
    print(txt[:1200])
    try:
        final = json.loads(txt)
        items = final.get('items', [])
        if not items:
            print('ERROR: No items returned in final list')
            sys.exit(4)
        itm = items[0]
        if itm.get('pred_high') is None or itm.get('pred_low') is None:
            print('WARNING: Model predictions missing')
        if itm.get('source') != 'live':
            print('ERROR: Final item source not live')
            sys.exit(5)
    except Exception as e:
        print('ERROR parsing final list:', e)
        sys.exit(6)

    print('\n--- REMOVE (purge) ---')
    print(post('/api/stock/remove', {'symbol': SYMBOL}))

    print('\n--- LIST AFTER REMOVE ---')
    print(get('/api/stock/list'))

    print('\nDone.')

if __name__ == '__main__':
    main()
