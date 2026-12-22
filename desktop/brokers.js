// Read-only broker connections: Questrade (the personal token its API Centre issues) and Interactive Brokers
// (a Flex Web Service token, which can only fetch reports you have defined: it cannot trade).
//
// - The token never reaches the dashboard page (which is downloaded from the website) or My Portfolios.json
//   (which may be synced). It is typed into the app's own connect window and kept in brokers.json in the
//   app's data folder, encrypted for this Windows user.
// - Questrade tokens work once: every exchange returns a replacement, saved before anything else happens,
//   and calls are queued so the same token is never sent twice.
// - Only GET requests are made to the account server: accounts, positions, symbol names and account activity
//   (dividends and trades). No orders.
'use strict';
const LOGIN = 'https://login.questrade.com/oauth2/token';
const FLEX = 'https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService';
const API_HOST = /^https:\/\/[a-z0-9-]+(\.[a-z0-9-]+)*\.questrade\.com\/?$/i;

function fail(code, message) { const e = new Error(message); e.code = code; return e; }

// a Questrade account activity as 'div' (dividend), 'buy' or 'sell'; anything else (deposits, fees, FX) is ignored
function activityKind(x) {
  const type = String(x.type || '').toLowerCase(), action = String(x.action || '').toLowerCase();
  if (type === 'dividends' || /^div/.test(action)) return Number(x.netAmount) > 0 ? 'div' : null;
  if (type === 'trades' && /^buy/.test(action)) return 'buy';
  if (type === 'trades' && /^sell/.test(action)) return 'sell';
  return null;
}

/* ---------------- reading Interactive Brokers' XML report ---------------- */
const unxml = s => String(s).replace(/&(#x?[0-9a-f]+|amp|lt|gt|quot|apos);/gi, (m, e) => e[0] === '#'
  ? String.fromCodePoint(parseInt(e.slice(e[1] === 'x' ? 2 : 1), e[1] === 'x' ? 16 : 10))
  : { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" }[e.toLowerCase()]);
const tagText = (xml, tag) => { const m = new RegExp(`<${tag}>([^<]*)</${tag}>`).exec(xml); return m ? unxml(m[1]).trim() : ''; };
const attrs = s => { const o = {}; for (const m of s.matchAll(/([A-Za-z]+)="([^"]*)"/g)) o[m[1]] = unxml(m[2]); return o; };

const CANADIAN = /^(TSE|TSX|VENTURE|TSXV|AEQLIT|NEO|NEOE|PURE|CSE|CNSX|OMEGA|CHIXCA)$/i;
const AMERICAN = /^(NYSE|NASDAQ|ARCA|AMEX|BATS|IEX|PINK|OTC|CBOE)/i;
const KINDS = { OPT: 'Option', FOP: 'Option', WAR: 'Warrant', BOND: 'Bond', BILL: 'Bond', FUT: 'Future' };

// an IBKR position as the dashboard expects it: Canadian listings carry .TO (the dashboard strips it, so a
// US-dollar unit on a Canadian exchange isn't mistaken for a US stock), US listings are bare
function ibkrPosition(a) {
  let symbol = String(a.symbol || '').trim().replace(/ +/g, '.');
  const currency = String(a.currency || ''), exchange = String(a.listingExchange || '');
  const stock = !KINDS[a.assetCategory];
  if (stock) {
    if (CANADIAN.test(exchange) || (currency === 'CAD' && !AMERICAN.test(exchange))) symbol = symbol.replace(/\.(TO|VN|V|CN|NE)$/i, '') + '.TO';
    else if (currency !== 'USD') symbol = `${symbol} (${currency || '?'})`;   // other markets aren't covered: listed as left out
  }
  return { symbol, name: String(a.description || ''), type: KINDS[a.assetCategory] || 'Stock', currency, exchange,
           quantity: Number(a.position), price: Number(a.markPrice) || null, avgCost: Number(a.costBasisPrice) || null };
}

function ibkrAccounts(xml) {
  if (!/<FlexQueryResponse[\s>]/.test(xml)) throw fail('format', 'Interactive Brokers’ reply wasn’t understood. Check that your Flex Query’s format is XML.');
  if (!/<OpenPositions[\s/>]/.test(xml)) throw fail('format', 'Your Flex Query has no Open Positions section. Edit the query, add Open Positions and tick its fields, and try again.');
  const rows = [...xml.matchAll(/<OpenPosition\s([^>]*?)\/?>/g)].map(m => attrs(m[1]));
  if (rows.some(a => !a.symbol || a.position === undefined))
    throw fail('format', 'Your Flex Query is missing fields. In its Open Positions section, tick Symbol and Quantity (and the other fields), save, and try again.');
  // with Summary and Lot both ticked, each holding appears twice: keep the summary rows where there are any
  const summed = new Set(rows.filter(a => a.levelOfDetail === 'SUMMARY').map(a => a.accountId || ''));
  const accounts = new Map();
  for (const a of rows) {
    const id = a.accountId || '';
    if (summed.has(id) && a.levelOfDetail !== 'SUMMARY') continue;
    if (a.assetCategory === 'CASH' || !Number(a.position)) continue;
    if (!accounts.has(id)) accounts.set(id, { last4: id.slice(-4) || 'IBKR', type: 'Account', positions: [] });
    accounts.get(id).positions.push(ibkrPosition(a));
  }
  return [...accounts.values()];
}

// deps: fetch, read() -> object, write(object), crypt {available(), encrypt(text) -> string, decrypt(string) -> text}, now(), sleep(ms)
function makeBrokers({ fetch, read, write, crypt, now = Date.now, sleep = ms => new Promise(r => setTimeout(r, ms)) }) {
  let queue = Promise.resolve();
  const inTurn = fn => { const run = queue.then(fn, fn); queue = run.catch(() => {}); return run; };

  function session() {
    const q = read().questrade;
    if (!q || !q.data) return null;
    try { return { ...JSON.parse(crypt.decrypt(q.data)), savedAt: q.savedAt }; } catch (e) { return null; }
  }
  function keep(s) {
    const all = read();
    all.questrade = { data: crypt.encrypt(JSON.stringify(s)), savedAt: now() };
    write(all);
  }
  function forget() { const all = read(); delete all.questrade; write(all); }

  async function exchange(token) {
    let r;
    try {
      r = await fetch(`${LOGIN}?grant_type=refresh_token&refresh_token=${encodeURIComponent(token)}`, { method: 'POST' });
    } catch (e) { throw fail('offline', 'Questrade couldn’t be reached. Check your internet connection and try again.'); }
    if (r.status === 400 || r.status === 401) throw fail('expired', 'Questrade didn’t accept that token. Tokens work once and expire, so generate a new one.');
    if (!r.ok) throw fail('server', `Questrade returned an error (${r.status}). Try again later.`);
    const j = await r.json();
    if (!j || !j.access_token || !j.refresh_token || !API_HOST.test(j.api_server || '')) throw fail('server', 'Questrade’s reply wasn’t understood.');
    const s = { refresh: j.refresh_token, access: j.access_token, api: j.api_server.replace(/\/$/, ''),
                expires: now() + (Number(j.expires_in) || 0) * 1000 };
    keep(s);
    return s;
  }

  async function fresh(force) {
    const s = session();
    if (!s) throw fail('none', 'Questrade isn’t connected on this computer.');
    if (!force && s.expires - 60000 > now()) return s;
    try { return await exchange(s.refresh); }
    catch (e) { if (e.code === 'expired') forget(); throw e; }
  }

  async function get(path) {
    let s = await fresh(false);
    const call = async () => {
      try { return await fetch(s.api + path, { headers: { Authorization: `Bearer ${s.access}` } }); }
      catch (e) { throw fail('offline', 'Questrade couldn’t be reached. Check your internet connection and try again.'); }
    };
    let r = await call();
    if (r.status === 401) { s = await fresh(true); r = await call(); }
    if (r.status === 403) throw fail('scope', 'This token isn’t allowed to read that. In Questrade’s API Centre, allow your app to read account and market data.');
    if (r.status === 429) throw fail('busy', 'Questrade asked us to slow down. Try again in a minute.');
    if (!r.ok) throw fail('server', `Questrade returned an error (${r.status}). Try again later.`);
    return r.json();
  }

  /* ---------------- Interactive Brokers ---------------- */
  function ibkrSaved() {
    const q = read().ibkr;
    if (!q || !q.data) return null;
    try { return { ...JSON.parse(crypt.decrypt(q.data)), savedAt: q.savedAt }; } catch (e) { return null; }
  }
  function ibkrForget() { const all = read(); delete all.ibkr; write(all); }

  async function flex(path, token, q) {
    let r;
    try { r = await fetch(`${FLEX}/${path}?t=${encodeURIComponent(token)}&q=${encodeURIComponent(q)}&v=3`, { headers: { 'User-Agent': 'CoveredCallPortfolio' } }); }
    catch (e) { throw fail('offline', 'Interactive Brokers couldn’t be reached. Check your internet connection and try again.'); }
    if (!r.ok) throw fail('server', `Interactive Brokers returned an error (${r.status}). Try again later.`);
    return r.text();
  }
  function ibkrRefused(xml) {
    const code = tagText(xml, 'ErrorCode'), said = tagText(xml, 'ErrorMessage');
    if (code === '1012') return fail('expired', 'That token has expired. Generate a new one in Client Portal.');
    if (code === '1015') return fail('expired', 'Interactive Brokers didn’t accept that token. Copy it again from Client Portal.');
    if (code === '1013') return fail('scope', 'That token is limited to a different internet address. Generate one without an IP restriction.');
    if (code === '1014') return fail('query', 'Interactive Brokers doesn’t recognise that Query ID. Check the number beside your Flex Query.');
    if (code === '1018') return fail('busy', 'Interactive Brokers asked us to slow down. Try again in a few minutes.');
    if (code === '1019') return fail('busy', 'Interactive Brokers is still preparing the report. Try again in a minute.');
    return fail('server', said ? `Interactive Brokers said: ${said.slice(0, 200)}` : 'Interactive Brokers’ reply wasn’t understood.');
  }
  async function ibkrReport(token, query) {
    const first = await flex('SendRequest', token, query);
    const ref = tagText(first, 'ReferenceCode');
    if (tagText(first, 'Status') !== 'Success' || !/^\d+$/.test(ref)) throw ibkrRefused(first);
    let xml = '';
    for (let i = 0; i < 8; i++) {                 // the report takes a few seconds to prepare
      await sleep(i ? 5000 : 2000);
      xml = await flex('GetStatement', token, ref);
      if (/<FlexQueryResponse[\s>]/.test(xml) || !['1019', '1003', '1018'].includes(tagText(xml, 'ErrorCode'))) break;
    }
    if (!/<FlexQueryResponse[\s>]/.test(xml)) throw ibkrRefused(xml);
    return xml;
  }
  const connectIbkr = (token, query) => inTurn(async () => {
    token = String(token || '').trim(); query = String(query || '').trim();
    if (!/^\d{10,60}$/.test(token)) throw fail('format', 'That doesn’t look like a Flex token. It is a long number: copy all of it.');
    if (!/^\d{3,12}$/.test(query)) throw fail('format', 'The Query ID is the number shown beside your Flex Query.');
    if (!crypt.available()) throw fail('crypt', 'Windows couldn’t encrypt the token, so it wasn’t saved.');
    ibkrAccounts(await ibkrReport(token, query));       // saved only once it has worked
    const all = read();
    all.ibkr = { data: crypt.encrypt(JSON.stringify({ token, query })), savedAt: now() };
    write(all);
    return status();
  });
  const disconnectIbkr = () => inTurn(async () => { ibkrForget(); return status(); });
  const positionsIbkr = () => inTurn(async () => {
    const s = ibkrSaved();
    if (!s) throw fail('none', 'Interactive Brokers isn’t connected on this computer.');
    try { return { accounts: ibkrAccounts(await ibkrReport(s.token, s.query)) }; }
    catch (e) { if (e.code === 'expired') ibkrForget(); throw e; }
  });

  const status = () => {
    const state = s => ({ connected: !!s, since: s ? s.savedAt : null });
    return { questrade: state(session()), ibkr: state(ibkrSaved()) };
  };

  const connect = token => inTurn(async () => {
    token = String(token || '').trim();
    if (!/^[A-Za-z0-9_-]{16,200}$/.test(token)) throw fail('format', 'That doesn’t look like a Questrade token. Copy the whole token and paste it here.');
    if (!crypt.available()) throw fail('crypt', 'Windows couldn’t encrypt the token, so it wasn’t saved.');
    await exchange(token);
    return status();
  });

  const disconnect = () => inTurn(async () => { forget(); return status(); });

  // renew the token if it is getting old, so it doesn't lapse between visits
  const keepAlive = () => inTurn(async () => {
    const s = session();
    if (s && now() - s.savedAt > 6 * 3600e3) { try { await fresh(true); } catch (e) { /* shown when next used */ } }
  });

  // every account and its open positions; account numbers are cut to their last four digits
  const positions = () => inTurn(async () => {
    const accounts = (await get('/v1/accounts')).accounts || [];
    const out = [];
    for (const a of accounts) {
      const list = (await get(`/v1/accounts/${encodeURIComponent(a.number)}/positions`)).positions || [];
      out.push({ last4: String(a.number).slice(-4), type: String(a.type || 'Account'), positions: list.filter(p => p.openQuantity) });
    }
    const ids = [...new Set(out.flatMap(a => a.positions.map(p => p.symbolId)).filter(Number.isFinite))];
    const info = new Map();
    for (let i = 0; i < ids.length; i += 100) {
      const j = await get(`/v1/symbols?ids=${ids.slice(i, i + 100).join(',')}`);
      for (const s of j.symbols || []) info.set(s.symbolId, s);
    }
    return { accounts: out.map(a => ({ last4: a.last4, type: a.type, positions: a.positions.map(p => {
      const s = info.get(p.symbolId) || {};
      return { symbol: String(p.symbol || s.symbol || ''), name: String(s.description || ''), type: String(s.securityType || ''),
               currency: String(s.currency || ''), exchange: String(s.listingExchange || ''),
               quantity: Number(p.openQuantity), price: Number(p.currentPrice) || null, avgCost: Number(p.averageEntryPrice) || null };
    }) })) };
  });

  // dividends received and trades over the last `months`: the dashboard shows the real payouts for the past from these.
  // Questrade answers at most 31 days at a time, so this asks in 30-day blocks (same fixed offset, so no gap or overlap).
  const activities = months => inTurn(async () => {
    months = Math.min(Math.max(parseInt(months, 10) || 13, 1), 24);
    const accounts = (await get('/v1/accounts')).accounts || [];
    const DAY = 864e5, today = Math.floor(now() / DAY) * DAY;
    const iso = t => new Date(t).toISOString().slice(0, 10);
    const blocks = Math.ceil(months * 30.5 / 30);
    const out = [];
    for (const a of accounts) {
      const items = [];
      for (let k = 0; k < blocks; k++) {
        const last = today - k * 30 * DAY, first = last - 29 * DAY;
        const j = await get(`/v1/accounts/${encodeURIComponent(a.number)}/activities?startTime=${encodeURIComponent(iso(first) + 'T00:00:00-05:00')}&endTime=${encodeURIComponent(iso(last) + 'T23:59:59-05:00')}`);
        for (const x of j.activities || []) {
          const kind = activityKind(x); if (!kind) continue;
          const day = String((kind === 'div' ? x.transactionDate || x.tradeDate : x.tradeDate || x.transactionDate) || '').slice(0, 10);
          if (!/^\d{4}-\d\d-\d\d$/.test(day) || !x.symbol) continue;
          items.push({ date: day, kind, symbol: String(x.symbol), currency: String(x.currency || ''),
                       quantity: Math.abs(Number(x.quantity)) || 0, price: Number(x.price) || null, amount: Number(x.netAmount) || 0 });
        }
      }
      out.push({ last4: String(a.number).slice(-4), type: String(a.type || 'Account'), items });
    }
    return { accounts: out, from: iso(today - (blocks * 30 - 1) * DAY), to: iso(today) };
  });

  return { status, connect, disconnect, keepAlive, positions, activities, connectIbkr, disconnectIbkr, positionsIbkr };
}
module.exports = { makeBrokers };
