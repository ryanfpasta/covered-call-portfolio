// Yahoo Finance requests for the dashboard page (desktop app v1.0.5+).
//
// The page can't call Yahoo itself: Yahoo doesn't allow requests from other sites (no CORS headers).
// So the page asks the app: window.ccpDesktop.yahoo(path) -> Promise<string> (the JSON text).
// Used for delayed intraday quotes (spark), price history and dividends (chart), and ticker search.
//
// Only GET requests to these Yahoo paths are allowed, nothing else:
//   /v8/finance/chart/<SYMBOL>?...   /v8/finance/spark?...   /v7/finance/spark?...
//   /v7/finance/quote?...            /v1/finance/search?...
// query1.finance.yahoo.com is tried first, then query2. /v7/finance/quote needs a "crumb" and Yahoo's
// cookie; the app gets both once and keeps them in memory.
'use strict';

const HOSTS = ['https://query1.finance.yahoo.com', 'https://query2.finance.yahoo.com'];
const ALLOWED = [
  /^\/v8\/finance\/chart\/[A-Za-z0-9.\-=^%]{1,40}(\?[^#\s]*)?$/,
  /^\/v8\/finance\/spark\?[^#\s]*$/,
  /^\/v7\/finance\/spark\?[^#\s]*$/,
  /^\/v7\/finance\/quote\?[^#\s]*$/,
  /^\/v1\/finance\/search\?[^#\s]*$/,
];
const MAX_BYTES = 8 * 1024 * 1024;

function allowed(path) {
  return typeof path === 'string' && path.length <= 4000 && ALLOWED.some(re => re.test(path));
}

// fetchImpl(url, {headers}) -> Response-like {ok, status, text(), headers.get()}
function makeYahoo(fetchImpl, userAgent) {
  let crumb = null, cookie = '';

  async function get(url, ms, extra) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), ms);
    try {
      return await fetchImpl(url, { signal: ctl.signal, cache: 'no-store', redirect: 'follow', credentials: 'include',
        headers: Object.assign({ 'User-Agent': userAgent, Accept: 'application/json,text/plain,*/*' }, cookie ? { Cookie: cookie } : {}, extra || {}) });
    } finally { clearTimeout(t); }
  }

  async function getCrumb() {
    if (crumb) return crumb;
    try {
      const r = await get('https://fc.yahoo.com/', 8000);
      const sc = r.headers && r.headers.get && r.headers.get('set-cookie');
      if (sc) cookie = sc.split(/,(?=\s*[A-Za-z0-9_]+=)/).map(c => c.split(';')[0].trim()).filter(Boolean).join('; ');
    } catch (e) { /* fc.yahoo.com answers 404 but sets the cookie; errors are fine */ }
    const r = await get(HOSTS[0] + '/v1/test/getcrumb', 8000);
    const text = (await r.text()).trim();
    if (!r.ok || !text || text.length > 40 || /[<{\s]/.test(text)) throw new Error('no crumb');
    crumb = text;
    return crumb;
  }

  return async function yahoo(path) {
    if (!allowed(path)) throw new Error('path not allowed');
    let p = path;
    const needsCrumb = p.startsWith('/v7/finance/quote');
    if (needsCrumb) p += (p.includes('?') ? '&' : '?') + 'crumb=' + encodeURIComponent(await getCrumb());
    let lastErr = null;
    for (const host of HOSTS) {
      try {
        const r = await get(host + p, 12000);
        if (r.status === 401 && needsCrumb) { crumb = null; cookie = ''; throw new Error('HTTP 401'); }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const text = await r.text();
        if (text.length > MAX_BYTES) throw new Error('response too large');
        return text;
      } catch (e) { lastErr = e; }
    }
    throw lastErr || new Error('Yahoo did not answer');
  };
}

module.exports = { makeYahoo, allowed };
