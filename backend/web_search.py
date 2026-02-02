import asyncio
import html
import re
import urllib.parse
from typing import List, Tuple

import httpx


DUCK_HTML = "https://html.duckduckgo.com/html/"


async def _fetch(url: str, *, timeout: float = 10.0) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
        }) as cli:
            r = await cli.get(url)
            if 200 <= r.status_code < 300:
                return r.text
    except Exception:
        return None
    return None


def _extract_ddg_results(html_text: str, limit: int = 6) -> List[Tuple[str, str]]:
    """Extract (title, url) pairs from DuckDuckGo HTML results page.
    We look for anchors with class result__a, then decode the uddg param when present.
    """
    out: List[Tuple[str, str]] = []
    # Very lenient matching to avoid fragile DOM parsing
    for m in re.finditer(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html_text, re.IGNORECASE | re.DOTALL):
        href = html.unescape(m.group(1))
        title = re.sub(r"<[^>]+>", " ", m.group(2))
        title = re.sub(r"\s+", " ", title).strip()
        # Decode /l/?uddg= links
        url = href
        q = urllib.parse.urlparse(href).query
        params = urllib.parse.parse_qs(q)
        if 'uddg' in params:
            try:
                url = urllib.parse.unquote(params['uddg'][0])
            except Exception:
                pass
        # Basic filtering of non-http(s)
        if not url.lower().startswith(('http://', 'https://')):
            continue
        out.append((title or url, url))
        if len(out) >= limit:
            break
    return out


async def search_sources(query: str, top_n: int = 6) -> List[dict]:
    """Return a list of source dicts: {title, url} using DuckDuckGo HTML results.
    Fallback to empty list when network fails.
    """
    q = urllib.parse.quote_plus(query)
    url = f"{DUCK_HTML}?q={q}&ia=web"
    html_text = await _fetch(url)
    if not html_text:
        return []
    pairs = _extract_ddg_results(html_text, limit=top_n)
    # Deduplicate by URL
    seen = set()
    out = []
    for title, link in pairs:
        if link in seen:
            continue
        seen.add(link)
        out.append({"title": title, "url": link})
    return out
