// The MAX tab: prices, charts and announcements from the MAX service on this PC.
//
// Rules for this file:
// - Text from the service is only ever written with textContent, never innerHTML.
// - The sign-in token lives in sessionStorage: it is gone when the browser tab closes.
// - Every price is shown with its source, its time and whether it is out of date.
// Shares $, cssVar, hexToRgba and kcThemeStyles with index.html, which loads first.
(function () {
  'use strict';
  const BASE = '/api/v1';
  const TOKEN = 'max-token';
  const PERIODS = {
    '1h': { type: 'hour', span: 1 },
    '1d': { type: 'day', span: 1 },
    '1w': { type: 'week', span: 1 },
    '1M': { type: 'month', span: 1 },
  };
  const PERIOD_LABELS = { '1h': 'HOURLY', '1d': 'DAILY', '1w': 'WEEKLY', '1M': 'MONTHLY' };
  const CLASSES = [
    ['crypto', 'CRYPTO'],
    ['forex', 'FOREX'],
    ['equity', 'SHARES'],
    ['index,etf', 'INDICES'],
    ['metal,commodity', 'METALS & OIL'],
  ];
  const root = $('max-root');
  let instruments = null;
  let assetClass = 'crypto';
  let query = '';
  let chart = null;
  let viewId = 0; // answers for a view the user has already left are ignored

  // ---------- helpers ----------
  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (k === 'class') node.className = v;
      else if (k === 'text') node.textContent = v;
      else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    node.append(...children.filter((c) => c != null));
    return node;
  }

  class ApiError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  async function call(path, body, method) {
    const headers = {};
    const token = sessionStorage.getItem(TOKEN);
    if (token) headers.Authorization = 'Bearer ' + token;
    if (body) headers['Content-Type'] = 'application/json';
    let res;
    try {
      res = await fetch(BASE + path, { method: method || (body ? 'POST' : 'GET'), headers, body: body && JSON.stringify(body) });
    } catch {
      throw new ApiError(0, 'MAX is not answering. Is it still running on this PC?');
    }
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, data?.error?.message || 'Something went wrong (' + res.status + ').');
    return data;
  }

  // A signed-out answer anywhere sends the user back to the sign-in form.
  function failed(e, show) {
    if (e.status === 401) {
      sessionStorage.removeItem(TOKEN);
      renderSignIn('Your session has ended. Sign in again.');
    } else show(e.message);
  }

  function newView(...nodes) {
    viewId++;
    if (chart) {
      klinecharts.dispose('max-chart');
      chart = null;
    }
    root.replaceChildren(...nodes.filter(Boolean)); // optional parts are left out
    return viewId;
  }

  const heading = (title, sub) => [el('h2', { class: 'max-title', text: title }), sub && el('p', { class: 'subhead', text: sub })];
  const when = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  const day = (iso) => new Date(iso).toLocaleDateString(undefined, { dateStyle: 'medium', timeZone: 'UTC' });

  // Keeps every digit the source gave (prices arrive as text) and only adds separators.
  function price(text) {
    if (text == null) return '—';
    const [whole, frac] = text.split('.');
    return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (frac ? '.' + frac.replace(/0+$/, '').padEnd(2, '0') : '');
  }

  // ---------- sign-in ----------
  function form(fields, button, submit, links, note) {
    const msg = el('p', { class: 'max-msg', role: 'status', text: note || '' });
    const go = el('button', { class: 'btn-pill', type: 'submit', text: button });
    const inputs = {};
    const rows = fields.map(([name, label, type, auto]) => {
      inputs[name] = el('input', { id: 'max-' + name, type, autocomplete: auto, required: '' });
      return el('div', { class: 'field' }, el('label', { for: 'max-' + name, text: label }), inputs[name]);
    });
    const node = el('form', { class: 'max-form' }, ...rows, msg, go);
    node.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      go.disabled = true;
      msg.textContent = '';
      try {
        const values = Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value]));
        const text = await submit(values);
        if (text) msg.textContent = text;
      } catch (e) {
        msg.textContent = e.message;
      }
      go.disabled = false;
    });
    const nav = (links || []).map(([text, fn]) => el('button', { class: 'btn-inline', type: 'button', text, onclick: () => fn() }));
    if (nav.length) node.append(el('div', { class: 'max-links' }, ...nav));
    return node;
  }

  const EMAIL = ['email', 'Email', 'email', 'username'];
  const local = ['127.0.0.1', 'localhost'].includes(location.hostname);
  const mailHint = local
    ? ' MAX runs on your PC, so unless you set up email it saves the message as a file in services/analytics/data/outbox. Open the newest file there and paste its link into the browser.'
    : '';

  function signedIn(answer) {
    sessionStorage.setItem(TOKEN, answer.token);
    renderMarkets();
  }

  function renderSignIn(note) {
    newView(
      ...heading('Sign in to MAX', 'Prices, charts and company news in one place.'),
      form(
        [EMAIL, ['password', 'Password', 'password', 'current-password']],
        'Sign in',
        async (v) => {
          const answer = await call('/auth/login', v);
          if (answer.status === 'mfa_required') renderMfa(answer.mfa_token);
          else signedIn(answer);
        },
        [['Create an account', renderRegister], ['Forgot password', renderForgot]],
        typeof note === 'string' ? note : '',
      ),
    );
  }

  function renderMfa(mfaToken) {
    newView(
      ...heading('Enter your code', 'Open your authenticator app and type the 6 digits.'),
      form(
        [['code', '6-digit code', 'text', 'one-time-code']],
        'Continue',
        async (v) => signedIn(await call('/auth/login/mfa', { mfa_token: mfaToken, code: v.code.trim() })),
        [['Back to sign in', renderSignIn]],
      ),
    );
  }

  function renderRegister() {
    newView(
      ...heading('Create your MAX account', 'It is stored on this PC only.'),
      form(
        [EMAIL, ['password', 'Password', 'password', 'new-password']],
        'Create account',
        async (v) => {
          await call('/auth/register', v);
          return 'Almost done: confirm your email address with the link we sent.' + mailHint;
        },
        [['Back to sign in', renderSignIn]],
      ),
    );
  }

  function renderForgot() {
    newView(
      ...heading('Reset your password'),
      form(
        [EMAIL],
        'Send reset link',
        async (v) => {
          await call('/auth/password/forgot', v);
          return 'If that address has an account, a reset link is on its way.' + mailHint;
        },
        [['Back to sign in', renderSignIn]],
      ),
    );
  }

  function renderReset(token) {
    newView(
      ...heading('Choose a new password'),
      form([['password', 'New password', 'password', 'new-password']], 'Save password', async (v) => {
        await call('/auth/password/reset', { token, new_password: v.password });
        renderSignIn('Password changed. Sign in with the new one.');
      }),
    );
  }

  // ---------- markets ----------
  async function renderMarkets() {
    const list = el('div', { class: 'max-list' });
    const news = el('div', { class: 'max-list' });
    const search = el('input', { placeholder: 'Search Bitcoin, EUR/USD, gold, a company...', autocomplete: 'off', 'aria-label': 'Search' });
    search.value = query;
    search.addEventListener('input', () => {
      query = search.value;
      fillList(list);
    });
    const tabs = el('div', { class: 'tpick-toggle max-tabs' });
    for (const [key, label] of CLASSES) {
      const b = el('button', { class: 'tpick-opt', type: 'button', text: label });
      b.classList.toggle('on', key === assetClass);
      b.addEventListener('click', () => {
        assetClass = key;
        query = search.value = '';
        for (const o of tabs.children) o.classList.toggle('on', o === b);
        fillList(list);
      });
      tabs.append(b);
    }
    const id = newView(
      ...heading('Markets'),
      el(
        'div',
        { class: 'max-links' },
        el('button', { class: 'btn-pill', type: 'button', text: 'Ask MAX', onclick: () => renderChat() }),
        el('button', { class: 'btn-inline', type: 'button', text: 'My journal', onclick: renderJournal }),
      ),
      el('div', { class: 'cmd-search' }, search),
      tabs,
      list,
      el('div', { class: 'kicker max-gap', text: 'MSX announcements' }),
      news,
      el(
        'div',
        { class: 'footer-line' },
        el('span', { text: 'Trading signals are not built yet' }),
        el('button', { class: 'text-btn', type: 'button', text: 'Sign out', onclick: signOut }),
      ),
    );
    list.append(el('p', { class: 'mut', text: 'Loading…' }));
    try {
      instruments = await call('/market/instruments');
      if (id !== viewId) return;
      fillList(list);
      const items = await call('/market/announcements?limit=15');
      if (id === viewId) fillNews(news, items);
    } catch (e) {
      if (id === viewId) failed(e, (m) => list.replaceChildren(el('p', { class: 'mut', text: m })));
    }
  }

  function fillList(list) {
    if (!instruments) return;
    const q = query.trim().toLowerCase();
    const classes = assetClass.split(',');
    const rows = instruments.filter((i) =>
      q ? (i.symbol + ' ' + i.name).toLowerCase().includes(q) : classes.includes(i.asset_class) || (i.asset_class === 'simulated' && assetClass === 'crypto')
    );
    const label = (i) => (i.source_problem ? 'NO PRICES YET' : i.market_open ? 'OPEN' : 'CLOSED');
    list.replaceChildren(
      ...rows.map((i) =>
        el(
          'button',
          { class: 'max-row', type: 'button', onclick: () => renderInstrument(i) },
          el('span', { class: 'main' }, el('b', { text: i.name }), el('span', { class: 'mut', text: i.symbol })),
          el('span', { class: 'max-tag', text: label(i) }),
        )
      ),
    );
    if (!rows.length) list.append(el('p', { class: 'mut', text: 'Nothing matches that search.' }));
  }

  function fillNews(box, items) {
    box.replaceChildren(
      ...items.map((a) => {
        // only links to the exchange itself are made clickable
        const safe = a.link.startsWith('https://www.msx.om/');
        const title = safe
          ? el('a', { href: a.link, target: '_blank', rel: 'noopener noreferrer', text: a.title })
          : el('span', { text: a.title });
        const about = [day(a.published_at), a.symbol, a.kind.replace(/_/g, ' ')].filter(Boolean).join(' · ');
        return el('div', { class: 'max-news' }, title, el('span', { class: 'mut', text: about }));
      }),
    );
    if (!items.length) box.append(el('p', { class: 'mut', text: 'No announcements downloaded yet.' }));
  }

  // ---------- one instrument ----------
  async function renderInstrument(i) {
    window.scrollTo(0, 0);
    const value = el('div', { class: 'hero-value max-price', text: '…' });
    const facts = el('p', { class: 'mut', text: 'Getting the price…' });
    const warnings = el('div');
    const chartBox = el('div', { id: 'max-chart' });
    const note = el('p', { class: 'mut' });
    const study = el('div');
    const tabs = el('div', { class: 'tpick-toggle max-tabs' });
    const intraday = !['ecb', 'msx'].includes(i.source);
    const id = newView(
      el('button', { class: 'btn-inline', type: 'button', text: '← All markets', onclick: renderMarkets }),
      el('div', { class: 'kicker max-gap', text: i.symbol }),
      el('h2', { class: 'max-title', text: i.name }),
      el('div', { class: 'hero-row' }, value, el('div', { class: 'hero-meta', text: i.currency })),
      facts,
      el('button', {
        class: 'btn-inline max-ask',
        type: 'button',
        text: 'Ask MAX about this',
        onclick: () => renderChat(null, 'Explain the current situation of ' + i.name + ' (' + i.symbol + ') in simple words.'),
      }),
      warnings,
      tabs,
      chartBox,
      note,
      study,
      i.note && el('p', { class: 'mut', text: i.note }),
    );
    const warn = (list) => {
      const shown = new Set([...warnings.children].map((w) => w.textContent));
      for (const w of list) if (!shown.has(w)) warnings.append(el('p', { class: 'max-warn', text: w }));
    };
    const select = (tf) => {
      for (const b of tabs.children) b.classList.toggle('on', b.dataset.tf === tf);
      drawChart(id, i, tf, note, warn);
      drawAnalysis(id, i, tf, study);
    };
    for (const tf of Object.keys(PERIODS)) {
      if (tf === '1h' && !intraday) continue;
      tabs.append(el('button', { class: 'tpick-opt', type: 'button', 'data-tf': tf, text: PERIOD_LABELS[tf], onclick: () => select(tf) }));
    }
    try {
      const p = await call('/market/price?symbol=' + encodeURIComponent(i.symbol));
      if (id !== viewId) return;
      value.textContent = price(p.price);
      const kind = { delayed: 'Delayed price', historical: 'Past price', simulated: 'SIMULATED, not a real price' }[p.data_class];
      facts.textContent = p.price
        ? [kind, when(p.price_at), 'source: ' + p.source, p.bid && 'bid ' + price(p.bid) + ' / ask ' + price(p.ask)].filter(Boolean).join(' · ')
        : 'No price available.';
      warn(p.warnings);
      if (p.price) select('1d');
      else {
        tabs.remove();
        chartBox.remove();
      }
    } catch (e) {
      if (id === viewId) {
        failed(e, (m) => {
          value.textContent = '—';
          facts.textContent = m;
        });
      }
    }
  }

  async function drawChart(id, i, tf, note, warn) {
    note.textContent = 'Loading chart…';
    let data;
    try {
      data = await call('/market/candles?limit=500&symbol=' + encodeURIComponent(i.symbol) + '&timeframe=' + tf);
    } catch (e) {
      if (id === viewId) failed(e, (m) => (note.textContent = m));
      return;
    }
    const chosen = root.querySelector('.max-tabs .on');
    if (id !== viewId || chosen?.dataset.tf !== tf) return; // the user has moved on
    if (typeof klinecharts === 'undefined') {
      note.textContent = 'The chart library did not load. Check your internet connection.';
      return;
    }
    let before = null;
    let noOpen = false;
    const bars = data.candles.map((c) => {
      const close = Number(c.close);
      if (c.open == null) noOpen = true;
      const open = c.open != null ? Number(c.open) : before ?? close;
      before = close;
      return {
        timestamp: Date.parse(c.ts),
        open,
        high: Math.max(Number(c.high), open),
        low: Math.min(Number(c.low), open),
        close,
        volume: c.volume == null ? undefined : Number(c.volume),
      };
    });
    const flat = bars.every((b) => b.high === b.low); // one rate per day: candles would be invisible
    if (!chart) chart = klinecharts.init('max-chart');
    chart.setStyles(styles(flat));
    const decimals = (i.tick_size.split('.')[1] || '').length;
    chart.setSymbol({ ticker: i.symbol, pricePrecision: decimals, volumePrecision: 2 });
    chart.setPeriod(PERIODS[tf]);
    chart.setDataLoader({ getBars: (p) => p.callback(p.type === 'init' ? bars : [], false) });
    chart.resetData();
    chart.flat = flat;
    warn(data.warnings);
    note.textContent = bars.length
      ? bars.length + ' bars, ' + day(data.candles[0].ts) + ' to ' + day(data.candles.at(-1).ts) + '. Only finished bars are shown.' +
        (noOpen ? ' The exchange gives no opening price, so colours compare with the previous close.' : '')
      : 'No finished bars stored for this period yet.';
  }

  // Numbers computed by the service. Nothing is calculated here.
  async function drawAnalysis(id, i, tf, box) {
    const title = el('div', { class: 'kicker max-gap', text: 'Analysis, ' + PERIOD_LABELS[tf].toLowerCase() + ' bars' });
    const say = (text) => box.replaceChildren(title, el('p', { class: 'mut', text }));
    say('Calculating…');
    const current = () => id === viewId && root.querySelector('.max-tabs .on')?.dataset.tf === tf;
    let a;
    try {
      a = await call('/market/analysis?symbol=' + encodeURIComponent(i.symbol) + '&timeframe=' + tf);
    } catch (e) {
      if (current()) failed(e, say);
      return;
    }
    if (!current()) return;
    if (!a.ok) return say('Not enough data: ' + a.reason + '.');
    const n = (v) => (v == null ? '—' : price(String(v)));
    const fact = (name, value, hint) =>
      el('div', { class: 'max-fact' }, el('span', { class: 'mut', text: name }), el('b', { text: value }), hint && el('span', { class: 'mut', text: hint }));
    const levels = (list) => (list.length ? list.map((l) => n(l.price) + ' (' + l.distance_pct + '%)').join(', ') : 'none found');
    const points = (name, list) =>
      el('div', {}, el('b', { text: name }), el('ul', { class: 'max-points' }, ...(list.length ? list : ['Nothing in the data']).map((t) => el('li', { text: t }))));
    const rsi = a.rsi_14;
    const rsiHint = rsi == null ? '' : rsi >= 70 ? 'risen fast (70 or more)' : rsi <= 30 ? 'fallen fast (30 or less)' : 'in the normal range';
    box.replaceChildren(
      title,
      el('p', { class: 'mut', text: 'Up to the bar that closed ' + when(a.last_bar_closed_at) + '. It describes past prices; it is not a forecast or advice.' }),
      ...a.warnings.map((w) => el('p', { class: 'max-warn', text: w })),
      el(
        'div',
        { class: 'max-facts' },
        fact('Trend', a.trend.direction, a.trend.reasons.join('; ')),
        fact('RSI (speed of recent moves)', rsi == null ? '—' : String(rsi), rsiHint),
        fact('50-bar average', n(a.averages.sma_50), '200-bar: ' + n(a.averages.sma_200)),
        fact('Typical move per bar', a.atr_14.pct_of_price + '%', n(a.atr_14.value) + ' ' + a.currency),
        fact('Support below', levels(a.support), 'prices where falls stopped before'),
        fact('Resistance above', levels(a.resistance), 'prices where rises stopped before'),
      ),
      el('div', { class: 'max-cases' }, points('Points to a rise', a.points_up), points('Points to a fall', a.points_down)),
      a.limits.length ? el('p', { class: 'mut', text: 'Limits: ' + a.limits.join('; ') + '.' }) : '',
    );
  }

  function styles(flat) {
    const s = kcThemeStyles();
    if (flat) s.candle.type = 'area';
    return s;
  }

  // ---------- assistant ----------
  // Shows the model's text: paragraphs, "- " bullets and **bold**. Everything else stays plain text.
  function rich(text) {
    const inline = (s) => s.split(/\*\*(.+?)\*\*/g).map((part, k) => (k % 2 ? el('b', { text: part }) : part));
    const out = el('div', { class: 'max-text', dir: 'auto' });
    let list = null;
    for (const line of text.split('\n')) {
      const bullet = line.match(/^\s*[-*•]\s+(.*)/);
      if (bullet) {
        if (!list) out.append((list = el('ul', { class: 'max-points' })));
        list.append(el('li', {}, ...inline(bullet[1])));
      } else {
        list = null;
        if (line.trim()) out.append(el('p', {}, ...inline(line.replace(/^#+\s*/, ''))));
      }
    }
    return out;
  }

  // What a lookup was based on, in one line
  function evidenceLine(e) {
    const d = e.data;
    const at = d.price_at || d.last_bar_closed_at || d.summary?.last_bar;
    const bits = [d.source && 'source: ' + d.source, at && 'data from ' + when(at), d.status === 'stale' && 'OUT OF DATE', d.result && '= ' + d.result];
    return el('li', {}, el('b', { text: e.id + ' ' }), [e.title, ...bits.filter(Boolean)].join(' · '));
  }

  function answerNode(m, question) {
    const box = el('div', { class: 'max-answer' });
    if (m.status === 'failed') {
      box.append(el('p', { class: 'max-warn', text: m.text }));
      return box;
    }
    box.append(rich(m.text));
    const c = m.check;
    if (c.unverified?.length) {
      box.append(el('p', { class: 'max-warn', text: 'Not found in the data, so don\'t rely on: ' + c.unverified.join(', ') }));
    }
    if (c.bad_references?.length) {
      box.append(el('p', { class: 'max-warn', text: 'This answer names sources that don\'t exist: ' + c.bad_references.join(', ') }));
    }
    const stale = m.evidence.some((e) => e.data.status === 'stale');
    if (stale) box.append(el('p', { class: 'max-warn', text: 'Some of the prices behind this answer are out of date.' }));
    if (m.evidence.length) {
      const checked = c.numbers && !c.unverified.length ? ' · its numbers were found in the data' : '';
      box.append(
        el('details', { class: 'max-sources' }, el('summary', { text: 'Based on ' + m.evidence.length + ' lookup(s)' + checked }), el('ul', { class: 'max-points' }, ...m.evidence.map(evidenceLine))),
      );
    }
    const save = el('button', { class: 'btn-inline', type: 'button', text: 'Save to journal' });
    save.addEventListener('click', async () => {
      save.disabled = true;
      try {
        const symbols = new Set(m.evidence.map((e) => e.data.symbol).filter(Boolean));
        await call('/journal', {
          title: question.trim().slice(0, 120) || 'Answer from MAX',
          body: m.text.slice(0, 10000),
          symbol: symbols.size === 1 ? [...symbols][0] : null,
          message_id: m.id,
        });
        save.textContent = 'Saved';
      } catch (e) {
        save.disabled = false;
        failed(e, (t) => (save.textContent = t));
      }
    });
    box.append(save);
    return box;
  }

  async function renderChat(conversationId, draft) {
    window.scrollTo(0, 0);
    let conversation = conversationId || null;
    const thread = el('div');
    const past = el('div', { class: 'max-list' });
    const info = el('p', { class: 'mut', text: 'Checking the assistant…' });
    const input = el('textarea', { rows: '3', maxlength: '2000', placeholder: 'For example: how is Bitcoin doing this week?', 'aria-label': 'Your question', dir: 'auto' });
    input.value = draft || '';
    const send = el('button', { class: 'btn-pill', type: 'submit', text: 'Ask' });
    send.disabled = true;
    const ask = el('form', { class: 'max-chat' }, input, send);
    const id = newView(
      el('button', { class: 'btn-inline', type: 'button', text: '← All markets', onclick: renderMarkets }),
      el('h2', { class: 'max-title max-gap', text: 'Ask MAX' }),
      info,
      thread,
      ask,
      el('p', {
        class: 'mut',
        text: 'Your question, this conversation and the data MAX looks up for it are sent to Anthropic, the AI company. That can include your watchlist and journal. MAX can be wrong. It explains; it does not give financial advice.',
      }),
      el('div', { class: 'kicker max-gap', text: 'Earlier conversations' }),
      past,
    );
    const addQuestion = (text) => thread.append(el('p', { class: 'max-question', dir: 'auto', text }));
    const left = (n) => (info.textContent = n + ' question(s) left today.');
    let remaining = 0;

    ask.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const question = input.value.trim();
      if (!question || send.disabled) return;
      send.disabled = true;
      addQuestion(question);
      const waiting = el('p', { class: 'mut', role: 'status', text: 'Looking things up. This can take a minute…' });
      thread.append(waiting);
      input.value = '';
      try {
        const r = await call('/assistant/ask', { question, conversation_id: conversation });
        if (id !== viewId) return;
        conversation = r.conversation_id;
        waiting.replaceWith(answerNode(r.answer, question));
        left((remaining = Math.max(0, remaining - 1)));
        loadPast();
      } catch (e) {
        if (id !== viewId) return;
        failed(e, (m) => {
          waiting.replaceWith(el('p', { class: 'max-warn', text: m }));
          input.value = question;
        });
      }
      send.disabled = false;
    });
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
        ev.preventDefault();
        ask.requestSubmit();
      }
    });

    async function loadPast() {
      const items = await call('/assistant/conversations');
      if (id !== viewId) return;
      past.replaceChildren(
        ...items.map((c) => {
          const remove = el('button', { class: 'text-btn', type: 'button', text: 'Delete' });
          remove.addEventListener('click', async () => {
            if (!confirm('Delete this conversation?')) return;
            try {
              await call('/assistant/conversations/' + c.id, null, 'DELETE');
              if (c.id === conversation) renderChat();
              else await loadPast();
            } catch (e) {
              failed(e, (m) => (remove.textContent = m));
            }
          });
          return el(
            'div',
            { class: 'max-row' },
            el('button', { class: 'main max-open', type: 'button', onclick: () => renderChat(c.id) }, el('b', { text: c.title }), el('span', { class: 'mut', text: when(c.updated_at) })),
            remove,
          );
        }),
      );
      if (!items.length) past.append(el('p', { class: 'mut', text: 'None yet.' }));
    }

    try {
      const status = await call('/assistant/status');
      if (id !== viewId) return;
      remaining = status.questions_left_today;
      if (status.available) {
        left(remaining);
        send.disabled = false;
      } else {
        info.className = 'max-warn';
        info.textContent = 'The assistant is not switched on yet: it ' + status.problem + '. Add the key to services/analytics/.env and restart MAX.';
      }
      if (conversation) {
        const c = await call('/assistant/conversations/' + conversation);
        if (id !== viewId) return;
        let question = '';
        for (const m of c.messages) {
          if (m.role === 'user') addQuestion((question = m.text));
          else thread.append(answerNode(m, question));
        }
      }
      await loadPast();
    } catch (e) {
      if (id === viewId) failed(e, (m) => (info.textContent = m));
    }
  }

  // ---------- journal ----------
  async function renderJournal() {
    window.scrollTo(0, 0);
    const list = el('div', { class: 'max-list' });
    const title = el('input', { placeholder: 'Title', maxlength: '120', required: '', 'aria-label': 'Title', dir: 'auto' });
    const body = el('textarea', { rows: '4', maxlength: '10000', required: '', placeholder: 'What did you decide, and why? What would change your mind?', 'aria-label': 'Note', dir: 'auto' });
    const msg = el('p', { class: 'max-msg', role: 'status' });
    const add = el('form', { class: 'max-chat' }, title, body, msg, el('button', { class: 'btn-pill', type: 'submit', text: 'Add note' }));
    const id = newView(
      el('button', { class: 'btn-inline', type: 'button', text: '← All markets', onclick: renderMarkets }),
      el('h2', { class: 'max-title max-gap', text: 'My journal' }),
      el('p', { class: 'mut', text: 'Your decisions and the answers you saved. Only your account can read it.' }),
      add,
      list,
    );
    async function load() {
      const items = await call('/journal');
      if (id !== viewId) return;
      list.replaceChildren(
        ...items.map((j) => {
          const remove = el('button', { class: 'text-btn', type: 'button', text: 'Delete' });
          remove.addEventListener('click', async () => {
            if (!confirm('Delete this note?')) return;
            try {
              await call('/journal/' + j.id, null, 'DELETE');
              await load();
            } catch (e) {
              failed(e, (m) => (remove.textContent = m));
            }
          });
          const about = [when(j.created_at), j.symbol, j.message_id && 'answer from MAX; its prices are from that time'].filter(Boolean).join(' · ');
          return el('div', { class: 'max-note' }, el('b', { text: j.title, dir: 'auto' }), el('span', { class: 'mut', text: about }), rich(j.body), remove);
        }),
      );
      if (!items.length) list.append(el('p', { class: 'mut', text: 'Nothing here yet.' }));
    }
    add.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      msg.textContent = '';
      try {
        await call('/journal', { title: title.value, body: body.value });
        title.value = body.value = '';
        await load();
      } catch (e) {
        failed(e, (m) => (msg.textContent = m));
      }
    });
    await load().catch((e) => id === viewId && failed(e, (m) => (msg.textContent = m)));
  }

  // ---------- start ----------
  async function signOut() {
    await call('/auth/logout', {}).catch(() => {}); // the token is dropped here either way
    sessionStorage.removeItem(TOKEN);
    renderSignIn();
  }

  let started = false;
  async function show() {
    if (started) return;
    newView(el('p', { class: 'mut', text: 'Connecting to MAX…' }));
    try {
      const health = await call('/health');
      if (health?.service !== 'max-analytics') throw new Error();
    } catch {
      newView(
        ...heading('MAX is not running here', 'MAX runs on your own PC.'),
        el('p', { class: 'mut', text: 'Start it with "Start MAX.cmd" in the msx-lookout folder. It opens this page at http://127.0.0.1:8100.' }),
        el('button', {
          class: 'btn-pill max-gap',
          type: 'button',
          text: 'Try again',
          onclick: show,
        }),
      );
      return;
    }
    started = true;
    if (sessionStorage.getItem(TOKEN)) renderMarkets();
    else renderSignIn();
  }

  // Links from MAX emails: #/verify?token=… and #/reset?token=…
  async function followLink() {
    const m = location.hash.match(/^#\/(verify|reset)\?token=([\w-]{10,200})$/);
    if (!m) return;
    history.replaceState(null, '', location.pathname); // don't leave the token in the address bar
    started = true; // before the click: show() would otherwise draw the sign-in form over this view
    $('tb-max').click();
    if (m[1] === 'reset') return renderReset(m[2]);
    const id = newView(el('p', { class: 'mut', text: 'Confirming your email address…' }));
    let text = 'Email confirmed. You can sign in now.';
    try {
      await call('/auth/verify-email', { token: m[2] });
    } catch (e) {
      text = e.message;
    }
    if (id === viewId) renderSignIn(text);
  }

  const restyle = () => chart?.setStyles(styles(chart.flat));
  new MutationObserver(restyle).observe(document.documentElement, { attributeFilter: ['data-theme'] });
  window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', restyle);
  window.addEventListener('resize', () => chart?.resize());
  window.addEventListener('hashchange', followLink);
  window.MaxTab = { show };
  followLink();
})();
