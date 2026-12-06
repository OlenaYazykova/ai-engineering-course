// The monitoring of the analyst (config.toml [api] monitor_users): the four golden signals of the last 60 minutes
// with sparklines and the thresholds the system has, the alert, the questions answered "don't know" (masked) and the
// trace of a request in a side panel. Data: /api/stats, /api/monitor/series, /api/alerts, /api/dont-know,
// /api/traces/{id}. The counters of the signals live 2 hours in Redis; the questions and traces are in the log file.
'use strict';

(function () {
  const {$, esc, fmtS, json, state} = window.agro;
  const COLORS = {guard: '#f0d68f', cache: '#d8d8d8', model: '#bcd9b2', search: '#d8c8ee', mcp: '#bcd2ee', tool: '#e2d6c2'};
  const KIND = {guard: 'guardrails', cache: 'кеш', model: 'модель', search: 'пошук у бюлетенях', mcp: 'MCP (дані полів)', tool: 'інші інструменти'};
  const OUTCOME = {answer: 'відповідь', dont_know: '«не знаю»', blocked: 'заблоковано', limit: 'зупинка на ліміті',
    provider_error: 'модель недоступна (503)', stale: 'остання перевірена відповідь'};
  const STATUS = {pass: 'пройдено', flag: 'позначено', block: 'заблоковано', blocked: 'заблоковано', withdrawn: 'знято',
    retried: 'ще одна спроба', passed: 'пройдено', retry: 'ще одна спроба', completed_by_code: 'доповнено кодом', hit: 'з кешу'};
  const ALERT_UK = {provider_errors: {title: 'помилки основної моделі ≥ 20 % запитів за 5 хв (щонайменше 5 запитів)',
    who: 'власник сервісу — повідомлення в чат і запис у журналі',
    action: 'перевірити баланс і бюджет OpenRouter та статус провайдера (коди помилок у /api/stats: 403 — ключ або бюджет, 429 — частота, 5xx / таймаут — провайдер); поки основна модель лежить, відповідає запасна; якщо обидві — 503'}};
  let timer = null, open = null;

  const pct = v => v == null ? '—' : `${Math.round(v * 1000) / 10} %`;
  const time = iso => { try { return new Date(iso.endsWith('Z') ? iso : iso + 'Z').toLocaleString('uk', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'}); } catch { return iso; } };

  function spark(values, {color = '#2f7d32', threshold = null, max = null} = {}) {
    const W = 200, H = 40, vs = values.map(v => v == null ? null : v);
    const top = Math.max(max ?? 0, threshold != null ? threshold * 1.15 : 0, ...vs.filter(v => v != null), 1e-9);
    const X = i => i * W / Math.max(1, vs.length - 1), Y = v => H - 3 - (H - 6) * v / top;
    let d = '', pen = false;
    vs.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(i).toFixed(1)},${Y(v).toFixed(1)} `; pen = true; });
    const thr = threshold != null ? `<line x1="0" x2="${W}" y1="${Y(threshold)}" y2="${Y(threshold)}" stroke="#a32d2d" stroke-dasharray="4 3" stroke-width="1"/>` : '';
    const n = vs.filter(v => v != null).length;      // a few points: dots too, a single minute has no line
    const dots = n <= 12 ? vs.map((v, i) => v == null ? '' : `<circle cx="${X(i).toFixed(1)}" cy="${Y(v).toFixed(1)}" r="2.2" fill="${color}"/>`).join('') : '';
    return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${thr}<path d="${d}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>${dots}</svg>`;
  }

  async function refresh() {
    if (!state.me || !state.me.monitor) return;
    let st, se, al, dk;
    try {
      [st, se, al, dk] = await Promise.all([json('api/stats?minutes=60'), json('api/monitor/series?minutes=60'), json('api/alerts'), json('api/dont-know?hours=24')]);
    } catch (e) { $('#monTime').textContent = `Помилка: ${e.message}`; return; }
    $('#monTime').textContent = `оновлено ${new Date().toLocaleTimeString('uk', {hour: '2-digit', minute: '2-digit', second: '2-digit'})} · вікно 60 хв`;
    const P = se.points, T = se.thresholds, lat = st.latency.model, e = st.errors, s = st.saturation;
    const budgets = Object.values(s.budget_used_today || {}), top = budgets.length ? Math.max(...budgets) : 0;
    $('#tiles').innerHTML = `
      <div class="card tile"><div class="l">Затримка відповіді · p50</div><div class="v">${lat.p50_ms != null ? fmtS(lat.p50_ms) : '—'}</div>
        <div class="s">p95 ${lat.p95_ms != null ? fmtS(lat.p95_ms) : '—'} · з кешу ${st.latency.cache.p50_ms != null ? fmtS(st.latency.cache.p50_ms) : '—'} · запитів до моделі: ${lat.n}</div>
        ${spark(P.map(p => p.latency_p95_ms == null ? null : p.latency_p95_ms / 1000), {threshold: T.latency_p95_target_s})}
        <div class="per"><span>p95 по хвилинах, 60 хв</span><span>- - ціль ${T.latency_p95_target_s} с</span></div></div>
      <div class="card tile"><div class="l">Трафік</div><div class="v">${st.traffic.requests_per_minute} / хв</div>
        <div class="s">запитів: ${st.traffic.requests} · з кешу: ${st.traffic.cached} · токенів: ${st.traffic.tokens.toLocaleString('uk')}</div>
        ${spark(P.map(p => p.requests))}<div class="per"><span>запитів за хвилину, 60 хв</span><span></span></div></div>
      <div class="card tile"><div class="l">Помилки і відмови · 60 хв</div>
        <div class="tri"><div><b class="${(e.provider_error_rate || 0) >= T.provider_error_rate ? 'bad' : ''}">${pct(e.provider_error_rate)}</b><span>помилки провайдера</span></div>
          <div><b>${e.guard_blocks}</b><span>блоки guardrails</span></div><div><b>${pct(e.dont_know_rate)}</b><span>«не знаю»</span></div></div>
        ${spark(P.map(p => p.provider_error_rate), {color: '#a32d2d', threshold: T.provider_error_rate})}
        <div class="per"><span>помилки провайдера по хвилинах</span><span>- - алерт ${Math.round(T.provider_error_rate * 100)} %</span></div></div>
      <div class="card tile"><div class="l">Насичення</div><div class="v">${Math.round(100 * top / T.budget_usd_per_day)} %</div>
        <div class="s">бюджету доби (найбільше з ключів: $${top.toFixed(3)} з $${T.budget_usd_per_day.toFixed(2)}) · 429 ліміту: ${s.rate_limit_429} · черга пошуку: ${s.search_queue_now.waiting}</div>
        ${spark(P.reduce((a, p) => (a.push((a.at(-1) || 0) + p.usd), a), []), {color: '#7a4f00'})}
        <div class="per"><span>$ наростаючим підсумком, 60 хв</span><span>$${st.cost.usd.toFixed(4)}</span></div></div>`;
    const a = al.state || {}, ev = (al.events || [])[0], uk = ALERT_UK[al.rule.name] || {title: al.rule.condition, who: al.rule.who, action: al.rule.action};
    $('#alert').innerHTML = a.firing
      ? `<div class="banner b-bad"><b>Алерт спрацював: ${esc(uk.title)}</b>${a.since ? ` — з ${esc(time(a.since))}` : ''}. Кому: ${esc(uk.who)}. Що робити: ${esc(uk.action)}.</div>`
      : ev ? `<div class="banner b-warn"><b>Алерт: ${esc(uk.title)}</b> — останнє: ${ev.status === 'firing' ? 'спрацював' : 'знятий'} ${esc(time(ev.at))}${ev.share != null ? ` (частка ${pct(ev.share)}, запитів ${ev.requests})` : ''}. Кому: ${esc(uk.who)}. Що робити: ${esc(uk.action)}.</div>`
        : `<div class="banner b-info"><b>Алерт не спрацьовував.</b> Умова: ${esc(uk.title)}. Кому: ${esc(uk.who)}.</div>`;
    const body = $('#dkTable tbody');
    body.innerHTML = dk.items.map(x => `<tr data-t="${esc(x.trace_id)}"${open === x.trace_id ? ' class="sel"' : ''}><td>${esc(time(x.time))}</td><td>${esc(x.name)}</td>
      <td title="${esc(x.question)}">${esc(x.question)}</td><td>${esc(x.reason)}</td><td><code>${esc(x.trace_id.slice(0, 8))}…</code></td></tr>`).join('');
    $('#dkEmpty').classList.toggle('hidden', dk.items.length > 0);
    body.querySelectorAll('tr').forEach(r => r.onclick = () => trace(r.dataset.t));
  }

  async function trace(id) {
    open = id;
    document.querySelectorAll('#dkTable tbody tr').forEach(r => r.classList.toggle('sel', r.dataset.t === id));
    const p = $('#tpanel');
    p.classList.remove('hidden');
    p.innerHTML = '<button class="x" aria-label="закрити">×</button><div class="muted">завантажую…</div>';
    p.querySelector('.x').onclick = close;
    let t;
    try { t = await json(`api/traces/${encodeURIComponent(id)}`); } catch (e) { p.innerHTML += `<div>Помилка: ${esc(e.message)}</div>`; return; }
    const total = Math.max(1, ...[t.stages.reduce((s, x) => s + (x.ms || 0), 0)]);
    let at = 0;
    const rows = t.stages.map(x => {
      if (x.ms == null) {
        return `<span>${esc(x.name)}</span><div class="markline"><i style="background:${COLORS[x.kind] || '#ccc'}"></i>${esc(STATUS[x.status] || x.status || '')}</div><span class="muted">позначка</span>`;
      }
      const left = 100 * at / total, w = Math.max(0.8, 100 * x.ms / total); at += x.ms;
      const tok = x.tokens_in != null ? ` · ${(x.tokens_in + (x.tokens_out || 0)).toLocaleString('uk')} ток.` : '';
      return `<span title="${esc(x.status || '')}">${esc(x.name)}${x.status && x.status !== 'ok' ? ` <span class="bad">${esc(x.status)}</span>` : ''}</span>
        <div><div class="bar" style="background:${COLORS[x.kind] || '#ccc'};margin-left:${left}%;width:${w}%"></div></div><span class="muted">${fmtS(x.ms)}${tok}</span>`;
    }).join('');
    p.innerHTML = `<button class="x" aria-label="закрити">×</button>
      <h3>Траса ${esc(id.slice(0, 8))}…</h3>
      <div class="kv"><span>час</span><span>${esc(time(t.time))}</span><span>хто</span><span>${esc(t.name || t.user)}</span>
        <span>результат</span><span>${esc(OUTCOME[t.outcome] || t.outcome)}${t.stop && t.stop !== 'answer' ? ` · ${esc(t.stop)}` : ''}</span>
        <span>модель</span><span>${esc(t.model)}${t.fallback ? ' (запасна)' : ''}${t.cached ? ' · з кешу' : ''}</span>
        <span>час · ціна</span><span>${(t.seconds || 0).toFixed(1)} с · $${(t.usd || 0).toFixed(4)} · токени ${t.tokens_in} / ${t.tokens_out}</span></div>
      <div class="wf">${rows}</div>
      <div class="lg">${Object.entries(KIND).map(([k, n]) => `<span><i style="background:${COLORS[k]}"></i>${n}</span>`).join('')}<span>◆ позначка без тривалості (час guardrails у журнал не пишеться)</span></div>
      <div class="qa"><div><b>Питання:</b> ${esc(t.question)}</div><div><b>Відповідь:</b> ${esc(t.answer)}</div></div>
      ${t.langfuse_url ? `<a href="${esc(t.langfuse_url)}" target="_blank" rel="noopener">Відкрити в Langfuse ↗</a>` : ''}`;
    p.querySelector('.x').onclick = close;
  }
  function close() { open = null; $('#tpanel').classList.add('hidden'); document.querySelectorAll('#dkTable tbody tr').forEach(r => r.classList.remove('sel')); }
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && open) close(); });

  $('#monRefresh').onclick = refresh;
  document.addEventListener('agro:tab', e => {
    clearInterval(timer);
    if (e.detail === 'mon') { refresh(); timer = setInterval(refresh, 15000); } else close();
  });
  document.addEventListener('agro:user', () => { close(); });
})();
