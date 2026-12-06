// The map of the fields (Leaflet, in vendor/): the contours of the fields of the key, coloured by the deviation from
// the norm of the field for one decade (the numbers of the agent: /api/fields/values), the card of a field with its
// season and the band of its norm (/api/fields/{id}/series). The answer of the agent moves the map: a field it asked
// a tool about, or names in its text, is selected and labelled. Base maps: an offline scheme (the open-data fields
// around and the oblasts, from this server), OSM and a satellite image (from the internet, on request).
'use strict';

(function () {
  const {$, esc, json, state} = window.agro;
  const BRBG = ['#8c510a', '#d8b365', '#f6e8c3', '#f5f5f5', '#c7eae5', '#5ab4ac', '#01665e'];
  const STEPS = [-20, -10, -2, 2, 10, 20];
  // the temperature: a deviation in % of a norm near 0 °C means nothing, so it is the difference in °C, blue colder, red warmer
  const RDBU = ['#2166ac', '#67a9cf', '#d1e5f0', '#f7f7f7', '#fddbc7', '#ef8a62', '#b2182b'];
  const TSTEPS = [-3, -1.5, -0.5, 0.5, 1.5, 3];
  const isTemp = metric => String(metric).startsWith('soil_temp');
  const devOf = (v, metric = m.metric) => !v || v.value == null ? null : isTemp(metric)
    ? (v.norm == null ? null : Math.round((v.value - v.norm) * 10) / 10) : v.deviation_pct;
  const NAMES = {lai: 'LAI', fpar: 'FPAR', 'moisture_0-20': 'волога 0–20 см', 'moisture_0-100': 'волога 0–100 см',
    'soil_temp_0-20': 'температура ґрунту 0–20 см', ndvi: 'NDVI'};
  const AXIS = {lai: 'LAI, м²/м²', fpar: 'FPAR', 'moisture_0-20': 'волога, мм', 'moisture_0-100': 'волога, мм',
    'soil_temp_0-20': 't ґрунту, °C', ndvi: 'NDVI'};
  const MONTHS_N = ['січень', 'лютий', 'березень', 'квітень', 'травень', 'червень', 'липень', 'серпень', 'вересень', 'жовтень', 'листопад', 'грудень'];
  const MONTHS = ['січня', 'лютого', 'березня', 'квітня', 'травня', 'червня', 'липня', 'серпня', 'вересня', 'жовтня', 'листопада', 'грудня'];
  const M3 = ['січ', 'лют', 'бер', 'кві', 'тра', 'чер', 'лип', 'сер', 'вер', 'жов', 'лис', 'гру'];
  const m = {map: null, layer: null, around: null, oblasts: null, tiles: null, byId: {}, values: {}, meta: {}, labels: [],
    metric: 'moisture_0-20', year: 2026, decade: 31, month: 11, mode: 'decade', period: null, group: new Set(), sel: null,
    mentioned: new Set(), seq: 0, cseq: 0};
  const MONTHS_IN = ['січні', 'лютому', 'березні', 'квітні', 'травні', 'червні', 'липні', 'серпні', 'вересні', 'жовтні', 'листопаді', 'грудні'];

  const decLabel = d => `${['1-а', '2-а', '3-я'][(d - 1) % 3]} декада ${MONTHS[Math.floor((d - 1) / 3)]}`;
  const decadeOf = iso => { const [, mo, da] = iso.split('-').map(Number); return (mo - 1) * 3 + (da <= 10 ? 1 : da <= 20 ? 2 : 3); };
  const pad = n => String(n).padStart(2, '0');
  const lastDay = (y, mo) => new Date(y, mo, 0).getDate();
  function decadeWindow(y, d) {
    const mo = Math.floor((d - 1) / 3) + 1, part = (d - 1) % 3;
    return {from: `${y}-${pad(mo)}-${pad(part * 10 + 1)}`, to: `${y}-${pad(mo)}-${part === 2 ? lastDay(y, mo) : pad(part * 10 + 10)}`};
  }
  function windowOf() {          // the period of the map: a decade, a month or the period of a tool call
    if (m.mode === 'period' && m.period) return m.period;
    if (m.mode === 'month') return {from: `${m.year}-${pad(m.month)}-01`, to: `${m.year}-${pad(m.month)}-${lastDay(m.year, m.month)}`};
    return decadeWindow(m.year, m.decade);
  }
  function periodLabel() {
    if (m.mode === 'period' && m.period) { const f = m.period.from, t = m.period.to; return `${f.slice(8)}.${f.slice(5, 7)}–${t.slice(8)}.${t.slice(5, 7)}.${t.slice(0, 4)}`; }
    if (m.mode === 'month') return `${MONTHS_N[m.month - 1]} ${m.year}`;
    return `${decLabel(m.decade)} ${m.year}`;
  }
  function lastFullDecade(iso) {  // the decade of the last day with data, or the one before it when it is not complete
    const [y, mo, da] = iso.split('-').map(Number), d = decadeOf(iso);
    const end = da <= 10 ? 10 : da <= 20 ? 20 : lastDay(y, mo);
    return da === end ? {year: y, decade: d} : d > 1 ? {year: y, decade: d - 1} : {year: y - 1, decade: 36};
  }
  const classOf = (d, s) => d <= s[0] ? 0 : d < s[1] ? 1 : d < s[2] ? 2 : d <= s[3] ? 3 : d <= s[4] ? 4 : d < s[5] ? 5 : 6;
  const colour = (d, metric = m.metric) => d == null ? null : (isTemp(metric) ? RDBU : BRBG)[classOf(d, isTemp(metric) ? TSTEPS : STEPS)];
  // numbers with a dot, as in the answers of the agent
  const sign = (v, metric = m.metric) => v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${String(Math.round(Math.abs(v) * 10) / 10)} ${isTemp(metric) ? '°C' : '%'}`;
  const num = v => v == null ? '—' : String(Math.round(v * 1000) / 1000);
  const DOTS_BELOW = 11;           // zoom: below it a field is a dot at its centre (a field of 60-100 ha is a few pixels)

  // ------------------------------------------------------------------------------------------- the map itself
  function create() {
    m.renderer = L.svg({padding: 0.5});
    m.map = L.map('map', {renderer: m.renderer, zoomControl: true, attributionControl: true, preferCanvas: false, zoomSnap: 0.25})
      .setView([49.6, 32.5], 7);
    m.map.attributionControl.setPrefix(false);
    m.map.zoomControl.setPosition('bottomright');
    m.map.on('click', () => { /* a click on the map, not a field: keep the card */ });
  }
  function addHatch() {       // the pattern of "no data" inside the SVG of the renderer
    const svg = m.renderer._container;
    if (!svg || svg.querySelector('#nodata')) return;
    const ns = 'http://www.w3.org/2000/svg', defs = document.createElementNS(ns, 'defs');
    defs.innerHTML = '<pattern id="nodata" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">' +
      '<rect width="6" height="6" fill="#e9e9e9"/><line x1="0" y1="0" x2="0" y2="6" stroke="#9a9a9a" stroke-width="2"/></pattern>';
    svg.insertBefore(defs, svg.firstChild);
  }
  function basemap(kind) {
    if (m.tiles) { m.map.removeLayer(m.tiles); m.tiles = null; }
    $('#map').classList.toggle('sat', kind === 'sat');
    if (kind === 'osm') m.tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors'});
    if (kind === 'sat') m.tiles = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      {maxZoom: 19, attribution: 'Imagery &copy; Esri, Maxar, Earthstar Geographics'});
    if (m.tiles) m.tiles.addTo(m.map).bringToBack();
    if (m.around) m.around.setStyle(aroundStyle(kind));
    if (m.oblasts) m.oblasts.setStyle(oblastStyle(kind));
    m.base = kind;
    oblastLabels();
  }
  const aroundStyle = k => ({color: k === 'sat' ? '#ffffff' : '#cfc8b6', weight: 0.6, opacity: k === 'sat' ? 0.35 : 0.9,
    fill: k === 'sat', fillOpacity: 0, interactive: false});
  const oblastStyle = k => ({color: k === 'sat' ? '#ffffff' : '#7d8577', weight: 1.4, dashArray: '5 4', fill: false, interactive: false,
    opacity: k === 'sat' ? 0.7 : 1});

  // Pale names of the oblasts on the scheme (OSM and the satellite image have their own), away when the contours show.
  const OBLAST_SHORT = {'Автономна Республіка Крим': 'АР Крим'};
  function makeOblastLabels(oblasts) {
    const best = {};                     // a name twice (Kyiv city is "Київська" too): the larger one
    oblasts.eachLayer(l => {
      const n = l.feature.properties.name, b = l.getBounds(), size = (b.getNorth() - b.getSouth()) * (b.getEast() - b.getWest());
      if (n === 'Севастопольська') return;
      if (!best[n] || size > best[n].size) best[n] = {l, size};
    });
    m.oblastIdx = Object.entries(best).map(([n, {l}]) => ({name: n, layer: l, rx: oblastRx(n)}));
    return L.layerGroup(Object.entries(best).map(([n, {l}]) => L.marker(l.getCenter(), {interactive: false, keyboard: false,
      icon: L.divIcon({className: 'olab', html: `<span>${esc(OBLAST_SHORT[n] || n)}</span>`, iconSize: [0, 0]})})));
  }
  // An oblast named in a question, in any case: "Полтавська / Полтавській / Полтавської ..." (and the Russian
  // "Полтавская ..."): the stem of the name before "ська" + "с(ь)к"; Crimea by "Крим". Not "Полтавщина", not a city.
  function oblastRx(n) {
    if (n.startsWith('Автономна')) return /(?<!\p{L})Крим/u;
    const [, stem, c] = n.match(/^(.*?)([сцз])ька$/) || [null, n, ''];       // Полтав|с, Вінни|ц, Запорі|з
    return new RegExp(`(?<!\\p{L})${stem}${c}[ьъ]?к`, 'iu');
  }
  const oblastsIn = q => (m.oblastIdx || []).filter(o => o.rx.test(q || ''));

  function oblastLabels() {
    if (!m.olabels) return;
    const show = (m.base || 'off') === 'off' && m.map.getZoom() < DOTS_BELOW - 1;
    if (show && !m.map.hasLayer(m.olabels)) m.olabels.addTo(m.map);
    if (!show && m.map.hasLayer(m.olabels)) m.map.removeLayer(m.olabels);
  }

  function fieldStyle(id) {
    const v = m.values[id], c = colour(devOf(v)), selected = id === m.sel, grouped = m.group.has(id);
    return {color: selected || grouped ? '#1d5fa5' : (m.base === 'sat' ? '#ffffff' : '#2d382a'), weight: selected ? 3.5 : grouped ? 2.5 : 1.3, opacity: 1,
      fillColor: c || 'url(#nodata)', fillOpacity: c ? 0.92 : 1};
  }

  async function load(me) {
    m.seq++;
    const box = $('#mapcol');
    let d;
    try { d = await json('api/map'); } catch { box.classList.add('hidden'); $('#agent').classList.remove('with-map'); return; }
    if (!d.ready || !d.fields.features.length) { box.classList.add('hidden'); $('#agent').classList.remove('with-map'); return; }
    box.classList.remove('hidden'); $('#agent').classList.add('with-map');
    if (!m.map) create();
    m.map.invalidateSize();
    [m.layer, m.around, m.oblasts, m.dots, m.olabels].forEach(l => l && m.map.removeLayer(l));
    m.meta = d.meta; m.attribution = d.attribution; m.byId = {}; m.sel = null; m.mentioned = new Set(); m.group = new Set();
    m.latest = d.latest || {};
    if (!m.started && m.latest[m.metric]) {     // the first view: the last complete decade with data
      const l = lastFullDecade(m.latest[m.metric]);
      m.year = l.year; m.decade = l.decade; m.month = Math.floor((l.decade - 1) / 3) + 1; m.started = true;
      syncControls();
    }
    m.oblasts = L.geoJSON(d.oblasts, {style: oblastStyle(m.base || 'off')}).addTo(m.map);
    m.olabels = makeOblastLabels(m.oblasts);
    m.around = L.geoJSON(d.neighbors, {style: aroundStyle(m.base || 'off')}).addTo(m.map);
    m.layer = L.geoJSON(d.fields, {
      style: f => fieldStyle(f.properties.field_id),
      onEachFeature: (f, l) => {
        const id = f.properties.field_id;
        m.byId[id] = l;
        l.bindTooltip(() => tip(id), {sticky: true, className: 'ftip'});
        l.on('click', () => select(id, false));
      }}).addTo(m.map);
    addHatch();
    m.dots = L.layerGroup(Object.entries(m.byId).map(([id, l]) => {
      const c = L.circleMarker(l.getBounds().getCenter(), {radius: 6, weight: 1.2, color: '#2d382a', fillOpacity: 0.95, fillColor: '#ccc'});
      c.bindTooltip(() => tip(id), {className: 'ftip'}); c.on('click', () => select(id)); c._fid = id; return c;
    }));
    m.map.off('zoomend', dotsByZoom).on('zoomend', dotsByZoom);
    m.map.fitBounds(m.layer.getBounds(), {paddingTopLeft: [20, 90], paddingBottomRight: [20, 170], maxZoom: 12});   // the toolbar on top, the legend below
    closeCard();
    legend();
    dotsByZoom();
    oblastLabels();
    await colourise();
  }

  function dotsByZoom() {
    oblastLabels();
    if (!m.dots) return;
    const show = m.map.getZoom() < DOTS_BELOW;
    if (show && !m.map.hasLayer(m.dots)) m.dots.addTo(m.map);
    if (!show && m.map.hasLayer(m.dots)) m.map.removeLayer(m.dots);
  }
  function dotStyle(id) {
    const v = m.values[id], c = colour(devOf(v)), selected = id === m.sel, grouped = m.group.has(id);
    return {fillColor: c || '#d0d0d0', color: selected || grouped ? '#1d5fa5' : '#2d382a', weight: selected ? 3 : grouped ? 2.5 : 1.2,
      dashArray: c ? null : '2 2', radius: grouped || selected ? 8 : 6};
  }

  function tip(id) {
    const v = m.values[id] || {}, meta = m.meta[id] || {};
    const val = v.value == null ? 'немає даних' : `${NAMES[m.metric]} ${num(v.value)} · норма ${num(v.norm)} · <b>${sign(devOf(v))}</b>`;
    return `<b>${esc(id)}</b> · ${esc(v.culture || '')}<br>${val}<br><span style="color:#5f6a58">${esc(meta.cluster || '')} · ${esc(meta.district || '')}</span>`;
  }

  async function colourise() {
    const seq = ++m.cseq, metric = m.metric, w = windowOf();
    $('#decLabel').textContent = periodLabel();
    let d;
    try { d = await json(`api/fields/values?metric=${encodeURIComponent(metric)}&date_from=${w.from}&date_to=${w.to}`); } catch { return; }
    if (seq !== m.cseq) return;                                     // a newer request won
    m.values = Object.fromEntries(d.fields.map(f => [f.field_id, f]));
    m.source = d.source; m.unit = d.unit;
    Object.keys(m.byId).forEach(id => m.byId[id].setStyle(fieldStyle(id)));
    if (m.dots) m.dots.eachLayer(c => c.setStyle(dotStyle(c._fid)));
    legend(); labels();
    if (m.sel) card(m.sel);
  }

  function legend() {
    const n = Object.keys(m.byId).length, nodata = Object.values(m.values).filter(v => v.value == null).length;
    const grp = m.group.size ? ` · <b style="color:#1d5fa5">група з відповіді: ${m.group.size}</b>` : '';
    const t = isTemp(m.metric);
    $('#legend').innerHTML = `<div>${esc(NAMES[m.metric])}: ${t ? 'різниця з нормою поля, °C' : 'відхилення від норми поля'}${m.source ? ' · ' + esc(m.source) : ''}</div>
      <div class="bar">${(t ? RDBU : BRBG).map(c => `<i style="background:${c}"></i>`).join('')}</div>
      <div class="ticks">${(t ? TSTEPS : STEPS).map(s => `<span>${s > 0 ? '+' : s < 0 ? '−' : ''}${Math.abs(s)}</span>`).join('')}<span>${t ? '°C' : '%'}</span></div>
      <div class="row"><span class="hatch"></span>немає даних${nodata ? ` (${nodata})` : ''}<span style="margin-left:auto;color:var(--muted)">полів на карті: <b>${n}</b>${grp}</span></div>
      <div class="attr">${esc(m.attribution || '')}</div>`;
  }

  function labels() {
    m.labels.forEach(l => m.map.removeLayer(l)); m.labels = [];
    for (const id of new Set([...m.mentioned, ...(m.sel ? [m.sel] : [])])) {
      const l = m.byId[id];
      if (!l) continue;
      const v = m.values[id];
      const t = L.tooltip({permanent: true, direction: 'top', className: 'flabel', offset: [0, -8], interactive: false})
        .setLatLng(l.getBounds().getCenter()).setContent(`${esc(id)} ${devOf(v) != null ? sign(devOf(v)) : ''}`);
      t.addTo(m.map); m.labels.push(t);
    }
  }

  // ------------------------------------------------------------------------------------------- a field
  function select(id, fly = true) {
    if (!m.byId[id]) return false;
    const before = m.sel;
    m.sel = id;
    [before, id].forEach(x => x && m.byId[x] && m.byId[x].setStyle(fieldStyle(x)));
    if (m.dots) m.dots.eachLayer(c => c.setStyle(dotStyle(c._fid)));
    m.byId[id].bringToFront();
    if (fly) m.map.flyToBounds(m.byId[id].getBounds(), {padding: [140, 140], maxZoom: 13, duration: 0.6});
    labels();
    card(id);
    return true;
  }
  function closeCard() {
    $('#fcard').classList.add('hidden');
    const before = m.sel; m.sel = null;
    if (before && m.byId[before]) m.byId[before].setStyle(fieldStyle(before));
    if (m.map) labels();
  }

  async function card(id) {
    const box = $('#fcard'), meta = m.meta[id] || {}, metric = m.metric, w = windowOf(), year = +w.from.slice(0, 4),
      decade = decadeOf(w.from), v = m.values[id];
    box.classList.remove('hidden');
    box.innerHTML = `<button class="x" title="закрити" aria-label="закрити">×</button><div class="h">${esc(id)}</div><div class="s">завантажую…</div>`;
    box.querySelector('.x').onclick = closeCard;
    let d;
    try { d = await json(`api/fields/${encodeURIComponent(id)}/series?metric=${encodeURIComponent(metric)}&year=${year}`); }
    catch (e) { box.querySelector('.s').textContent = e.status === 403 ? 'Немає доступу до цього поля (403).' : `Помилка: ${e.message}`; return; }
    if (id !== m.sel || metric !== m.metric || year !== m.year) return;
    const p = m.mode === 'decade' ? d.points.find(x => x.decade === decade) : v && {value: v.value, norm: v.norm, deviation_pct: v.deviation_pct, culture: v.culture};
    // the crop of the shown period, as the agent and the tooltip name it; the crops of the year in their order, when
    // there are several (soy in summer, winter wheat sown in autumn)
    const crop = (p && p.culture) || d.crop, crops = [];
    d.points.forEach(x => { if (x.culture && crops[crops.length - 1] !== x.culture) crops.push(x.culture); });
    const year_crops = [...new Set(crops)].length > 1 ? `у ${year}: ${crops.map(c => esc(c.toLowerCase())).join(' → ')}` : '';
    const dv = devOf(p, metric), cv = colour(dv, metric), dark = cv && classOf(dv, isTemp(metric) ? TSTEPS : STEPS);
    const now = p && p.value != null
      ? `${esc(NAMES[metric])} ${num(p.value)} · норма ${num(p.norm)} · <b style="color:${dark === 0 || dark === 1 ? cv : dark === 5 || dark === 6 ? cv : 'inherit'}">${sign(dv, metric)}</b>`
      : `${esc(NAMES[metric])}: ${decade < d.points[0].decade || decade > d.points.at(-1).decade ? 'декада поза сезоном графіка' : 'немає даних за цю декаду'}`;
    box.innerHTML = `<button class="x" title="закрити" aria-label="закрити">×</button>
      <div class="h">${esc(id)}${crop ? ' · ' + esc(crop.toLowerCase()) : ''}</div>
      <div class="s">${esc(meta.cluster || '')} · ${esc(meta.district || '')}${year_crops ? ' · ' + year_crops : ''}</div>
      <div class="s" style="margin-top:2px">${now} · ${esc(d.source)}</div>
      ${chart(d, w)}
      <div class="lg"><span><i></i> норма: діапазон інших років 2018–2025</span> · <span>─ середнє</span> · <span>${esc(periodLabel())}</span></div>
      <button class="askf">Запитати про це поле</button>`;
    box.querySelector('.x').onclick = closeCard;
    box.querySelector('.askf').onclick = () => {
      const when = m.mode === 'month' ? `у ${MONTHS_IN[m.month - 1]} ${m.year}`
        : m.mode === 'period' ? `за ${periodLabel()}` : `у ${['1-й', '2-й', '3-й'][(decade - 1) % 3]} декаді ${MONTHS[Math.floor((decade - 1) / 3)]} ${year}`;
      const q = `Яким був ${NAMES[metric]} на полі ${id} ${when} порівняно з нормою?`
        .replace(/^Яким був (волога|температура)/, 'Якою була $1');
      $('#question').value = q; $('#question').focus();
    };
  }

  function chart(d, w) {
    const decade = decadeOf(w.from), decTo = decadeOf(w.to);
    const P = d.points, W = 286, H = 140, L0 = 40, R0 = 8, T0 = 8, B0 = 22;
    const all = P.flatMap(p => [p.value, p.norm, p.norm_min, p.norm_max]).filter(v => v != null);
    if (!all.length) return '<div class="s" style="margin:8px 0">Немає даних за сезон.</div>';
    const lo = Math.min(0, ...all) * (Math.min(...all) < 0 ? 1.08 : 1), hi = Math.max(...all) * 1.08 || 1;
    const X = i => L0 + i * (W - L0 - R0) / (P.length - 1), Y = v => T0 + (H - T0 - B0) * (1 - (v - lo) / (hi - lo));
    const path = key => { let s = '', pen = false; P.forEach((p, i) => { if (p[key] == null) { pen = false; return; } s += `${pen ? 'L' : 'M'}${X(i).toFixed(1)},${Y(p[key]).toFixed(1)} `; pen = true; }); return s; };
    const band = P.map((p, i) => p.norm_max != null ? `${X(i).toFixed(1)},${Y(p.norm_max).toFixed(1)}` : null).filter(Boolean)
      .concat(P.map((p, i) => p.norm_min != null ? `${X(i).toFixed(1)},${Y(p.norm_min).toFixed(1)}` : null).filter(Boolean).reverse()).join(' ');
    const ticks = niceTicks(lo, hi).map(v => `<line x1="${L0}" x2="${W - R0}" y1="${Y(v)}" y2="${Y(v)}" stroke="#eef0eb"/>
      <text x="${L0 - 4}" y="${Y(v) + 3}" font-size="10" fill="#5f6a58" text-anchor="end">${v.toLocaleString('uk')}</text>`).join('');
    const months = P.map((p, i) => [p, i]).filter(([p]) => (p.decade - 1) % 6 === 0)       // every second month
      .map(([p, i]) => `<text x="${X(i)}" y="${H - 6}" font-size="10" fill="#5f6a58" text-anchor="middle">${M3[Math.floor((p.decade - 1) / 3)]}</text>`).join('');
    const i = P.findIndex(p => p.decade === decade), p = P[i], j = P.findIndex(p => p.decade === decTo);
    const span = decTo > decade && i >= 0 ? `<rect x="${X(i)}" y="${T0}" width="${X(j >= 0 ? j : P.length - 1) - X(i)}" height="${H - B0 - T0}" fill="#1d5fa5" opacity="0.08"/>` : '';
    const dot = decTo > decade ? span : p && p.value != null ? `<line x1="${X(i)}" x2="${X(i)}" y1="${T0}" y2="${H - B0}" stroke="#1d5fa5" stroke-dasharray="3 3" stroke-width="1"/>
      <circle cx="${X(i)}" cy="${Y(p.value)}" r="4.5" fill="#1d5fa5" stroke="#fff" stroke-width="1.5"/>
      <text x="${X(i) + (i > P.length * 0.7 ? -7 : 7)}" y="${Y(p.value) - 7}" font-size="11" font-weight="600" fill="#1d5fa5" text-anchor="${i > P.length * 0.7 ? 'end' : 'start'}">${num(p.value)}</text>` : '';
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="сезон поля і норма">${ticks}
      <polygon points="${band}" fill="#e4e8df"/>
      <path d="${path('norm')}" fill="none" stroke="#8a9384" stroke-width="1.3"/>
      <path d="${path('value')}" fill="none" stroke="#2f7d32" stroke-width="2.4"/>${dot}${months}
      <text x="11" y="${(H - B0) / 2 + 4}" font-size="10" fill="#5f6a58" transform="rotate(-90 11 ${(H - B0) / 2 + 4})" text-anchor="middle">${esc(AXIS[d.metric] || d.unit)}</text></svg>`;
  }
  function niceTicks(lo, hi) {
    const span = hi - lo, step0 = Math.pow(10, Math.floor(Math.log10(span / 3))), step = [1, 2, 5, 10].map(k => k * step0).find(s => span / s <= 4);
    const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(+v.toFixed(6)); return out;
  }

  // ------------------------------------------------------------------------------------------- the controls
  const ySel = $('#year');
  for (let y = 2026; y >= 2018; y--) ySel.insertAdjacentHTML('beforeend', `<option value="${y}">${y}</option>`);
  function syncControls() {
    $('#metric').value = m.metric; ySel.value = String(m.year);
    $('#mode').value = m.mode === 'month' ? 'month' : 'decade';
    const r = $('#decade');
    r.max = m.mode === 'month' ? '12' : '36'; r.value = String(m.mode === 'month' ? m.month : m.decade);
    $('#decLabel').textContent = periodLabel();
  }
  syncControls();
  const leavePeriod = () => { if (m.mode === 'period') m.mode = m.lastMode || 'decade'; };
  $('#metric').onchange = e => { m.metric = e.target.value; colourise(); };
  ySel.onchange = e => { leavePeriod(); m.year = +e.target.value; syncControls(); colourise(); };
  $('#mode').onchange = e => {
    leavePeriod();
    if (e.target.value === 'month') m.month = Math.floor((m.decade - 1) / 3) + 1; else m.decade = (m.month - 1) * 3 + 1;
    m.mode = m.lastMode = e.target.value; syncControls(); colourise();
  };
  let t = null;
  $('#decade').oninput = e => {
    leavePeriod();
    if (m.mode === 'month') m.month = +e.target.value; else m.decade = +e.target.value;
    $('#decLabel').textContent = periodLabel(); clearTimeout(t); t = setTimeout(colourise, 150);
  };
  $('#basemap').onclick = e => { const b = e.target.closest('button'); if (!b) return;
    $('#basemap').querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b)); basemap(b.dataset.b); };

  // The period of a tool call: a whole decade or month becomes that step of the controls, any other period is shown
  // as it is (the mode "period", until the controls are moved).
  function setPeriod(metric, from, to) {
    const before = JSON.stringify(windowOf()) + m.metric;
    if (metric && NAMES[metric]) m.metric = metric;
    const ok = s => s && /^\d{4}-\d{2}-\d{2}$/.test(s) && +s.slice(0, 4) >= 2018 && +s.slice(0, 4) <= 2026;
    if (ok(from)) {
      to = ok(to) && to.slice(0, 4) === from.slice(0, 4) ? to : from;
      const y = +from.slice(0, 4), mo = +from.slice(5, 7), dd = decadeOf(from);
      m.year = y; m.decade = dd; m.month = mo;
      m.lastMode = m.mode === 'period' ? m.lastMode : m.mode;
      if (from.slice(8) === '01' && to.slice(5, 7) === from.slice(5, 7) && +to.slice(8) === lastDay(y, mo)) m.mode = 'month';
      else if (decadeWindow(y, dd).from === from && decadeWindow(y, dd).to === to) m.mode = 'decade';
      else { m.mode = 'period'; m.period = {from, to}; }
    }
    syncControls();
    return JSON.stringify(windowOf()) + m.metric !== before;
  }

  function groupOf(a) {             // the fields of the key a group tool call was about (its region / district / unit)
    return Object.entries(m.meta).filter(([, f]) => (!a.region || f.region === a.region) && (!a.district || f.district === a.district)
      && (!a.unit || f.unit === a.unit)).map(([id]) => id);
  }

  // the deviations of the fields of a group answer, as a small histogram under the answer
  async function histogram(el, call) {
    const a = call.args || {}, ids = new Set(groupOf(a));
    if (!a.metric || !a.date_from || ids.size < 3) return;
    let d;
    try { d = await json(`api/fields/values?metric=${encodeURIComponent(a.metric)}&date_from=${a.date_from}&date_to=${a.date_to || a.date_from}`); } catch { return; }
    const rows = d.fields.filter(f => ids.has(f.field_id) && (!a.crop || f.culture === a.crop));
    if (rows.length < 3) return;
    const bins = new Array(8).fill(0), t = isTemp(a.metric), pal = t ? RDBU : BRBG;
    rows.forEach(f => { const dv = devOf(f, a.metric); bins[dv == null ? 7 : classOf(dv, t ? TSTEPS : STEPS)]++; });
    const max = Math.max(...bins), W = 400, H = 80, bw = W / 8;
    const labels = t ? ['≤−3', '−3…−1.5', '−1.5…−0.5', '±0.5', '0.5…1.5', '1.5…3', '≥+3', 'н/д']
      : ['≤−20', '−20…−10', '−10…−2', '±2', '+2…+10', '+10…+20', '≥+20', 'н/д'];
    const bars = bins.map((n, i) => {
      const h = max ? (H - 26) * n / max : 0, x = i * bw + 3, y = H - 14 - h;
      return `<rect x="${x}" y="${y}" width="${bw - 6}" height="${h}" fill="${i < 7 ? pal[i] : 'url(#nodatah)'}" stroke="#9a9a9a" stroke-width="${i === 3 ? 0.6 : 0}"/>` +
         (n ? `<text x="${x + (bw - 6) / 2}" y="${y - 3}" font-size="12" font-weight="600" text-anchor="middle" fill="#1f2a1c">${n}</text>` : '') +
        `<text x="${x + (bw - 6) / 2}" y="${H - 2}" font-size="10" text-anchor="middle" fill="#5f6a58">${labels[i]}</text>`;
    }).join('');
    const who = [a.unit, a.district, a.region].filter(Boolean).join(', ') || 'усі ваші поля';
    el.insertAdjacentHTML('beforeend', `<div class="hist">Відхилення від норми, ${esc(NAMES[a.metric] || a.metric)} · ${esc(who)} · полів: ${rows.length} · інтервали у ${t ? '°C' : '%'}
      <svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:460px"><defs><pattern id="nodatah" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="#e9e9e9"/><line x1="0" y1="0" x2="0" y2="6" stroke="#9a9a9a" stroke-width="2"/></pattern></defs>${bars}</svg></div>`);
  }

  // ------------------------------------------------------------------------------------------- the answer moves the map
  // The plan of the background job "Перевірити всі мої поля": the units of the key with the most fields, the last
  // complete decade of the soil moisture, one question per unit.
  window.agro.batchPlan = limit => {
    if (!m.map || !m.latest['moisture_0-20']) return null;
    const count = {};
    Object.values(m.meta).forEach(f => { if (f.unit) count[f.unit] = (count[f.unit] || 0) + 1; });
    const units = Object.keys(count).sort((a, b) => count[b] - count[a] || a.localeCompare(b, 'uk')).slice(0, limit);
    const l = lastFullDecade(m.latest['moisture_0-20']), when = `у ${['1-й', '2-й', '3-й'][(l.decade - 1) % 3]} декаді ${MONTHS[Math.floor((l.decade - 1) / 3)]} ${l.year}`;
    return {units, total: Object.keys(count).length, when,
      questions: units.map(u => `Порівняй вологу ґрунту 0–20 см полів ${u.replace(/^Мехзагін/, "Мехзагону")} ${when} з нормою`)};
  };

  document.addEventListener('agro:user', e => { m.base = m.base || 'off'; load(e.detail); });
  function showGroup() {
    const ls = [...m.group].map(id => m.byId[id]).filter(Boolean);
    if (ls.length) m.map.flyToBounds(L.featureGroup(ls).getBounds(), {padding: [60, 60], maxZoom: 11, duration: 0.6});
    Object.keys(m.byId).forEach(id => m.byId[id].setStyle(fieldStyle(id)));
    if (m.dots) m.dots.eachLayer(c => c.setStyle(dotStyle(c._fid)));
    legend();
  }
  document.addEventListener('agro:tool', async e => {     // a data tool of the answer: its metric and period on the map
    const d = e.detail, a = d.args || {};
    if (!m.map || d.status !== 'ok' || !['get_field_metric', 'get_group_metric'].includes(d.name)) return;
    const changed = setPeriod(a.metric, a.date_from, a.date_to);
    if (a.field_id) m.mentioned.add(a.field_id);
    if (d.name === 'get_group_metric') {
      if (m.sel) closeCard();
      m.group = new Set(groupOf(a));
      if (a.crop) {                     // a group of a crop: the fields with that crop in the period (as the tool counts)
        if (changed) await colourise();
        m.group = new Set([...m.group].filter(id => (m.values[id] || {}).culture === a.crop));
        showGroup(); labels();
        return;
      }
      showGroup();
    }
    if (changed) colourise(); else labels();
    if (a.field_id) select(a.field_id);
  });
  // ------------------------------------------------------------------------------------------- not the fields
  // The marks of the last answer that are not fields: the oblast of a question about the bulletins, the points of
  // the weather. Every answer removes those of the one before.
  function clearMarks() {
    [m.ohl, m.wx].forEach(l => l && m.map.removeLayer(l)); m.ohl = m.wx = null;
    if (m.wsel) { m.wsel = null; closeCard(); }
  }
  // An answer about nothing on the map: the view of the start (the default layer, the last complete decade).
  function resetView(fit = true) {
    m.group = new Set(); m.mentioned = new Set(); closeCard();
    if (fit && m.layer) m.map.flyToBounds(m.layer.getBounds(), {paddingTopLeft: [20, 90], paddingBottomRight: [20, 170], maxZoom: 12, duration: 0.6});
    m.metric = 'moisture_0-20'; m.mode = 'decade';
    if (m.latest[m.metric]) { const l = lastFullDecade(m.latest[m.metric]); m.year = l.year; m.decade = l.decade; m.month = Math.floor((l.decade - 1) / 3) + 1; }
    syncControls();
    Object.keys(m.byId).forEach(id => m.byId[id].setStyle(fieldStyle(id)));
    if (m.dots) m.dots.eachLayer(c => c.setStyle(dotStyle(c._fid)));
    colourise();
  }
  // The period of a bulletin ("2023-07-d3" a decade, "2024-09" a month) -> the same period of the fields.
  function periodOfDoc(p) {
    const x = /^(\d{4})-(\d{2})(?:-d([123]))?$/.exec(p || '');
    if (!x) return null;
    const y = +x[1], mo = +x[2];
    if (x[3]) return decadeWindow(y, (mo - 1) * 3 + +x[3]);
    return {from: `${y}-${pad(mo)}-01`, to: `${y}-${pad(mo)}-${lastDay(y, mo)}`};
  }
  function showOblasts(list, fly) {
    m.ohl = L.featureGroup(list.map(o => L.geoJSON(o.layer.feature, {interactive: false,
      style: {color: '#1d5fa5', weight: 3, fill: true, fillColor: '#1d5fa5', fillOpacity: 0.06}}))).addTo(m.map);
    m.ohl.bringToBack();
    if (fly) m.map.flyToBounds(m.ohl.getBounds(), {padding: [40, 40], maxZoom: 9, duration: 0.6});
  }
  function showWeather(list) {
    m.wx = L.featureGroup(list.map(s => {
      const c = L.circleMarker([s.latitude, s.longitude], {radius: 9, weight: 2.5, color: '#fff', fillColor: '#2f6fa8', fillOpacity: 1});
      const sum = (s.summary || {}).precipitation_sum_mm;
      c.bindTooltip(`💧 ${esc(s.place || '')}${sum != null ? ` · ${s.forecast ? 'прогноз ' : ''}${String(sum)} мм` : ''}`,
        {permanent: true, direction: 'right', offset: [10, 0], className: 'flabel'});
      c.on('click', () => weatherCard(s));
      return c;
    })).addTo(m.map);
    m.map.flyToBounds(m.wx.getBounds(), {padding: [80, 80], maxZoom: 9, duration: 0.6});
  }
  // The card of a point of the weather: the numbers only, the chart is in the answer.
  function weatherCard(s) {
    closeCard(); m.wsel = s;
    const box = $('#fcard'), sm = s.summary || {}, n = v => v == null ? '—' : String(Math.round(v * 10) / 10);
    box.classList.remove('hidden');
    box.innerHTML = `<button class="x" title="закрити" aria-label="закрити">×</button>
      <div class="h">💧 ${esc(s.place || '')}</div>
      <div class="s">${s.forecast ? 'прогноз' : 'погода'} у точці ${s.latitude.toFixed(2)}, ${s.longitude.toFixed(2)} · ${esc(s.period || '')}</div>
      <div class="s" style="margin-top:4px;color:var(--text)">опади: <b>${n(sm.precipitation_sum_mm)} мм</b>${sm.t_mean != null ? ` · t сер. ${n(sm.t_mean)} °C` : ''}${sm.t_min != null ? ` (мін ${n(sm.t_min)} / макс ${n(sm.t_max)})` : ''} · ${esc(s.source || 'Open-Meteo')}</div>
      <div class="lg">одна точка, не вся область: для області — бюлетені</div>`;
    box.querySelector('.x').onclick = () => { m.wsel = null; closeCard(); };
  }

  document.addEventListener('agro:answer', e => {         // the fields the text names
    if (!m.map) return;
    clearMarks();
    const d = e.detail, hasData = (d.tools || []).some(c => c.status === 'ok' && ['get_field_metric', 'get_group_metric'].includes(c.name));
    const obl = oblastsIn(d.question), weather = d.weather || [];
    if (!hasData) {
      if (obl.length && !weather.length) {
        const doc = (d.docs || [])[0], w = doc && periodOfDoc(doc.period || (/\d{4}-\d{2}(?:-d[123])?$/.exec(doc.doc_id) || [])[0]);
        m.group = new Set(); m.mentioned = new Set(); closeCard();
        if (w) { setPeriod('moisture_0-20', w.from, w.to); colourise(); } else resetView(false);
        showOblasts(obl, true);
      } else resetView(!weather.length);
      if (weather.length) showWeather(weather);
      return;
    }
    if (obl.length) showOblasts(obl, false);
    const groups = (e.detail.tools || []).filter(c => c.name === 'get_group_metric' && c.status === 'ok');
    const g = e.detail.main?.name === 'get_group_metric' ? e.detail.main : groups[groups.length - 1];
    if (g && e.detail.el) histogram(e.detail.el, g);
    e.detail.el?.querySelectorAll('a.fid').forEach(a => {
      if (m.byId[a.dataset.f]) return;
      const s = document.createElement('span');
      s.className = 'fnone'; s.textContent = a.textContent; s.title = 'поля немає серед ваших: воно іншого кластера';
      a.replaceWith(s);
    });
    const ids = (e.detail.fields || []).filter(id => m.byId[id]);
    ids.forEach(id => m.mentioned.add(id));
    labels();
    if (ids.length && !m.sel) select(ids[0]);
  });
  document.addEventListener('agro:field', e => { if (!select(e.detail.field_id)) window.agro.toast?.(`${e.detail.field_id}: поля немає серед ваших`); });
  document.addEventListener('agro:newchat', () => { m.mentioned = new Set(); m.group = new Set(); if (m.map) { clearMarks(); resetView(); } });
  basemap('off');
})();
