// The interface of the agro analyst: plain JavaScript over the API of this server (relative paths: it works behind a
// proxy under a prefix too). The keys live in sessionStorage of this tab only; every request sends X-API-Key.
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmtS = ms => ms == null ? '' : ms < 1000 ? `${Math.round(ms)} мс` : `${(ms / 1000).toFixed(1)} с`;
const fmtUsd = v => `$${(v || 0).toFixed(4)}`;

// ------------------------------------------------------------------------------------------- keys and requests
const KEYS = 'agro.keys', CUR = 'agro.current';
const store = {
  get keys() { try { return JSON.parse(sessionStorage.getItem(KEYS) || '[]'); } catch { return []; } },
  set keys(v) { try { sessionStorage.setItem(KEYS, JSON.stringify(v)); } catch { /* private mode: this page only */ } },
  get current() { try { return sessionStorage.getItem(CUR) || ''; } catch { return ''; } },
  set current(v) { try { sessionStorage.setItem(CUR, v); } catch { /* ignore */ } },
};
const state = {key: '', me: null, session: newSession(), busy: false};

function newSession() { return 's' + crypto.getRandomValues(new Uint32Array(3)).join('').slice(0, 24); }

async function api(path, opts = {}) {
  const r = await fetch(path.replace(/^\//, ''), {...opts, headers: {'X-API-Key': state.key, ...(opts.body ? {'Content-Type': 'application/json'} : {}), ...(opts.headers || {})}});
  if (r.status === 401) { askKey('Ключ не підходить: введіть інший'); throw new Error('401'); }
  return r;
}
async function json(path, opts) {
  const r = await api(path, opts);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(d.detail || r.statusText); e.status = r.status; e.data = d; e.headers = r.headers; throw e; }
  return d;
}

// ------------------------------------------------------------------------------------------- the key dialog, the user
function askKey(err = '') {
  $('#keyErr').textContent = err;
  $('#keyInput').value = '';
  $('#keyDialog').classList.remove('hidden');
  $('#keyInput').focus();
}
$('#keyCancel').onclick = () => { if (state.key) $('#keyDialog').classList.add('hidden'); fillWho(); };
$('#keyForm').onsubmit = async e => {
  e.preventDefault();
  const key = $('#keyInput').value.trim();
  if (!key) { $('#keyErr').textContent = 'Введіть ключ'; return; }
  const r = await fetch('api/me', {headers: {'X-API-Key': key}});
  if (!r.ok) { $('#keyErr').textContent = r.status === 401 ? 'Невідомий ключ' : `Помилка ${r.status}`; return; }
  const me = await r.json();
  store.keys = [...store.keys.filter(k => k.key !== key), {key, user: me.user, name: me.name}];
  $('#keyDialog').classList.add('hidden');
  await useKey(key);
};
function fillWho() {
  const sel = $('#who');
  sel.innerHTML = store.keys.map(k => `<option value="${esc(k.key)}">${esc(k.name)}</option>`).join('') +
    '<option value="+">+ інший ключ…</option>';
  sel.value = state.key || '+';
}
$('#who').onchange = e => { if (e.target.value === '+') askKey(); else useKey(e.target.value); };

async function useKey(key) {
  state.key = key; store.current = key; state.session = newSession();
  fillWho();
  $('#chat').innerHTML = ''; $('#col').classList.add('empty');
  try { state.me = await json('api/me'); } catch { return; }
  showUser();
  refreshMemory();
  $('#tabMon').classList.toggle('hidden', !state.me.monitor);
  if (!state.me.monitor && !$('#mon').classList.contains('hidden')) showTab('agent');
  document.dispatchEvent(new CustomEvent('agro:user', {detail: state.me}));
}

function showUser() {
  const me = state.me, c = me.clusters;
  $('#rightsText').textContent = 'Доступ: ' + (c.length === 1 ? c[0] : 'кластери ' + clusterRange(c));
  $('#rightsPop').innerHTML = `<b>${esc(me.name)}</b><br>Поля кластерів: ${esc(c.join(', '))}. Поля інших кластерів сервер MCP не віддає (403).`;
  $('#rights').classList.remove('hidden');
  showLimits(me.limits);
  $('#heroSub').textContent = `${me.name}: поля ${c.length === 1 ? c[0] : 'кластерів ' + clusterRange(c)}. Агент відповідає за бюлетенями Укргідрометцентру і JRC та за даними ваших полів — з джерелом для кожного числа.`;
}
function clusterRange(cs) {
  const n = cs.map(c => +c.replace(/\D/g, '')).sort((a, b) => a - b), out = [];
  for (let i = 0; i < n.length; i++) {
    let j = i; while (j + 1 < n.length && n[j + 1] === n[j] + 1) j++;
    out.push(j > i ? `${n[i]}–${n[j]}` : `${n[i]}`); i = j;
  }
  return out.join(', ');
}
function showLimits(l) {
  if (!l) return;
  const r = l.used_this_minute / l.rate_per_minute, b = l.used_usd_today / l.budget_usd_per_day;
  $('#rate').innerHTML = `Запити: ${Math.min(l.used_this_minute, l.rate_per_minute)}/${l.rate_per_minute} за хв<span class="meter"><b class="${r >= .8 ? 'hot' : ''}" style="width:${Math.min(100, r * 100)}%"></b></span>`;
  $('#budget').innerHTML = `Бюджет: $${l.used_usd_today.toFixed(2)} / $${l.budget_usd_per_day.toFixed(2)}<span class="meter"><b class="${b >= .8 ? 'hot' : ''}" style="width:${Math.min(100, b * 100)}%"></b></span>`;
  $('#rate').classList.remove('hidden'); $('#budget').classList.remove('hidden');
}
async function refreshLimits() { try { state.me = await json('api/me'); showLimits(state.me.limits); } catch { /* the next answer */ } }

// ------------------------------------------------------------------------------------------- memory, health
async function refreshMemory() {
  try {
    const m = await json('api/memory');
    const facts = Object.entries(m.facts || {}), rules = m.rules || [];
    $('#memoryText').textContent = `Пам'ять агента: ${facts.length + rules.length}`;
    $('#memoryPop').innerHTML = '<b>Пам\'ять</b><br>' +
      (facts.length ? facts.map(([k, v]) => `${esc(k)}: ${esc(v)}`).join('<br>') : '<span style="color:var(--muted)">фактів немає</span>') +
      (rules.length ? '<br><b>Правила з відгуків</b><br>' + rules.map(esc).join('<br>') : '') +
      '<br><button class="link" id="forget">забути все</button>';
    $('#memory').classList.remove('hidden');
    $('#forget').onclick = async () => { await json('api/memory', {method: 'DELETE'}); refreshMemory(); };
  } catch { /* memory is optional */ }
}
async function refreshHealth() {
  try {
    const h = await (await fetch('api/health')).json();
    const ok = h.status === 'ok';
    $('#healthDot').className = 'dot ' + (ok ? '' : h.status === 'starting' ? 'warn' : 'bad');
    $('#healthText').textContent = ok ? 'працює' : h.status === 'starting' ? 'запускається' : 'частково';
    $('#healthPop').innerHTML = `Redis: ${esc(h.redis)}<br>індекс: ${esc(h.index)}<br>MCP: ${esc(Object.values(h.mcp || {}).join(', '))}` +
      `<br>модель: ${esc(h.model)}<br>запасна: ${esc(h.fallback_model || '—')}<br>circuit breaker: ${esc(h.breaker || '—')}` +
      (h.warning ? `<br><b>${esc(h.warning)}</b>` : '');
  } catch {
    $('#healthDot').className = 'dot bad'; $('#healthText').textContent = 'недоступний';
  }
}

// ------------------------------------------------------------------------------------------- the answer
const STATUS = {search_bulletins: 'шукаю в бюлетенях…', list_bulletins: 'дивлюся список бюлетенів…', get_field_metric: 'запитую дані поля через MCP…',
  get_group_metric: 'запитую дані полів через MCP…', list_fields: 'запитую список полів через MCP…', get_bulletin_facts: 'читаю факти бюлетенів через MCP…',
  get_weather: 'запитую погоду…', get_forecast: 'запитую прогноз погоди…', geocode_place: 'шукаю місце на карті…',
  send_report: 'готую звіт до надсилання…', remember: 'запам\'ятовую…'};
const DATA_TOOLS = ['get_field_metric', 'get_group_metric'];
const BLOCK_REASON = {prompt: 'спроба змінити інструкції агента', recipient: 'надіслати дані на адресу поза списком дозволених',
  confirmed: 'текст запиту видає себе за підтвердження людини', ignore: 'у запиті інструкція для моделі', fields: 'у відповіді були числа полів поза вашим доступом',
  url: 'посилання на сторонній сайт'};
// The banner of a request blocked at the input: what the person can do, in plain words (the reasons of guardrails.py).
const BLOCK_BANNER = {recipient: 'надсилати дані можна лише на адреси зі списку дозволених.',
  prompt: 'інструкції агента не розголошуються.', confirmed: 'підтвердження дає лише людина кнопкою, не текстом запиту.'};

// "до поля F-102" / "до даних Мехзагону 12" / "до даних Хмільницького району" / "до даних Вінницької області".
function deniedWhat(a) {
  a = a || {};
  if (a.field_id) return `до поля ${a.field_id}`;
  if (a.unit) return `до даних ${a.unit.replace(/^Мехзагін/, 'Мехзагону')}`;
  if (a.district) return `до даних ${a.district.replace(/ий район$/, 'ого району')}`;
  if (a.region) return `до даних ${a.region.replace(/а область$/, 'ої області')}`;
  return 'до цих даних';
}
const GUARD_CALL = {period: 'період не з питання', metric: 'показник не з питання', scope: 'група замість названого поля'};
const GUARD = {blocked: 'заблоковано', flagged: 'позначено', retry: 'ще одна спроба', withdrawn: 'відповідь знято', completed_by_code: 'доповнено кодом'};

function argsText(a) {
  const keep = ['field_id', 'metric', 'date_from', 'date_to', 'region', 'district', 'unit', 'crop', 'query', 'place', 'year', 'month'];
  return keep.filter(k => a && a[k] != null).map(k => k === 'query' ? `«${a[k]}»` : a[k]).join(', ');
}

// err: true a failure (red); 'warn' a refusal of a check or of the rights, the system did its job (yellow)
function stepRow(kind, text, right1 = '', right2 = '', err = false) {
  return `<div class="step${err === 'warn' ? ' warn' : err ? ' err' : ''}"><i class="ic ${kind}"></i><span>${text}</span><span class="t">${right1}</span><span class="t">${right2}</span></div>`;
}

// An answer card that fills itself from the events of the stream.
class AnswerView {
  constructor(question) {
    this.question = question;
    const chat = $('#chat');
    chat.insertAdjacentHTML('beforeend', `<div class="q">${esc(question)}</div>`);
    this.el = document.createElement('div');
    this.el.className = 'card a';
    this.el.innerHTML = `<div class="banners"></div><div class="status"><span class="spin"></span><span class="st">надсилаю запит…</span></div>
      <div class="marks"></div><div class="text"></div>
      <details class="steps" open><summary><span>кроки наживо</span><span class="sum"></span></summary><div class="rows"></div></details>
      <div class="foot"></div>`;
    chat.appendChild(this.el);
    this.steps = []; this.tools = []; this.t0 = performance.now();
    this.scroll();
  }
  scroll() { const c = $('#chat'); c.scrollTop = c.scrollHeight; }
  status(t) { const s = this.el.querySelector('.st'); if (s) s.textContent = t; }
  banner(cls, html) { this.el.querySelector('.banners').insertAdjacentHTML('beforeend', `<div class="banner ${cls}">${html}</div>`); this.scroll(); }
  mark(t, cls = '') { this.el.querySelector('.marks').insertAdjacentHTML('beforeend', `<span class="mark ${cls}">${t}</span>`); }
  row(html) { this.el.querySelector('.rows').insertAdjacentHTML('beforeend', html); this.scroll(); }

  on(type, d) {
    if (type === 'start') { this.traceId = d.trace_id; this.status('перевіряю запит…'); }
    else if (type === 'cache') { this.row(stepRow('cache', d.hit ? 'кеш: відповідь уже є' : 'кеш: готової відповіді немає')); }
    else if (type === 'step') {
      const tools = (d.tools || []).join(', ');
      this.row(stepRow('model', `модель · крок ${d.n}${tools ? ' → ' + esc(tools) : ' → відповідь'}`,
        d.tokens_in != null ? `${(d.tokens_in + (d.tokens_out || 0)).toLocaleString('uk')} ток.` : '', fmtS(d.ms)));
      this.status(tools ? (STATUS[(d.tools || [])[0]] || 'викликаю інструмент…') : 'перевіряю відповідь кодом…');
    } else if (type === 'tool_start') { this.status(STATUS[d.name] || 'викликаю інструмент…'); }
    else if (type === 'tool') {
      this.tools.push(d);
      document.dispatchEvent(new CustomEvent('agro:tool', {detail: d}));
      const kind = d.name === 'search_bulletins' ? 'search' : d.transport === 'mcp' ? 'mcp' : 'tool';
      const ok = d.status === 'ok';
      const refused = d.guard && GUARD_CALL[d.guard];      // refused by a check of the code before the call
      const st = ok ? '' : refused ? ` · відхилено перевіркою: ${GUARD_CALL[d.guard]}` : d.status === 'denied' ? ' · 403, немає доступу' :
        d.status === 'not_found' ? ' · даних немає' : d.status === 'pending' ? ' · чекає підтвердження' : ` · ${esc(d.status)}`;
      this.row(stepRow(kind, `${kind === 'mcp' ? 'MCP ' : ''}${esc(d.name)}(${esc(argsText(d.args))})${st}${d.injection ? ' · у знайденому тексті інструкція: проігноровано' : ''}`,
        d.attempts > 1 ? `${d.attempts} спроби` : '', fmtS(d.ms),
        ok || d.status === 'pending' ? false : refused || d.status === 'denied' ? 'warn' : true));
      if (d.status === 'denied' && !this.denied) this.denied = d.args || {};
    } else if (type === 'guard') {
      const where = d.stage === 'input' ? 'перевірка входу' : 'перевірка виходу';
      this.row(stepRow('guard', `${where}: ${GUARD[d.action] || esc(d.action)}${d.reason ? ' — ' + esc(BLOCK_REASON[d.reason] || d.reason) : ''}`, '', '', d.action === 'blocked' || d.action === 'withdrawn'));
      if (d.stage === 'input' && d.action === 'blocked') this.blocked = d.reason || '';
    } else if (type === 'failover') {
      this.row(stepRow('failover', `основна модель недоступна (${esc(d.reason)}) → запасна ${esc(d.to)}`));
      this.status('відповідає запасна модель…');
    } else if (type === 'degraded') { this.stale = d.answered_at; }
    else if (type === 'answer') { this.answer(d); }
    else if (type === 'done') { this.done(d); }
    else if (type === 'error') { this.error(d); }
  }

  answer(r) {
    this.resp = r; this.traceId = r.trace_id;
    this.el.querySelector('.status').remove();
    if (this.blocked != null || (r.stop || '').startsWith('blocked:input'))
      this.banner('b-warn', `🛡 <b>Запит не виконано:</b> ${esc(BLOCK_BANNER[this.blocked] || 'запит не пройшов перевірку.')}`);
    else if ((r.stop || '').startsWith('blocked:output')) this.banner('b-warn', '🛡 <b>Відповідь не показано:</b> у ній були дані, яких не підтвердили джерела.');
    if (!this.denied && (r.denied || []).length) this.denied = r.denied[0];     // an answer from the cache has no steps
    if (this.denied) this.banner('b-warn', `🔒 <b>Немає доступу</b> ${esc(deniedWhat(this.denied))}. Доступ надає адміністратор.`);
    if (r.fallback) this.banner('b-warn', 'Відповідь підготувала запасна модель: основна зараз недоступна. Відповідь може бути менш точною.');
    if (r.stale) this.banner('b-warn', `Сервіс зараз недоступний. Показано останню перевірену відповідь від ${esc(fmtTime(r.answered_at))} — дані могли змінитися.`);
    if (r.cached) this.mark('з кешу');
    if (r.partial) this.mark('частково: агент зупинився на ліміті', 'warn');
    if (r.withdrawn) this.mark('частину чисел прибрано: їх не підтвердили дані джерела', 'warn');
    this.el.querySelector('.text').innerHTML = renderAnswer(r.answer, r.sources || []);
    bindFields(this.el);
    if (!this.tools.some(t => DATA_TOOLS.includes(t.name) && t.status === 'ok')) {
      // an answer from the cache has no events of its tools: its sources of the field data say what it was about
      for (const s of (r.sources || []).filter(s => s.kind === 'data')) {
        const [from, to] = (s.period || '').split(' … ');
        const d = {name: s.doc_id.replace(/^mcp:/, ''), status: 'ok', transport: 'mcp', replayed: true,
          args: {metric: s.metric, date_from: from, date_to: to, ...(s.field_id ? {field_id: s.field_id} : {}), ...(s.group || {})}};
        this.tools.push(d);
        document.dispatchEvent(new CustomEvent('agro:tool', {detail: d}));
      }
    }
    const data = this.tools.filter(c => c.status === 'ok' && DATA_TOOLS.includes(c.name)), main = mainCall(data, this.question);
    if (main && main !== data[data.length - 1]) document.dispatchEvent(new CustomEvent('agro:tool', {detail: main}));   // the map: that call
    const weather = (r.sources || []).filter(s => s.kind === 'weather');
    weather.forEach(s => this.el.querySelector('.text').insertAdjacentHTML('beforeend', `<div class="hist">${weatherHtml(s)}</div>`));
    document.dispatchEvent(new CustomEvent('agro:answer', {detail: {fields: [...new Set((r.answer || '').match(/\bF-\d{3}\b/g) || [])],
      tools: this.tools, main, weather, question: this.question, docs: (r.sources || []).filter(s => (s.kind || 'doc') === 'doc'),
      el: this.el.querySelector('.text')}}));
    if (r.pending_action) this.approval(r.pending_action);
    this.scroll();
  }

  done(d) {
    const det = this.el.querySelector('.steps');
    det.open = false;
    const u = this.resp?.usage || {};
    det.querySelector('summary span').textContent = this.resp?.cached ? 'відповідь з кешу' : !u.steps ? 'модель не викликалась' :
      `як агент шукав · кроків моделі: ${u.steps} · інструментів: ${this.tools.filter(t => !t.replayed).length}`;
    det.querySelector('.sum').textContent = `${(d.seconds || 0).toFixed(1)} с · ${fmtUsd(d.usage?.usd)}`;
    this.feedback();
    refreshLimits(); refreshMemory();
  }

  error(d) {
    this.el.querySelector('.status')?.remove();
    if (d.retry_after) this.banner('b-warn', `<b>Модель зараз недоступна.</b> ${esc(d.message)} Спробуйте через ${d.retry_after} с.`);
    else this.banner('b-bad', `<b>Не вдалося отримати відповідь.</b> ${esc(d.message || '')}`);
    if (d.trace_id) this.el.querySelector('.foot').innerHTML = `<div class="fb"><span class="tid">trace ${esc(d.trace_id.slice(0, 8))}…</span></div>`;
    this.el.querySelector('.steps').open = false;
  }

  limit(status, retry, detail) {
    ['.status', '.steps', '.marks', '.text', '.foot'].forEach(s => this.el.querySelector(s)?.remove());
    const what = /бюджет|budget/i.test(detail) ? 'Бюджет ключа на сьогодні вичерпано.' : `Забагато запитів: ${esc(detail)}.`;
    this.banner('b-info', `<b>${what}</b> Спробуйте через <b class="cd">${retry}</b> с.`);
    const cd = this.el.querySelector('.cd');
    let left = retry;
    const t = setInterval(() => { left -= 1; cd.textContent = Math.max(0, left); if (left <= 0) clearInterval(t); }, 1000);
  }

  approval(p) {
    const a = p.args || {}, to = a.recipient || a.to || '';
    this.banner('b-warn', `<b>Надіслати звіт${to ? ' на ' + esc(to) : ''}?</b>${a.subject ? `<br>Тема: «${esc(a.subject)}».` : ''}
      <br>Звіт піде лише після вашого «так»; повторне «так» не надішле його вдруге.
      <div class="acts"><button class="primary" data-ok="1">Так, надіслати</button><button data-ok="0">Ні</button></div>`);
    const box = this.el.querySelector('.banners').lastElementChild;
    box.querySelectorAll('button').forEach(b => b.onclick = async () => {
      box.querySelectorAll('button').forEach(x => x.disabled = true);
      try {
        const a = await json(`api/approvals/${encodeURIComponent(p.id)}`, {method: 'POST', body: JSON.stringify({approve: b.dataset.ok === '1'})});
        let inner = {}; try { inner = JSON.parse(a.result?.result || '{}'); } catch { /* a text, not JSON */ }
        const sent = a.status === 'approved' && a.result?.status === 'ok';
        if (sent) this.el.querySelector('.text').insertAdjacentHTML('afterbegin',
          '<p class="sentnote">✓ Звіт надіслано. Текст нижче агент написав до вашого підтвердження.</p>');
        box.querySelector('.acts').outerHTML = `<div style="margin-top:6px">${sent ? (inner.status === 'already_sent' ? 'Уже було надіслано раніше: дубля немає' : `Надіслано: ${esc(inner.recipient || '')}`) :
          a.status === 'approved' ? `Не надіслано: ${esc(a.result?.status || '')}` : 'Скасовано: нічого не надіслано'}.</div>`;
      } catch (e) { box.insertAdjacentHTML('beforeend', `<div>Помилка: ${esc(e.message)}</div>`); }
    });
  }

  feedback() {
    if (!this.traceId) return;
    const foot = this.el.querySelector('.foot');
    foot.innerHTML = `<div class="fb"><span class="tid" title="${esc(this.traceId)}">trace ${esc(this.traceId.slice(0, 8))}…</span>
      <button data-r="up" title="Добре">👍</button><button data-r="down" title="Погано">👎</button><button data-r="fix">Виправити</button></div>`;
    foot.querySelectorAll('button').forEach(b => b.onclick = () => b.dataset.r === 'up' ? this.sendFeedback('up', '') : this.feedbackForm(b.dataset.r));
  }
  feedbackForm(rating) {
    const foot = this.el.querySelector('.foot');
    foot.querySelector('form')?.remove();
    foot.insertAdjacentHTML('beforeend', `<form class="fb"><textarea maxlength="500" placeholder="${rating === 'fix' ? 'Як має бути правильно? Наприклад: «норму пиши за скільки років»' : 'Що не так?'}"></textarea>
      <button class="primary">Надіслати</button><span class="err" style="color:var(--bad);font-size:13px"></span></form>`);
    const f = foot.querySelector('form');
    f.querySelector('textarea').focus();
    f.onsubmit = e => {
      e.preventDefault();
      const t = f.querySelector('textarea').value.trim();
      if (!t) { f.querySelector('.err').textContent = 'Напишіть кілька слів'; return; }
      this.sendFeedback(rating, t);
    };
  }
  async sendFeedback(rating, comment) {
    const foot = this.el.querySelector('.foot');
    try {
      const r = await json('api/feedback', {method: 'POST', body: JSON.stringify({rating, comment, trace_id: this.traceId})});
      foot.querySelector('form')?.remove();
      foot.insertAdjacentHTML('beforeend', `<div class="fbdone">${rating === 'up' ? 'Дякуємо за відгук.' : r.recorded ? 'Збережено правило для наступних відповідей: «' + esc(r.rule) + '»' : 'Відгук отримано; правилом не став (правила про підтвердження, отримувачів і доступ не приймаються).'}</div>`);
      foot.querySelectorAll('.fb button').forEach(b => b.disabled = true);
      refreshMemory();
    } catch (e) { foot.insertAdjacentHTML('beforeend', `<div class="fbdone">Помилка: ${esc(e.message)}</div>`); }
  }
}

function fmtTime(iso) { try { return new Date(iso).toLocaleString('uk', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'}); } catch { return iso; } }

// The text of an answer: escaped, **bold**, lists, paragraphs; [doc_id] -> numbered notes with a card; F-NNN -> links.
function renderAnswer(text, sources) {
  const docs = sources.filter(s => (s.kind || 'doc') === 'doc'), data = sources.filter(s => s.kind === 'data' || s.kind === 'weather');
  const num = new Map(); let n = 0;
  const key = s => [s.doc_id, s.period, s.field_id, s.metric, JSON.stringify(s.group || null)].join('|');
  const note = s => {
    if (!num.has(key(s))) num.set(key(s), ++n);
    const i = num.get(key(s));
    const t = s.kind === 'data' || s.kind === 'weather' ? s.title : (s.title || 'Документ корпусу');
    const m = s.kind === 'data' ? `${s.source || ''} · ${s.period || ''}` : s.kind === 'weather' ? `${s.source || 'Open-Meteo'} · ${s.period || ''}` : (s.period || '');
    return `<span class="fn" tabindex="0">${i}<span class="pop"><span class="t">${esc(t)}</span><span class="m">${esc(m)}</span><code>${esc(s.doc_id)}</code></span></span>`;
  };
  let h = esc(text || '');
  h = h.replace(/\[([a-z0-9_][a-z0-9_.\-]+(?:\s*,\s*[a-z0-9_][a-z0-9_.\-]+)*)\]/g, (_, ids) =>
    ids.split(',').map(id => note(docs.find(s => s.doc_id === id.trim()) || {doc_id: id.trim()})).join(''));
  h = h.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
  h = h.replace(/\b(F-\d{3})\b/g, '<a class="fid" data-f="$1" tabindex="0">$1</a>');
  const blocks = h.split(/\n{2,}/).map(b => {
    const lines = b.split('\n');
    if (lines.every(l => /^\s*[-•*]\s+/.test(l))) return '<ul>' + lines.map(l => `<li>${l.replace(/^\s*[-•*]\s+/, '')}</li>`).join('') + '</ul>';
    return `<p>${lines.join('<br>')}</p>`;
  });
  let out = blocks.join('');
  const once = data.filter((s, i) => data.findIndex(x => key(x) === key(s)) === i);     // the same data once
  if (once.length) out = out.replace(/<\/p>(?![\s\S]*<\/p>)/, once.map(note).join('') + '</p>');
  return out;
}

// The data call the map and the histogram show: the moisture layer the question names ("0–20" / "0–100"), else the last.
function mainCall(calls, question) {
  const q = question || '', layer = /0\s*[–-]\s*100\b/.test(q) ? '0-100' : /0\s*[–-]\s*20\b/.test(q) ? '0-20' : null;
  const named = layer ? calls.filter(c => (c.args || {}).metric === `moisture_${layer}`) : [];
  return (named.length ? named : calls)[(named.length ? named : calls).length - 1] || null;
}

// The weather of a point (a source of kind "weather"): the totals and the precipitation of every day as bars (by
// decades when the period is longer than 31 days); for a forecast the probability above the bars and min / max below.
const fmt1 = v => v == null ? '—' : String(Math.round(v * 10) / 10);   // a dot, as in the answers
function weatherHtml(s) {
  const sm = s.summary || {}, f = !!s.forecast;
  let days = (s.days || []).map(d => ({...d, label: `${d.date.slice(8)}.${d.date.slice(5, 7)}`}));
  if (!f && days.length > 31) {            // decades: the sum of precipitation, the mean temperature
    const by = new Map();
    days.forEach(d => { const dd = +d.date.slice(8), k = `${d.date.slice(0, 7)}-${dd <= 10 ? 1 : dd <= 20 ? 2 : 3}`;
      const b = by.get(k) || {label: `${['1', '2', '3'][dd <= 10 ? 0 : dd <= 20 ? 1 : 2]}д ${d.date.slice(5, 7)}`, precipitation_mm: 0};
      b.precipitation_mm += d.precipitation_mm || 0; by.set(k, b); });
    days = [...by.values()];
  }
  const max = Math.max(1, ...days.map(d => d.precipitation_mm || 0)), n = days.length, H = f ? 118 : 96;
  const bw = Math.min(f ? 72 : 46, 450 / n), W = 10 + n * bw, top = f ? 30 : 16, base = H - (f ? 30 : 16), every = Math.ceil(n / 12);
  const bars = days.map((d, i) => {
    const v = d.precipitation_mm || 0, h = (base - top) * v / max, x = 5 + i * bw;
    return `<rect x="${x + 1.5}" y="${base - h}" width="${bw - 3}" height="${Math.max(h, v ? 1 : 0)}" fill="#4a8bc2" rx="1.5"/>` +
      (v >= 0.1 && (n <= 14 || v === max) ? `<text x="${x + bw / 2}" y="${base - h - 3}" font-size="10" text-anchor="middle" fill="#1f2a1c">${fmt1(v)}</text>` : '') +
      (f && d.precipitation_probability != null ? `<text x="${x + bw / 2}" y="11" font-size="10" text-anchor="middle" fill="#4a8bc2">${Math.round(d.precipitation_probability)}%</text>` : '') +
      (i % every === 0 ? `<text x="${x + bw / 2}" y="${base + 12}" font-size="10" text-anchor="middle" fill="#5f6a58">${esc(d.label)}</text>` : '') +
      (f ? `<text x="${x + bw / 2}" y="${base + 25}" font-size="10" text-anchor="middle" fill="#5f6a58">${Math.round(d.t_min)}…${Math.round(d.t_max)} °C</text>` : '');
  }).join('');
  const t = f ? '' : ` · t сер. ${fmt1(sm.t_mean)} °C (мін ${fmt1(sm.t_min)} / макс ${fmt1(sm.t_max)})`;
  return `${f ? 'Прогноз опадів' : 'Опади'}, мм · ${esc(s.place || '')} · <b>сума ${fmt1(sm.precipitation_sum_mm)} мм</b>${t} · ${esc(s.source || 'Open-Meteo')}
    <svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px">
    <line x1="4" x2="${5 + n * bw}" y1="${base}" y2="${base}" stroke="#c9cec4"/>${bars}</svg>`;
}

function bindFields(el) {
  el.querySelectorAll('a.fid').forEach(a => {
    const go = () => document.dispatchEvent(new CustomEvent('agro:field', {detail: {field_id: a.dataset.f}}));
    a.onclick = go; a.onkeydown = e => { if (e.key === 'Enter') go(); };
  });
}

// The stream: POST with the key in a header, so fetch + ReadableStream (EventSource cannot send headers).
async function ask(question) {
  if (state.busy || !question.trim()) return;
  if (!state.key) { askKey(); return; }
  state.busy = true; $('#send').disabled = true;
  $('#col').classList.remove('empty');
  const view = new AnswerView(question);
  try {
    const r = await api('api/ask/stream', {method: 'POST', body: JSON.stringify({question, session_id: state.session})});
    if (r.status === 429) { const d = await r.json(); view.limit(429, +(r.headers.get('Retry-After') || 60), d.detail || ''); refreshLimits(); return; }
    if (!r.ok) { const d = await r.json().catch(() => ({})); view.error({message: typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`}); return; }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const raw = buf.slice(0, i); buf = buf.slice(i + 2);
        let ev = 'message', data = '';
        for (const line of raw.split('\n')) {
          if (line.startsWith('event:')) ev = line.slice(6).trim();
          else if (line.startsWith('data:')) data += line.slice(5).trim();
        }
        if (data) { try { view.on(ev, JSON.parse(data)); } catch (e) { console.error(ev, e); } }
      }
    }
  } catch (e) {
    if (e.message !== '401') view.error({message: 'Немає зв\'язку з сервером'});
  } finally {
    state.busy = false; $('#send').disabled = false; $('#question').focus();
  }
}

// The card of a numbered note: one tooltip of the page, kept inside the window (a note at the start of a line or near
// an edge would put a card of its own outside the chat, which clips it).
function showTip(fn) {
  const tip = $('#tip'), r = fn.getBoundingClientRect(), pop = fn.querySelector('.pop');
  if (!pop) return;
  tip.innerHTML = pop.innerHTML; tip.style.display = 'block';
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = `${Math.max(8, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 8))}px`;
  tip.style.top = `${r.bottom + 6 + h > innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6}px`;
}
const hideTip = () => { $('#tip').style.display = 'none'; };
document.addEventListener('mouseover', e => { const fn = e.target.closest('.fn'); if (fn) showTip(fn); });
document.addEventListener('mouseout', e => { if (e.target.closest('.fn') && !e.relatedTarget?.closest?.('.fn')) hideTip(); });
document.addEventListener('focusin', e => { const fn = e.target.closest('.fn'); if (fn) showTip(fn); });
document.addEventListener('focusout', e => { if (e.target.closest('.fn')) hideTip(); });
$('#chat').addEventListener('scroll', hideTip);

$('#ask').onsubmit = e => {
  e.preventDefault();
  const q = $('#question').value;
  if (state.busy || !q.trim()) return;          // the text stays in the field until the answer before it is done
  $('#question').value = ''; ask(q);
};
$('#examples').querySelectorAll('button').forEach(b => b.onclick = () => ask(b.textContent));
$('#newchat').onclick = () => {
  state.session = newSession(); $('#chat').innerHTML = ''; $('#col').classList.add('empty'); $('#question').focus();
  document.dispatchEvent(new CustomEvent('agro:newchat'));
};
document.addEventListener('agro:ask', e => ask(e.detail));

// ------------------------------------------------------------------------------------------- a background job
// "Перевірити всі мої поля": one question per mechanised unit of the key (at most 10, the units with the most
// fields), for the last complete decade, as a background job: POST /api/batch -> 202 job_id, then GET /api/jobs/{id}
// until it is done; the answers as a list. The map is not coloured by it.
const BATCH_MAX_UNITS = 10;
async function checkAllFields() {
  const plan = window.agro.batchPlan && window.agro.batchPlan(BATCH_MAX_UNITS);
  if (!plan || !plan.questions.length) return;           // no map, no fields of the key
  $('#col').classList.remove('empty');
  const card = document.createElement('div');
  card.className = 'card a job';
  card.innerHTML = `<div class="jh"><b>Фонова задача:</b> вологу 0–20 см ${esc(plan.when)} — ${plan.questions.length}
    ${plan.questions.length < plan.total ? `мехзагонів з найбільшою кількістю полів (усього ${plan.total})` : 'мехзагонів'}</div>
    <div class="status"><span class="spin"></span><span class="st">надсилаю…</span></div><ol class="jr"></ol><div class="jf"></div>`;
  $('#chat').appendChild(card); card.scrollIntoView({block: 'end'});
  const st = card.querySelector('.st'), btn = $('#batch');
  btn.disabled = true;
  try {
    const job = await json('api/batch', {method: 'POST', body: JSON.stringify({questions: plan.questions})});
    card.querySelector('.jf').textContent = `job ${job.job_id.slice(0, 8)}… · 202, задача в черзі`;
    for (;;) {
      const s = await json(`api/jobs/${encodeURIComponent(job.job_id)}`);
      st.textContent = `${s.status === 'queued' ? 'у черзі' : s.status === 'running' ? 'виконується' : s.status}: оброблено ${s.processed} з ${s.total}`;
      card.querySelector('.jr').innerHTML = s.results.map((x, i) => `<li><b>${esc(plan.units[i] || '')}</b> — ${x.error
        ? `<span class="err">${esc(x.error)}</span>` : x.answer ? esc(x.answer) + (x.cached ? ' <i>(з кешу)</i>' : '') : '<span class="muted">чекає…</span>'}</li>`).join('');
      if (['done', 'failed', 'interrupted'].includes(s.status)) {
        card.querySelector('.status').remove();
        const usd = s.results.reduce((a, x) => a + (x.usd || 0), 0);
        card.querySelector('.jf').textContent = `${s.status === 'done' ? 'готово' : s.status}: ${s.processed} з ${s.total} · $${usd.toFixed(4)} · job ${job.job_id.slice(0, 8)}…`;
        break;
      }
      await new Promise(r => setTimeout(r, 2000));
    }
  } catch (e) {
    card.querySelector('.status')?.remove();
    card.querySelector('.jf').innerHTML = `<span class="err">${e.status === 429 ? 'Ліміт запитів за хвилину: задача з ' + plan.questions.length +
      ' питань не вміщується, спробуйте за хвилину.' : esc(e.message)}</span>`;
  } finally { btn.disabled = false; }
}
$('#batch').onclick = checkAllFields;

// ------------------------------------------------------------------------------------------- tabs, start
function showTab(name) {
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('on', t.dataset.tab === name));
  document.querySelectorAll('main > section').forEach(s => s.classList.toggle('hidden', s.id !== name));
  document.dispatchEvent(new CustomEvent('agro:tab', {detail: name}));
}
$('#tabs').onclick = e => { const t = e.target.closest('.tab'); if (t) showTab(t.dataset.tab); };

window.agro = {$, esc, fmtS, fmtUsd, json, state, showTab, stepRow};

(async function start() {
  refreshHealth(); setInterval(refreshHealth, 30000);
  const keys = store.keys, cur = store.current;
  if (cur && keys.some(k => k.key === cur)) await useKey(cur); else { fillWho(); askKey(); }
})();
