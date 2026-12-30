/* 3Track v3.3 PWA — 전 시장 동적 스캔(FULL) + 15분 FAST 스캔
 * - data/latest.json (최근 스캔) + data/latest_full.json (마지막 FULL 스캔)을 읽어 카드로 표시
 * - 시장 탭 · 검색 · ⭐BB하단 A+ 필터 · 🔥후보만 보기 · TP/SL 프리셋 전환
 * - 관심종목 추가/제거 · 알림 ON/OFF · ⚠ 주의 메모 (localStorage) + Export/Import JSON
 */
(function () {
  'use strict';

  var MARKET_LABEL = { crypto: '코인', krx: '국장', us: '미장' };
  var CANDIDATE = { aplus: true, pass: true, live: true, coin_long: true, coin_short: true };
  var LS = {
    preset: 't3_preset',
    onlyAplus: 't3_only_aplus',
    onlyCandidates: 't3_only_candidates',
    added: 't3_added',
    removed: 't3_removed',
    alert: 't3_alert_override',
    notes: 't3_notes'
  };
  var SS = { tab: 't3_market_tab' };

  var VIA_LABEL = {
    'crypto:$5M+': '코인 $5M+',
    'krx_universe': '국장 풀',
    'seed': '미장 시드',
    'naver:marketValue': '네이버 시총',
    'naver:up': '네이버 급등',
    'screener:most_actives': '미장 활발',
    'screener:day_gainers': '미장 급등',
    'screener:day_losers': '미장 급락',
    'screener:small_cap_gainers': '미장 소형급등',
    'screener:undervalued_growth_stocks': '미장 저평가성장'
  };

  var state = {
    latest: null,
    latestFull: null,
    loadError: null,
    market: 'all',
    query: '',
    onlyAplus: false,
    onlyCandidates: true,
    edit: false,
    preset: '7/3.5',
    presetInit: false,
    added: [],
    removed: [],
    alertOverride: {},
    notes: {}
  };

  var $ = function (id) { return document.getElementById(id); };

  // ───────────── 저장소 ─────────────
  function storeGet(kind, key, fallback) {
    try {
      var s = kind === 'ls' ? window.localStorage : window.sessionStorage;
      var raw = s.getItem(key);
      if (raw === null || raw === undefined) return fallback;
      var v = JSON.parse(raw);
      return v === null || v === undefined ? fallback : v;
    } catch (e) {
      return fallback;
    }
  }
  function storeSet(kind, key, val) {
    try {
      var s = kind === 'ls' ? window.localStorage : window.sessionStorage;
      s.setItem(key, JSON.stringify(val));
    } catch (e) { /* 저장소를 못 쓰는 모드(사파리 비공개 등)는 무시 */ }
  }
  function persist() {
    storeSet('ls', LS.preset, state.preset);
    storeSet('ls', LS.onlyAplus, state.onlyAplus);
    storeSet('ls', LS.onlyCandidates, state.onlyCandidates);
    storeSet('ls', LS.added, state.added);
    storeSet('ls', LS.removed, state.removed);
    storeSet('ls', LS.alert, state.alertOverride);
    storeSet('ls', LS.notes, state.notes);
  }

  // ───────────── 표기 ─────────────
  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function marketLabel(m) { return MARKET_LABEL[m] || m || ''; }
  function fmtPrice(v, market) {
    if (!isNum(v)) return '—';
    if (market === 'krx') return Math.round(v).toLocaleString('ko-KR') + '원';
    if (market === 'us') return '$' + v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    var a = Math.abs(v);
    var s;
    if (a >= 1000) s = v.toLocaleString('en-US', { maximumFractionDigits: 0 });
    else if (a >= 100) s = v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    else if (a >= 1) s = v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    else s = v.toFixed(4);
    return '$' + s;
  }
  function fmtUsdCompact(v) {
    if (!isNum(v)) return '—';
    if (v >= 1e9) return '$' + (v / 1e9).toFixed(1) + 'B';
    if (v >= 1e6) return '$' + (v / 1e6).toFixed(1) + 'M';
    if (v >= 1e3) return '$' + (v / 1e3).toFixed(0) + 'K';
    return '$' + Math.round(v);
  }
  function fmtSigned(v, digits) {
    if (!isNum(v)) return '—';
    var s = v.toFixed(digits);
    return (v > 0 ? '+' : '') + s;
  }
  function shortMd(d) {
    if (!d || String(d).length < 10) return String(d || '');
    return String(d).slice(5, 7) + '/' + String(d).slice(8, 10);
  }
  function shortTime(s) {
    var m = String(s || '').match(/(\d{1,2}:\d{2})/);
    return m ? m[1] : String(s || '');
  }
  function viaLabel(via) {
    if (!via) return '';
    var parts = String(via).split('+').filter(function (p) { return p && p !== 'watchlist'; });
    var labels = parts.map(function (p) { return VIA_LABEL[p] || p; });
    if (labels.length > 2) labels = labels.slice(0, 2).concat(['외 ' + (labels.length - 2)]);
    return labels.join(', ');
  }
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  // ───────────── 프리셋 ─────────────
  function presetNames() {
    var s = (state.latest && state.latest.settings) || {};
    var keys = Object.keys(s.presets || {});
    return keys.length ? keys : ['7/3.5', '10/5'];
  }
  function presetInfo(name) {
    var s = (state.latest && state.latest.settings) || {};
    var p = (s.presets || {})[name];
    if (p) return p;
    if (name === '10/5') return { tp_pct: 10, sl_pct: 5 };
    return { tp_pct: 7, sl_pct: 3.5 };
  }
  function presetLabel(name) {
    var p = presetInfo(name);
    return '+' + p.tp_pct + '% / -' + p.sl_pct + '%';
  }
  function tpslFor(it, preset) {
    if (it.tp_sl && it.tp_sl[preset]) return it.tp_sl[preset];
    if (isNum(it.ote)) {
      var p = presetInfo(preset);
      return { tp: it.ote * (1 + p.tp_pct / 100), sl: it.ote * (1 - p.sl_pct / 100) };
    }
    return null;
  }

  // ───────────── 관심종목(서버 + 로컬) ─────────────
  function baseWatchlist() {
    return ((state.latest && state.latest.watchlist) || []).slice();
  }
  function hasOwn(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }

  function effectiveWatchlist() {
    var out = [];
    var seen = {};
    baseWatchlist().forEach(function (w) {
      if (state.removed.indexOf(w.symbol) !== -1) return;
      var e = {
        symbol: w.symbol, name: w.name || w.symbol, market: w.market,
        alert: hasOwn(state.alertOverride, w.symbol) ? !!state.alertOverride[w.symbol] : (w.alert !== false),
        note: hasOwn(state.notes, w.symbol) ? state.notes[w.symbol] : (w.note || ''),
        local: false
      };
      out.push(e);
      seen[w.symbol] = true;
    });
    state.added.forEach(function (a) {
      if (!a || !a.symbol || seen[a.symbol]) return;
      if (state.removed.indexOf(a.symbol) !== -1) return;
      var e = {
        symbol: a.symbol, name: a.name || a.symbol, market: a.market,
        alert: hasOwn(state.alertOverride, a.symbol) ? !!state.alertOverride[a.symbol] : (a.alert !== false),
        note: hasOwn(state.notes, a.symbol) ? state.notes[a.symbol] : (a.note || ''),
        local: true
      };
      out.push(e);
      seen[a.symbol] = true;
    });
    return out;
  }

  // 스캔 결과 rows: 최신 스캔(latest) + 직전 FULL 스캔(latest_full) 병합
  //  - 최신이 FULL이면 latest.rows만
  //  - 최신이 FAST면 FULL에서 발굴된 종목(rows)을 유지하고, 최신 스캔 종목은 최신 값으로 덮어쓴다
  function rowsMap() {
    var map = {};
    var latest = state.latest;
    var full = state.latestFull;
    if (latest && latest.mode !== 'full' && full && full.rows && full.rows.length) {
      var fullTime = full.generated_at_kst || full.generated_at || '';
      full.rows.forEach(function (r) {
        var c = Object.assign({}, r);
        c._fullTime = fullTime;
        map[r.symbol] = c;
      });
    }
    if (latest && latest.rows) {
      latest.rows.forEach(function (r) {
        var c = Object.assign({}, r);
        c._fullTime = null;
        map[r.symbol] = c;
      });
    }
    return map;
  }

  function buildItems() {
    var rows = rowsMap();
    var wm = {};
    effectiveWatchlist().forEach(function (w) { wm[w.symbol] = w; });
    var out = [];
    var seen = {};
    Object.keys(rows).forEach(function (sym) {
      if (state.removed.indexOf(sym) !== -1) return;
      var r = rows[sym];
      var w = wm[sym];
      var copy = Object.assign({}, r);
      copy.watchlist = !!(r.watchlist || w);
      copy.alert = hasOwn(state.alertOverride, sym)
        ? !!state.alertOverride[sym]
        : (r.alert !== false && (!w || w.alert !== false));
      copy.note = hasOwn(state.notes, sym) ? state.notes[sym] : ((w && w.note) ? w.note : (r.note || ''));
      copy.local = !!(w && w.local);
      out.push(copy);
      seen[sym] = true;
    });
    // 관심종목인데 아직 스캔 rows에 없는 종목(로컬 추가 직후 등)
    effectiveWatchlist().forEach(function (w) {
      if (seen[w.symbol]) return;
      out.push({
        symbol: w.symbol, name: w.name, market: w.market, market_label: marketLabel(w.market),
        price: null, ote: null, gap_pct: null, rsi: null, v515: null,
        status: 'pending', status_label: '⏳ 다음 스캔 대기',
        badges: [{ t: '⏳ 다음 스캔 대기', k: 'pending' }],
        alert: w.alert, note: w.note, watchlist: true, local: w.local, in_zone: false, tp_sl: {}
      });
    });
    return out;
  }

  var STATUS_ORDER = {
    aplus: 0, pass: 1, coin_long: 2, coin_short: 2, live: 3, coin_against: 4,
    blocked: 5, waiting: 6, broken: 7, pending: 8, nodata: 9
  };
  function sortItems(a, b) {
    var oa = STATUS_ORDER[a.status] === undefined ? 20 : STATUS_ORDER[a.status];
    var ob = STATUS_ORDER[b.status] === undefined ? 20 : STATUS_ORDER[b.status];
    if (oa !== ob) return oa - ob;
    var ga = isNum(a.gap_pct) ? Math.abs(a.gap_pct) : 9999;
    var gb = isNum(b.gap_pct) ? Math.abs(b.gap_pct) : 9999;
    if (ga !== gb) return ga - gb;
    return String(a.name).localeCompare(String(b.name), 'ko');
  }

  function visibleItems() {
    var q = state.query.trim().toLowerCase();
    return buildItems().filter(function (it) {
      if (state.market !== 'all' && it.market !== state.market) return false;
      if (state.onlyAplus && it.status !== 'aplus') return false;
      if (state.onlyCandidates && !CANDIDATE[it.status]) return false;
      if (q) {
        var hay = (String(it.name || '') + ' ' + String(it.symbol || '') + ' ' + String(it.sector || '')).toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    }).sort(sortItems);
  }

  // ───────────── 동작 ─────────────
  function toggleAlert(symbol, nextValue) {
    state.alertOverride[symbol] = !!nextValue;
    persist();
    render();
  }

  function removeSymbol(it) {
    if (state.added.some(function (a) { return a.symbol === it.symbol; })) {
      state.added = state.added.filter(function (a) { return a.symbol !== it.symbol; });
    } else if (state.removed.indexOf(it.symbol) === -1) {
      state.removed.push(it.symbol);
    }
    persist();
    render();
  }

  function openNoteEditor(it, card) {
    if (card.querySelector('.note-editor')) return;
    var wrap = el('div', 'note-editor');
    var input = el('input');
    input.type = 'text';
    input.value = it.note || '';
    input.placeholder = '⚠ 주의 메모 (예: 블록딜 312억·실적 D-1)';
    input.maxLength = 120;
    input.setAttribute('aria-label', '주의 메모');
    var save = el('button', 'mini-btn', '저장');
    save.type = 'button';
    var cancel = el('button', 'mini-btn', '취소');
    cancel.type = 'button';
    wrap.appendChild(input);
    wrap.appendChild(save);
    wrap.appendChild(cancel);
    card.appendChild(wrap);
    try { input.focus(); } catch (e) {}
    save.addEventListener('click', function () {
      state.notes[it.symbol] = input.value.trim();
      persist();
      render();
    });
    cancel.addEventListener('click', function () { wrap.remove(); });
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        save.click();
      }
    });
  }

  function normalizeSymbol(raw, market) {
    var s = String(raw || '').trim().toUpperCase().replace(/\s+/g, '');
    if (market === 'crypto' && s && s.indexOf('-') === -1 && !/USDT$/.test(s) && !/USDC$/.test(s)) s = s + 'USDT';
    return s;
  }

  function showHint(text) {
    var p = $('pendingHint');
    if (!text) { p.hidden = true; p.textContent = ''; return; }
    p.textContent = text;
    p.hidden = false;
  }

  function buildExportJson() {
    var s = (state.latest && state.latest.settings) || {};
    var out = { settings: s, crypto: [], krx: [], us: [] };
    effectiveWatchlist().forEach(function (w) {
      if (!out[w.market]) return;
      out[w.market].push({
        symbol: w.symbol,
        name: w.name,
        alert: w.alert !== false,
        note: w.note || ''
      });
    });
    return out;
  }

  function applyImport(d) {
    if (!d || typeof d !== 'object') throw new Error('형식이 올바르지 않습니다');
    var lists = { crypto: d.crypto || [], krx: d.krx || [], us: d.us || [] };
    var imported = [];
    ['crypto', 'krx', 'us'].forEach(function (mk) {
      lists[mk].forEach(function (e) {
        if (e && e.symbol) {
          imported.push({
            symbol: String(e.symbol).trim(),
            name: String(e.name || e.symbol).trim(),
            market: mk,
            alert: e.alert !== false,
            note: String(e.note || '').trim(),
            local: true
          });
        }
      });
    });
    if (!imported.length) throw new Error('종목이 비어 있습니다');
    var base = {};
    baseWatchlist().forEach(function (w) { base[w.symbol] = w; });
    var impBy = {};
    imported.forEach(function (e) { impBy[e.symbol] = e; });
    state.removed = Object.keys(base).filter(function (sym) { return !impBy[sym]; });
    state.added = imported.filter(function (e) { return !base[e.symbol]; });
    var alerts = {};
    var notes = {};
    imported.forEach(function (e) {
      var baseAlert = base[e.symbol] ? base[e.symbol].alert !== false : true;
      if (e.alert !== baseAlert) alerts[e.symbol] = e.alert;
      var baseNote = base[e.symbol] ? (base[e.symbol].note || '') : '';
      if (e.note !== baseNote) notes[e.symbol] = e.note;
    });
    state.alertOverride = alerts;
    state.notes = notes;
    persist();
    render();
  }

  // ───────────── 카드 ─────────────
  function metric(k, v, cls) {
    var box = el('div', 'metric');
    box.appendChild(el('span', 'k', k));
    box.appendChild(el('span', 'v' + (cls ? ' ' + cls : ''), v));
    return box;
  }

  function buildCard(it) {
    var card = el('article', 'card');

    var head = el('div', 'card-head');
    var dotrow = el('div', 'dotrow');
    dotrow.appendChild(el('i', 'dot blue'));
    dotrow.appendChild(el('span', 'sym', it.name));
    dotrow.appendChild(el('span', 'bar', '|'));
    dotrow.appendChild(el('i', 'dot red'));
    dotrow.appendChild(el('span', 'px', fmtPrice(it.price, it.market)));
    dotrow.appendChild(el('span', 'bar', '|'));
    dotrow.appendChild(el('i', 'dot green'));
    dotrow.appendChild(el('span', 'ote', isNum(it.ote) ? fmtPrice(it.ote, it.market) : '대기'));
    head.appendChild(dotrow);

    var bell = el('button', 'icon-btn bell' + (it.alert ? ' on' : ''), it.alert ? '🔔' : '🔕');
    bell.type = 'button';
    bell.title = it.alert ? '알림 켜짐 — 누르면 끄기' : '알림 꺼짐 — 누르면 켜기';
    bell.setAttribute('aria-label', bell.title);
    bell.setAttribute('aria-pressed', it.alert ? 'true' : 'false');
    bell.addEventListener('click', function () { toggleAlert(it.symbol, !it.alert); });
    head.appendChild(bell);
    card.appendChild(head);

    var badges = el('div', 'badges');
    if (it.watchlist) badges.appendChild(el('span', 'badge b-watch', '★ 관심종목'));
    (it.badges || []).forEach(function (b) {
      badges.appendChild(el('span', 'badge b-' + b.k, b.t));
    });
    if (it.local) badges.appendChild(el('span', 'badge b-local', '로컬 추가 · config 반영 전'));
    card.appendChild(badges);

    var m = el('div', 'metrics');
    m.appendChild(metric('괴리', isNum(it.gap_pct) ? fmtSigned(it.gap_pct, 1) + '%' : '—'));
    m.appendChild(metric('RSI', isNum(it.rsi) ? it.rsi.toFixed(1) : '—', isNum(it.rsi) ? (it.rsi <= 30 ? 'cyan' : (it.rsi >= 70 ? 'bad' : '')) : ''));
    m.appendChild(metric('v5/15', isNum(it.v515) ? fmtSigned(it.v515, 1) + '%' : '—', isNum(it.v515) && it.v515 >= 10 ? 'good' : ''));
    card.appendChild(m);

    var t = tpslFor(it, state.preset);
    if (t) {
      var tr = el('div', 'tpsl');
      tr.appendChild(el('span', 'tp', 'TP ' + fmtPrice(t.tp, it.market)));
      tr.appendChild(el('span', 'sep', '·'));
      tr.appendChild(el('span', 'sl', 'SL ' + fmtPrice(t.sl, it.market)));
      tr.appendChild(el('span', 'tag', presetLabel(state.preset)));
      card.appendChild(tr);
    }

    var meta = [];
    if (it._fullTime) meta.push('FULL ' + shortTime(it._fullTime) + ' 기준');
    if (it.market === 'crypto') {
      if (it.direction) meta.push('4H ' + (it.direction === 'LONG' ? '롱' : '숏') + ' 스윙');
      if (it.swing_date) meta.push('기준 ' + shortMd(it.swing_date));
      if (isNum(it.ote_1h)) meta.push('1H 0.705 ' + fmtPrice(it.ote_1h, it.market));
      if (isNum(it.funding_rate)) meta.push('FR ' + (it.funding_rate * 100).toFixed(4) + '%');
      if (isNum(it.turnover24h)) meta.push('24h 거래대금 ' + fmtUsdCompact(it.turnover24h));
    } else {
      if (it.spike && it.spike.date) meta.push('기준봉 ' + shortMd(it.spike.date) + ' (' + fmtSigned(it.spike.chg_pct, 1) + '%)');
      if (isNum(it.spike_age)) meta.push('D+' + it.spike_age);
    }
    if (it.sector) meta.push(it.sector);
    if (!it.watchlist && it.via) {
      var vl = viaLabel(it.via);
      if (vl) meta.push('발굴 ' + vl);
    }
    if (it.wave_contraction) meta.push('파동축소');
    if (isNum(it.change_pct)) meta.push('등락 ' + fmtSigned(it.change_pct, 1) + '%');
    if (it.asof) meta.push('기준일 ' + shortMd(it.asof));
    if (meta.length) card.appendChild(el('div', 'meta', meta.join(' · ')));

    if (it.note) card.appendChild(el('div', 'note', '⚠ ' + it.note));

    if (state.edit) {
      var act = el('div', 'card-actions');
      var memoBtn = el('button', 'mini-btn', '⚠ 메모 수정');
      memoBtn.type = 'button';
      memoBtn.addEventListener('click', function () { openNoteEditor(it, card); });
      act.appendChild(memoBtn);
      var rmBtn = el('button', 'mini-btn danger', '✕ 관심종목 제거');
      rmBtn.type = 'button';
      rmBtn.addEventListener('click', function () { removeSymbol(it); });
      act.appendChild(rmBtn);
      card.appendChild(act);
    }
    return card;
  }

  // ───────────── 렌더 ─────────────
  function updateStamp() {
    var stamp = $('stamp');
    var latest = state.latest;
    if (!latest) {
      stamp.textContent = state.loadError ? '데이터를 불러오지 못했습니다' : '불러오는 중…';
      return;
    }
    var gen = latest.generated_ts ? latest.generated_ts * 1000 : Date.parse(latest.generated_at || '');
    var rel = '';
    if (gen) {
      var mins = Math.max(0, Math.round((Date.now() - gen) / 60000));
      rel = mins < 1 ? '방금' : (mins < 60 ? mins + '분 전' : Math.floor(mins / 60) + '시간 ' + (mins % 60) + '분 전');
    }
    stamp.textContent = '스캔 ' + (latest.generated_at_kst || latest.generated_at || '') + (rel ? ' · ' + rel : '');
  }

  function scanLine(obj) {
    var sc = (obj && obj.scan) || {};
    var mode = sc.mode || (obj && obj.mode) || '?';
    var counts = sc.scanned || {};
    var exc = sc.excluded || {};
    var t = shortTime(obj && obj.generated_at_kst);
    return '스캔 모드: ' + String(mode).toUpperCase() + (t ? ' (' + t + ')' : '') +
      ' / 코인 ' + (counts.crypto || 0).toLocaleString('ko-KR') +
      ' · 국장 ' + (counts.krx || 0).toLocaleString('ko-KR') +
      ' · 미장 ' + (counts.us || 0).toLocaleString('ko-KR') +
      ' · BB중단 위 제외 ' + (exc.bb_above_mid || 0).toLocaleString('ko-KR');
  }

  function renderScanMeta() {
    var box = $('scanMeta');
    if (!box) return;
    var lines = [];
    if (state.latest) {
      lines.push(scanLine(state.latest));
      var full = state.latestFull;
      if (state.latest.mode !== 'full' && full && full.scan) {
        lines.push('최근 FULL ' + scanLine(full).replace('스캔 모드: FULL ', ''));
      }
    }
    box.textContent = lines.join('\n');
    box.style.whiteSpace = 'pre-line';
  }

  function renderBanner() {
    var banner = $('banner');
    var latest = state.latest;
    var msgs = [];
    var warn = [];
    if (state.loadError) msgs.push('⚠ 데이터를 불러오지 못했습니다 (' + state.loadError + '). 이전에 받아 둔 데이터를 보여 주고 있어요.');
    if (latest) {
      var gen = latest.generated_ts ? latest.generated_ts * 1000 : Date.parse(latest.generated_at || '');
      if (gen && Date.now() - gen > 50 * 60000) {
        msgs.push('⚠ 마지막 스캔이 ' + Math.round((Date.now() - gen) / 60000) + '분 전입니다. GitHub Actions의 「3Track v3.3 스캔」 워크플로가 도는지 확인하세요.');
      }
      var w = latest.warnings || [];
      if (w.length) warn.push('ℹ ' + w.slice(0, 3).join(' / ') + (w.length > 3 ? ' 외 ' + (w.length - 3) + '건' : ''));
    }
    var all = msgs.concat(warn);
    if (all.length) {
      banner.textContent = all.join('\n');
      banner.style.whiteSpace = 'pre-line';
      banner.hidden = false;
      banner.classList.toggle('info', msgs.length === 0);
    } else {
      banner.hidden = true;
    }
  }

  function renderMarketNotes() {
    var box = $('marketNotes');
    box.innerHTML = '';
    var mk = (state.latest && state.latest.markets) || {};
    ['crypto', 'krx', 'us'].forEach(function (k) {
      var m = mk[k];
      if (!m) return;
      var div = el('div', 'mnote');
      div.appendChild(el('b', null, m.label || marketLabel(k)));
      div.appendChild(document.createTextNode(m.note || ''));
      box.appendChild(div);
    });
  }

  function render() {
    updateStamp();
    renderScanMeta();
    renderBanner();
    renderMarketNotes();

    var list = $('list');
    list.innerHTML = '';
    var items = visibleItems();
    items.forEach(function (it) { list.appendChild(buildCard(it)); });
    var empty = $('empty');
    if (items.length === 0) {
      empty.hidden = false;
      empty.textContent = state.onlyCandidates
        ? '지금 조건을 통과한 후보가 없습니다. 🔥 후보만 칩을 끄면 전체 스캔 종목이 보입니다.'
        : '조건에 맞는 종목이 없습니다.';
    } else {
      empty.hidden = true;
    }

    var aplusBtn = $('aplusBtn');
    aplusBtn.classList.toggle('on', state.onlyAplus);
    aplusBtn.setAttribute('aria-pressed', state.onlyAplus ? 'true' : 'false');

    var candBtn = $('candBtn');
    if (candBtn) {
      candBtn.classList.toggle('on', state.onlyCandidates);
      candBtn.setAttribute('aria-pressed', state.onlyCandidates ? 'true' : 'false');
      candBtn.textContent = state.onlyCandidates ? '🔥 후보만 (ON)' : '🔥 후보만';
    }

    $('presetBtn').textContent = '🎯 ' + presetLabel(state.preset);
    $('presetBtn').setAttribute('aria-pressed', presetNames().length > 1 ? 'true' : 'false');

    var editBtn = $('editBtn');
    editBtn.classList.toggle('on', state.edit);
    editBtn.setAttribute('aria-pressed', state.edit ? 'true' : 'false');
    $('editPanel').hidden = !state.edit;

    var tabs = document.querySelectorAll('#marketTabs .tab');
    Array.prototype.forEach.call(tabs, function (t) {
      var on = t.getAttribute('data-market') === state.market;
      t.classList.toggle('active', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }

  // ───────────── 데이터 로드 ─────────────
  function initPresetFromData() {
    var s = (state.latest && state.latest.settings) || {};
    var names = Object.keys(s.presets || {});
    if (!names.length) return;
    if (names.indexOf(state.preset) === -1) state.preset = s.default_preset && names.indexOf(s.default_preset) !== -1 ? s.default_preset : names[0];
  }

  function fetchJson(url) {
    return fetch(url + (url.indexOf('?') === -1 ? '?t=' : '&t=') + Date.now(), { cache: 'no-store' })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json();
      });
  }

  function loadData(force) {
    var jobs = [fetchJson('./data/latest.json')];
    jobs.push(fetchJson('./data/latest_full.json').catch(function () { return null; }));
    return Promise.all(jobs)
      .then(function (res) {
        state.latest = res[0];
        state.latestFull = res[1];
        state.loadError = null;
        if (!state.presetInit) { initPresetFromData(); state.presetInit = true; }
        render();
      })
      .catch(function (err) {
        state.loadError = (err && err.message) ? err.message : '네트워크 오류';
        render();
      });
  }

  // ───────────── 초기화 ─────────────
  function init() {
    state.preset = storeGet('ls', LS.preset, '7/3.5');
    state.onlyAplus = !!storeGet('ls', LS.onlyAplus, false);
    state.onlyCandidates = storeGet('ls', LS.onlyCandidates, true) !== false;
    state.added = storeGet('ls', LS.added, []);
    state.removed = storeGet('ls', LS.removed, []);
    state.alertOverride = storeGet('ls', LS.alert, {});
    state.notes = storeGet('ls', LS.notes, {});
    if (!Array.isArray(state.added)) state.added = [];
    if (!Array.isArray(state.removed)) state.removed = [];
    if (!state.alertOverride || typeof state.alertOverride !== 'object') state.alertOverride = {};
    if (!state.notes || typeof state.notes !== 'object') state.notes = {};
    var savedTab = storeGet('ss', SS.tab, 'all');
    if (['all', 'crypto', 'krx', 'us'].indexOf(savedTab) === -1) savedTab = 'all';
    state.market = savedTab;

    // 탭
    Array.prototype.forEach.call(document.querySelectorAll('#marketTabs .tab'), function (t) {
      t.addEventListener('click', function () {
        state.market = t.getAttribute('data-market') || 'all';
        storeSet('ss', SS.tab, state.market);
        render();
      });
    });

    // 검색
    $('search').addEventListener('input', function (ev) {
      state.query = ev.target.value || '';
      render();
    });

    // 칩
    $('aplusBtn').addEventListener('click', function () {
      state.onlyAplus = !state.onlyAplus;
      persist();
      render();
    });
    var candBtn = $('candBtn');
    if (candBtn) {
      candBtn.addEventListener('click', function () {
        state.onlyCandidates = !state.onlyCandidates;
        persist();
        render();
      });
    }
    $('presetBtn').addEventListener('click', function () {
      var names = presetNames();
      var idx = names.indexOf(state.preset);
      state.preset = names[(idx + 1) % names.length];
      persist();
      render();
    });
    $('editBtn').addEventListener('click', function () {
      state.edit = !state.edit;
      if (state.edit) showHint(null);
      render();
    });

    // 새로고침
    $('refreshBtn').addEventListener('click', function () { loadData(true); });

    // 관심종목 추가
    $('addForm').addEventListener('submit', function (ev) {
      ev.preventDefault();
      var symbol = normalizeSymbol($('addSymbol').value, $('addMarket').value);
      if (!symbol) return;
      var market = $('addMarket').value;
      if (market === 'krx' && !/\.(KS|KQ)$/i.test(symbol)) {
        showHint('국장 티커는 6자리코드.KS(코스피) 또는 .KQ(코스닥)로 적어 주세요. 예: 005930.KS');
        return;
      }
      var exists = effectiveWatchlist().some(function (w) { return w.symbol === symbol; });
      if (exists) {
        showHint('이미 관심종목에 있습니다: ' + symbol);
        return;
      }
      state.removed = state.removed.filter(function (s) { return s !== symbol; });
      state.added.push({
        symbol: symbol,
        name: $('addName').value.trim() || symbol,
        market: market,
        alert: true,
        note: $('addNote').value.trim()
      });
      persist();
      $('addForm').reset();
      render();
      showHint(symbol + ' 추가됨 — 아래 「내보내기」로 받은 watchlist.json을 config/watchlist.json에 덮어쓰면 다음 스캔부터 반영됩니다.');
    });

    // 내보내기
    $('exportBtn').addEventListener('click', function () {
      var data = JSON.stringify(buildExportJson(), null, 2) + '\n';
      var blob = new Blob([data], { type: 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'watchlist.json';
      document.body.appendChild(a);
      a.click();
      setTimeout(function () {
        try { document.body.removeChild(a); } catch (e) {}
        try { URL.revokeObjectURL(url); } catch (e2) {}
      }, 1500);
      showHint('watchlist.json을 내려받았습니다 — GitHub config/watchlist.json에 덮어쓰세요.');
    });

    // 가져오기
    $('importFile').addEventListener('change', function () {
      var f = $('importFile').files && $('importFile').files[0];
      if (!f) return;
      var reader = new FileReader();
      reader.onload = function () {
        try {
          applyImport(JSON.parse(String(reader.result)));
          showHint('가져오기 완료 — 화면 목록에 반영됐습니다. 서버 반영은 config/watchlist.json 덮어쓰기.');
        } catch (e) {
          showHint('JSON을 읽지 못했습니다: ' + (e && e.message ? e.message : e));
        }
        $('importFile').value = '';
      };
      reader.readAsText(f);
    });

    // 앱으로 다시 돌아오면 5분 이상 지난 데이터 새로 받기
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) return;
      var latest = state.latest;
      var gen = latest && latest.generated_ts ? latest.generated_ts * 1000 : 0;
      if (!gen || Date.now() - gen > 5 * 60000) loadData(false);
    });

    window.setInterval(updateStamp, 60000);

    render();
    loadData(false);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // 서비스 워커 (오프라인에서도 마지막 화면 표시)
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('./sw.js', { scope: './' }).catch(function () {});
    });
  }
})();
