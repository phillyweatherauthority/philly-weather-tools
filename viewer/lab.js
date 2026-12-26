/* Model Lab - Philadelphia Weather Authority.
   Reads per-field data sprites (8-bit PNG, every frame stacked) from the viewer-data
   branch and renders everything in the browser: colored fields, contours, wind barbs,
   a Philadelphia timeline strip and point forecasts. */
(function () {
  'use strict';
  var DATA = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/viewer-data/';
  var GLYPHS = 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf';
  var FONT = ['Noto Sans Regular'];
  var PHL = { lon: -75.17, lat: 39.95 };
  var ET = 'America/New_York';
  var MODEL_INFO = {
    blend: 'Our own blend, weighted by local skill',
    ifs: 'European model',
    gfs: 'American model',
    gefs: 'US ensemble mean of 31',
    aifs: 'European AI model',
    aifsens: 'European AI, mean of 20',
    aigfs: 'American AI model',
    ecens: 'European ensemble, mean of 20',
    geps: 'Canadian ensemble, mean of 21',
    rrfs: 'US high-res, 84 hours',
    woofnam: 'High-res, 84 hours'
  };
  var MODEL_ORDER = ['blend', 'ifs', 'ecens', 'gfs', 'gefs', 'aifs', 'aifsens', 'aigfs', 'geps', 'rrfs', 'woofnam'];

  // ── layers ────────────────────────────────────────────────────────────────
  var BASE = [
    { id: 't2', name: '2 m temperature' },
    { id: 't850', name: '850 mb temperature' },
    { id: 'none', name: 'Plain map' }
  ];
  var OVER = [
    { id: 'prt', name: 'Precipitation type and rate' },
    { id: 'refc', name: 'Simulated radar' },
    { id: 'snowku', name: 'Snowfall (Kuchera)' },
    { id: 'snow10', name: 'Snowfall (10:1)' },
    { id: 'qpf', name: 'Total precipitation' },
    { id: 'vort', name: '500 mb vorticity' },
    { id: 'jet', name: '250 mb jet stream' },
    { id: 'gust', name: 'Wind gusts' }
  ];
  var LINES = [
    { id: 'mslp', name: 'Pressure (isobars, H and L)' },
    { id: 'z500', name: '500 mb heights' },
    { id: 'thk', name: '1000-500 mb thickness (540 bold)' },
    { id: 'frz850', name: '0 C line at 850 mb' },
    { id: 'wind', name: '10 m wind barbs' }
  ];
  // ensemble storm tracks: one file per ensemble (tracks/<e>.json), shown with any model
  var TRACKS = [
    { id: 'trk_aifs', ens: 'aifs', name: 'Storm tracks: AIFS ensemble' },
    { id: 'trk_gefs', ens: 'gefs', name: 'Storm tracks: GEFS' }
  ];
  var TRK_WINDOW = 36;          // hours of track shown either side of the map time
  var TRK_COLORS = [[1008, '#7d8a86', '1008 mb or higher'], [1000, '#2b8a8f', '1000 to 1007'], [990, '#c98a12', '990 to 999'],
    [980, '#d2532a', '980 to 989'], [0, '#8e1a3a', 'Below 980']];
  function trkColor(mb) { return TRK_COLORS.filter(function (c) { return mb >= c[0]; })[0][1]; }
  // diagnostics share the overlay state (S.over) but get their own group in the panel
  var DIAGS = [
    { id: 'qvec', name: 'QG forcing, 700 mb (Q-vectors)' },
    { id: 'w700', name: 'Vertical motion, 700 mb' },
    { id: 'fgen700', name: 'Frontogenesis, 700 mb (snow bands)' },
    { id: 'fgen850', name: 'Frontogenesis, 850 mb' },
    { id: 'warm', name: 'Warm nose over freezing ground (ice)' },
    { id: 'cape', name: 'CAPE (instability)' },
    { id: 'shear', name: 'Deep-layer shear (surface to 500 mb)' }
  ];
  var ALL_LAYERS = BASE.concat(OVER, DIAGS, LINES, TRACKS);
  var LINE_LEVELS = {
    qvec: [-20, -8, -3, 3, 8, 20], w700: [-20, -8, -3, 3, 8, 20], fgen700: [1, 2, 3, 5, 8], fgen850: [1, 2, 3, 5, 8],
    warm: [0.5, 2, 4, 8], cape: [250, 500, 1000, 2000, 3000], shear: [40, 50, 60, 75, 90],
    vort: [18, 24, 30, 36, 42], jet: [70, 100, 130, 160, 190], snow10: [1, 3, 6, 12, 18, 24],
    snowku: [1, 3, 6, 12, 18, 24], qpf: [0.25, 0.5, 1, 2, 3, 4], gust: [30, 40, 50, 60, 75]
  };
  function canLine(f) { return !!LINE_LEVELS[f]; }
  function isLines(f) { return canLine(f) && !!S.asLines[f]; }
  var DRAW_ORDER = ['t2', 't850', 'cape', 'shear', 'warm', 'qvec', 'w700', 'fgen850', 'fgen700',
    'vort', 'jet', 'gust', 'qpf', 'snow10', 'snowku', 'refc', 'prt'];

  // color ramps: [value, '#hex', alpha(optional)]
  var RAMPS = {
    t2: [[-30, '#f0e8f5'], [-20, '#c9b5d9'], [-10, '#9981bb'], [0, '#655992'], [10, '#456994'], [20, '#598ead'],
         [28, '#88b9c7'], [31.99, '#d3e6e7'], [32, '#b4cdb2'], [40, '#83ae90'], [50, '#c3c995'], [60, '#e6ce93'],
         [70, '#dea66e'], [80, '#cd8053'], [90, '#b65643'], [100, '#913b3d'], [110, '#592735']],
    t850: [[-40, '#f0e8f5'], [-30, '#c9b5d9'], [-22, '#9981bb'], [-16, '#655992'], [-10, '#456994'], [-5, '#598ead'],
           [-0.01, '#d3e6e7'], [0, '#b4cdb2'], [5, '#83ae90'], [10, '#c3c995'], [15, '#e6ce93'], [20, '#dea66e'],
           [25, '#cd8053'], [30, '#b65643']],
    vort: [[15, '#ffe39a', 0], [18, '#ffe39a', .75], [24, '#ffb35c', .85], [30, '#ff7a3d', .9], [36, '#e8402f', .9],
           [42, '#b51e45', .92], [50, '#6d145c', .95]],
    jet: [[60, '#bfe0ff', 0], [70, '#bfe0ff', .7], [90, '#7ab8f5', .8], [110, '#4a86e0', .85], [130, '#6a4fd0', .9],
          [150, '#9a3cc0', .9], [170, '#d03c9b', .92], [190, '#f06a7a', .95], [220, '#ffb27a', .95]],
    snow10: [[0.05, '#d7e9ff', 0], [0.1, '#d7e9ff', .85], [1, '#a9cdf7', .9], [2, '#77a9ef'], [3, '#4a83e2'], [4, '#2a5bd0'],
             [6, '#4a3bb5'], [8, '#7b2fb1'], [10, '#a52aa3'], [12, '#cc2f86'], [15, '#e85b6e'], [18, '#f58a5e'],
             [24, '#fbbf6b'], [30, '#fff0a6'], [40, '#ffffff']],
    qpf: [[0.005, '#c8f0c0', 0], [0.01, '#c8f0c0', .8], [0.1, '#8fd88a', .9], [0.25, '#4fb860'], [0.5, '#2a9065'],
          [0.75, '#1f7a8c'], [1, '#2e5fb0'], [1.5, '#5a3fb0'], [2, '#8e3aa8'], [3, '#c53a7d'], [4, '#e8634f'],
          [6, '#f5a045'], [8, '#fbe07a']],
    refc: [[8, '#5fd0c6', 0], [10, '#5fd0c6', .75], [20, '#2aa36c', .9], [30, '#f0e04a'], [40, '#f39a2b'], [50, '#e33b2f'],
           [60, '#b01e7a'], [70, '#f0e8ff']]
  };
  RAMPS.snowku = RAMPS.snow10;
  RAMPS.gust = [[18, '#bfe3c6', 0], [22, '#bfe3c6', 0.55], [30, '#8cc99a', 0.75], [40, '#f2d35b', 0.85], [50, '#f0962e', 0.9],
    [60, '#e0482f', 0.92], [75, '#b01e5a', 0.95], [90, '#6a1a8a', 0.97], [110, '#2d0b4e', 0.98]];
  // diagnostics: diverging scales are see-through near zero so they stack over other layers
  RAMPS.qvec = [[-20, '#1d3f8a', 0.95], [-8, '#3f74c9', 0.85], [-2, '#6f9bd8', 0.6], [-1.2, '#6f9bd8', 0],
    [1.2, '#e8743a', 0], [2, '#e8743a', 0.6], [8, '#d2462a', 0.85], [20, '#8e1a1a', 0.95]];
  RAMPS.w700 = [[-20, '#4b2a86', 0.9], [-8, '#7f5cc0', 0.8], [-2.5, '#a58ad6', 0.55], [-1.5, '#a58ad6', 0],
    [1.5, '#3fae5a', 0], [2.5, '#3fae5a', 0.6], [8, '#1d8a44', 0.85], [20, '#0b5a2a', 0.95]];
  RAMPS.fgen700 = [[0.4, '#e07ab8', 0], [0.6, '#e07ab8', 0.7], [1.5, '#cc4aa0', 0.84], [3, '#a82586', 0.9],
    [5, '#7d1270', 0.95], [8, '#4f0a55', 0.97]];
  RAMPS.fgen850 = RAMPS.fgen700;
  RAMPS.warm = [[0, '#f07070', 0], [0.3, '#f07070', 0.7], [2, '#de3a4a', 0.85], [4, '#b51e48', 0.92], [8, '#7a0d3a', 0.97]];
  RAMPS.cape = [[150, '#f2b630', 0], [250, '#f2b630', 0.7], [500, '#f0951e', 0.8], [1000, '#e8651c', 0.88],
    [2000, '#d62839', 0.92], [3000, '#9d0208', 0.95], [4500, '#5a189a', 0.97]];
  RAMPS.shear = [[30, '#5b9be0', 0], [35, '#5b9be0', 0.65], [50, '#3a74d0', 0.8], [60, '#2f4fc0', 0.87],
    [75, '#4b2ca8', 0.92], [90, '#701a8f', 0.95]];
  var RAMPS_CVD = {
    t2: [[-30, '#f4e9ff'], [-10, '#b9a3e3'], [10, '#5d77c6'], [28, '#9cc3e6'], [31.99, '#dfe9f5'], [32, '#f6e3b4'],
         [50, '#f0b45d'], [70, '#d9782c'], [90, '#a8401a'], [110, '#5a1d0e']],
    t850: [[-40, '#f4e9ff'], [-20, '#b9a3e3'], [-8, '#5d77c6'], [-0.01, '#dfe9f5'], [0, '#f6e3b4'], [10, '#f0b45d'],
           [20, '#d9782c'], [30, '#a8401a']]
  };
  // precipitation type ramps over rate (in/hr): 0 rain, 1 snow, 2 mix/sleet, 3 freezing rain
  var PT_STOPS = [0.004, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0];
  var PT_COLORS = [
    ['#9be59b', '#5ccf6a', '#2fa64b', '#f3e34a', '#f39a2b', '#e0442f', '#a3209a'],
    ['#cfe7ff', '#9ac8fa', '#5e9cf0', '#3a6fdc', '#2b47bd', '#5530ad', '#8a2bbf'],
    ['#f9d3ee', '#ecaadd', '#d77dca', '#bf55b6', '#9d3698', '#7c2479', '#5a1658'],
    ['#ffd0d0', '#ff9b9b', '#f26464', '#dc3434', '#b81d2c', '#8e1226', '#650a1c']
  ];
  var PT_COLORS_CVD = [
    ['#cfeee6', '#93d8c5', '#4fb69c', '#26917a', '#16705f', '#0d5046', '#08342f'],
    ['#dfe5ff', '#b3c0f7', '#8293ea', '#5a69d3', '#3c45b0', '#2a2c86', '#1b1a5c'],
    ['#ffe6c7', '#fdc98b', '#f5a84f', '#e2862a', '#bf6516', '#93470d', '#663008'],
    ['#ffd6ea', '#f9a6cf', '#ee6fb0', '#d63f91', '#b11e73', '#861257', '#5c0a3c']
  ];
  var PT_NAMES = ['Rain', 'Snow', 'Sleet or mix', 'Freezing rain'];
  var PT_LO = Math.log10(0.004), PT_HI = Math.log10(1.0), PTL = {};
  function ptLuts() {
    var k = S.cvd ? 'c' : 'n';
    if (PTL[k]) { return PTL[k]; }
    var logs = PT_STOPS.map(function (v) { return Math.log10(v); });
    PTL[k] = (S.cvd ? PT_COLORS_CVD : PT_COLORS).map(function (ramp) {
      var t = new Uint8Array(256 * 3), cs = ramp.map(hex);
      for (var i = 0; i < 256; i++) {
        var lv = PT_LO + (PT_HI - PT_LO) * i / 255, j = 0;
        while (j < logs.length - 2 && lv > logs[j + 1]) { j++; }
        var f = Math.max(0, Math.min(1, (lv - logs[j]) / (logs[j + 1] - logs[j])));
        for (var c = 0; c < 3; c++) { t[i * 3 + c] = cs[j][c] + (cs[j + 1][c] - cs[j][c]) * f; }
      }
      return t;
    });
    return PTL[k];
  }
  var UNITS = { t2: 'F', t850: 'C', vort: '', jet: 'kt', snow10: 'in', snowku: 'in', qpf: 'in', refc: 'dBZ', mslp: 'mb', z500: 'dam',
    qvec: 'red rising, blue sinking', w700: 'green rising, purple sinking', fgen700: 'K per 100 km per 3 h', fgen850: 'K per 100 km per 3 h',
    warm: 'C aloft', cape: 'J/kg', shear: 'kt', thk: 'dam', gust: 'mph' };
  var LEG_TICKS = {
    qvec: [-20, -8, 0, 8, 20], w700: [-20, -8, 0, 8, 20], fgen700: [0.6, 1.5, 3, 5, 8], fgen850: [0.6, 1.5, 3, 5, 8],
    warm: [0.5, 2, 4, 8], cape: [250, 1000, 2000, 3000, 4500], shear: [35, 50, 60, 75, 90],
    t2: [-20, 0, 20, 32, 50, 70, 90, 110], t850: [-30, -15, 0, 10, 20, 30], vort: [16, 24, 32, 40, 50],
    jet: [70, 100, 130, 160, 190, 220], snow10: [1, 3, 6, 10, 15, 24, 40], snowku: [1, 3, 6, 10, 15, 24, 40],
    qpf: [0.1, 0.5, 1, 2, 4, 8], refc: [10, 20, 30, 40, 50, 60, 70], gust: [20, 30, 40, 50, 60, 75, 90]
  };

  // ── state ─────────────────────────────────────────────────────────────────
  var S = {
    model: 'blend', run: null, cmp: null, cmpRun: null,
    base: 't2', over: { prt: true }, lines: { mslp: true }, opacity: {},
    frame: 0, playing: false, cvd: false, legend: true, panel: true, focus: false,
    tool: 'point', snd: null, xs: [], xf: 'sky', xt: 'th', col: null,   // what a click shows, its points, cross-section options
    asLines: {}            // overlays drawn as colored contour lines instead of shading
  };
  var INDEX = null;
  var metas = {};       // model/run -> meta
  var sprites = {};     // model/run/field -> Promise<Uint8Array>
  var contourCache = {};
  var maps = {};
  var timer = null;

  // ── helpers ───────────────────────────────────────────────────────────────
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, txt) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (txt != null) { e.textContent = txt; } return e; }
  function hex(h) { return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]; }
  function mercY(lat) { return Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)); }
  function invMercY(y) { return (2 * Math.atan(Math.exp(y)) - Math.PI / 2) * 180 / Math.PI; }
  function key() { return Array.prototype.join.call(arguments, '/'); }
  function toast(msg) {
    var t = $('toast'); t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(function () { t.hidden = true; }, 1800);
  }
  var fmtDay = new Intl.DateTimeFormat('en-US', { timeZone: ET, weekday: 'short', month: 'short', day: 'numeric' });
  var fmtHour = new Intl.DateTimeFormat('en-US', { timeZone: ET, hour: 'numeric' });
  var fmtWd = new Intl.DateTimeFormat('en-US', { timeZone: ET, weekday: 'short' });
  var fmtEtHour = new Intl.DateTimeFormat('en-US', { timeZone: ET, hour: 'numeric', hour12: false });
  function etHour(d) { return parseInt(fmtEtHour.format(d), 10) % 24; }
  function runLabel(run) {
    var d = new Date(Date.UTC(+run.slice(0, 4), +run.slice(4, 6) - 1, +run.slice(6, 8), +run.slice(8, 10)));
    return run.slice(8, 10) + 'Z ' + fmtWd.format(d);
  }
  function initDate(meta) { return new Date(meta.init.replace('Z', ':00Z').replace(/:(\d\d):00Z$/, ':$1:00Z')); }
  function validAt(meta, i) { return new Date(initDate(meta).getTime() + meta.hours[i] * 3600e3); }

  // ── ramps to lookup tables ────────────────────────────────────────────────
  function lut(stops) {
    var n = 1024, lo = stops[0][0], hi = stops[stops.length - 1][0], out = new Uint8ClampedArray(n * 4);
    for (var i = 0; i < n; i++) {
      var v = lo + (hi - lo) * i / (n - 1), j = 0;
      while (j < stops.length - 2 && v > stops[j + 1][0]) { j++; }
      var a = stops[j], b = stops[j + 1], f = Math.max(0, Math.min(1, (v - a[0]) / (b[0] - a[0] || 1)));
      var ca = hex(a[1]), cb = hex(b[1]);
      var aa = a[2] == null ? 1 : a[2], ab = b[2] == null ? 1 : b[2];
      out[i * 4] = ca[0] + (cb[0] - ca[0]) * f; out[i * 4 + 1] = ca[1] + (cb[1] - ca[1]) * f;
      out[i * 4 + 2] = ca[2] + (cb[2] - ca[2]) * f; out[i * 4 + 3] = 255 * (aa + (ab - aa) * f);
    }
    return { lo: lo, hi: hi, t: out };
  }
  var LUTS = {};
  function getLut(f) {
    var k = f + (S.cvd ? 'c' : '');
    if (!LUTS[k]) { LUTS[k] = lut((S.cvd && RAMPS_CVD[f]) || RAMPS[f]); }
    return LUTS[k];
  }
  function rampCss(f) {
    var st = (S.cvd && RAMPS_CVD[f]) || RAMPS[f];
    if (f === 'prt') { return 'linear-gradient(90deg,' + PT_COLORS[0][2] + ',' + PT_COLORS[1][2] + ',' + PT_COLORS[2][2] + ',' + PT_COLORS[3][2] + ')'; }
    if (!st) { return 'none'; }
    var lo = st[0][0], hi = st[st.length - 1][0];
    return 'linear-gradient(90deg,' + st.map(function (s) { return s[1] + ' ' + Math.round((s[0] - lo) / (hi - lo) * 100) + '%'; }).join(',') + ')';
  }

  // ── decoding ──────────────────────────────────────────────────────────────
  function decTable(e) {
    var t = new Float32Array(256);
    for (var k = 0; k < 256; k++) {
      if (e.enc === 'lin') { t[k] = k === 0 ? NaN : e.min + (k - 1) / 254 * (e.max - e.min); }
      else if (e.enc === 'sq') { t[k] = e.max * (k / 255) * (k / 255); }
      else if (e.enc === 'prt') {
        var lo = Math.log10(e.rmin), hi = Math.log10(e.rmax), lvl = k % 64;
        t[k] = k === 0 ? 0 : Math.pow(10, lo + (lvl - 1) / 62 * (hi - lo));
      }
    }
    return t;
  }
  var DEC = {};
  function dec(meta, f) {
    var k = meta.model + f;
    if (!DEC[k]) { DEC[k] = decTable(meta.fields[f]); }
    return DEC[k];
  }
  function loadMeta(model, run) {
    var k = key(model, run);
    if (!metas[k]) {
      metas[k] = fetch(DATA + model + '/' + run + '/meta.json').then(function (r) {
        if (!r.ok) { throw new Error('meta ' + r.status); }
        return r.json();
      });
    }
    return metas[k];
  }
  function loadSprite(model, run, field) {
    var k = key(model, run, field);
    if (!sprites[k]) {
      sprites[k] = new Promise(function (res, rej) {
        var img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = function () {
          var c = document.createElement('canvas');
          c.width = img.naturalWidth; c.height = img.naturalHeight;
          var cx = c.getContext('2d', { willReadFrequently: true });
          cx.drawImage(img, 0, 0);
          var d = cx.getImageData(0, 0, c.width, c.height).data, out = new Uint8Array(c.width * c.height);
          for (var i = 0, j = 0; i < out.length; i++, j += 4) { out[i] = d[j]; }
          res(out);
        };
        img.onerror = function () { delete sprites[k]; rej(new Error('sprite ' + field)); };
        img.src = DATA + model + '/' + run + '/' + field + '.png';
      });
    }
    return sprites[k];
  }

  // ── rendering a field into a Mercator-resampled canvas ────────────────────
  var geomCache = {};
  function geom(g) {
    var k = [g.lat0, g.lat1, g.lon0, g.lon1, g.nx, g.ny].join(',');
    if (geomCache[k]) { return geomCache[k]; }
    var W = Math.min(g.nx * 2, 1100);
    var span = mercY(g.lat1) - mercY(g.lat0);
    var H = Math.round(W * span / ((g.lon1 - g.lon0) * Math.PI / 180));
    var sx = new Float32Array(W), sy = new Float32Array(H);
    for (var x = 0; x < W; x++) { sx[x] = x / (W - 1) * (g.nx - 1); }
    for (var y = 0; y < H; y++) {
      var lat = invMercY(mercY(g.lat1) - y / (H - 1) * span);
      sy[y] = (g.lat1 - lat) / g.step;
    }
    var c = document.createElement('canvas'); c.width = W; c.height = H;
    geomCache[k] = { W: W, H: H, sx: sx, sy: sy, coords: [[g.lon0, g.lat1], [g.lon1, g.lat1], [g.lon1, g.lat0], [g.lon0, g.lat0]] };
    return geomCache[k];
  }
  function drawField(meta, field, data, frame, canvas) {
    var g = meta.grid, G = geom(g), nx = g.nx, ny = g.ny, off = frame * nx * ny;
    canvas.width = G.W; canvas.height = G.H;
    var cx = canvas.getContext('2d'), img = cx.createImageData(G.W, G.H), px = img.data;
    var D = dec(meta, field);
    if (field === 'prt') {
      var PL = ptLuts();
      for (var y = 0; y < G.H; y++) {
        var fy = G.sy[y], y0 = Math.floor(fy), y1 = Math.min(ny - 1, y0 + 1), wy = fy - y0;
        for (var x = 0; x < G.W; x++) {
          var fx = G.sx[x], x0 = Math.floor(fx), x1 = Math.min(nx - 1, x0 + 1), wx = fx - x0;
          var a = data[off + y0 * nx + x0], b = data[off + y0 * nx + x1], c = data[off + y1 * nx + x0], d = data[off + y1 * nx + x1];
          var r = (D[a] * (1 - wx) + D[b] * wx) * (1 - wy) + (D[c] * (1 - wx) + D[d] * wx) * wy;
          var p = (y * G.W + x) * 4;
          if (r < 0.004) { px[p + 3] = 0; continue; }
          var nn = (wy < 0.5 ? (wx < 0.5 ? a : b) : (wx < 0.5 ? c : d));
          if (nn === 0) { nn = a || b || c || d; }
          var t = nn >> 6, li2 = Math.max(0, Math.min(255, Math.round((Math.log10(r) - PT_LO) / (PT_HI - PT_LO) * 255)));
          var tb = PL[t];
          px[p] = tb[li2 * 3]; px[p + 1] = tb[li2 * 3 + 1]; px[p + 2] = tb[li2 * 3 + 2];
          px[p + 3] = r < 0.008 ? 150 : 235;
        }
      }
    } else {
      var L = getLut(field), lo = L.lo, sc = 1023 / (L.hi - L.lo), T = L.t;
      var fadeIn = L.t[3] === 0;
      for (var yy = 0; yy < G.H; yy++) {
        var gy = G.sy[yy], j0 = Math.floor(gy), j1 = Math.min(ny - 1, j0 + 1), vy = gy - j0;
        for (var xx = 0; xx < G.W; xx++) {
          var gx = G.sx[xx], i0 = Math.floor(gx), i1 = Math.min(nx - 1, i0 + 1), vx = gx - i0;
          var v00 = D[data[off + j0 * nx + i0]], v01 = D[data[off + j0 * nx + i1]], v10 = D[data[off + j1 * nx + i0]], v11 = D[data[off + j1 * nx + i1]];
          var v = (v00 * (1 - vx) + v01 * vx) * (1 - vy) + (v10 * (1 - vx) + v11 * vx) * vy;
          var q = (yy * G.W + xx) * 4;
          if (v !== v) { v = v00 === v00 ? v00 : (v11 === v11 ? v11 : NaN); }
          if (v !== v) { px[q + 3] = 0; continue; }
          var li = Math.round((v - lo) * sc); li = li < 0 ? 0 : (li > 1023 ? 1023 : li);
          if (fadeIn && v < lo) { px[q + 3] = 0; continue; }
          px[q] = T[li * 4]; px[q + 1] = T[li * 4 + 1]; px[q + 2] = T[li * 4 + 2]; px[q + 3] = T[li * 4 + 3];
        }
      }
    }
    cx.putImageData(img, 0, 0);
    return G.coords;
  }

  // ── contours ──────────────────────────────────────────────────────────────
  function grid(meta, field, data, frame) {
    var g = meta.grid, n = g.nx * g.ny, off = frame * n, D = dec(meta, field), a = new Float64Array(n), sum = 0, cnt = 0;
    for (var i = 0; i < n; i++) { var v = D[data[off + i]]; a[i] = v; if (v === v) { sum += v; cnt++; } }
    var mean = cnt ? sum / cnt : 0;
    for (i = 0; i < n; i++) { if (a[i] !== a[i]) { a[i] = mean; } }
    // two passes of a 3x3 box blur to remove 8-bit stair-steps before contouring
    for (var pass = 0; pass < 2; pass++) {
      var b = new Float64Array(n);
      for (var y = 0; y < g.ny; y++) {
        for (var x = 0; x < g.nx; x++) {
          var s = 0, c = 0;
          for (var dy = -1; dy <= 1; dy++) {
            var yy = y + dy; if (yy < 0 || yy >= g.ny) { continue; }
            for (var dx = -1; dx <= 1; dx++) {
              var xx = x + dx; if (xx < 0 || xx >= g.nx) { continue; }
              s += a[yy * g.nx + xx]; c++;
            }
          }
          b[y * g.nx + x] = s / c;
        }
      }
      a = b;
    }
    return a;
  }
  function contourLines(meta, field, data, frame, levels) {
    var k = key(meta.model, meta.run, field, frame, S.cvd ? 1 : 0);
    if (contourCache[k]) { return contourCache[k]; }
    var g = meta.grid, vals = grid(meta, field, data, frame);
    var polys = d3.contours().size([g.nx, g.ny]).thresholds(levels)(vals);
    var feats = [];
    function toLL(p) { return [g.lon0 + (p[0] - 0.5) * g.step, g.lat1 - (p[1] - 0.5) * g.step]; }
    polys.forEach(function (mp) {
      mp.coordinates.forEach(function (poly) {
        poly.forEach(function (ring) {
          var run = [];
          for (var i = 0; i < ring.length; i++) {
            var p = ring[i], edge = p[0] <= 0.6 || p[1] <= 0.6 || p[0] >= g.nx - 0.6 || p[1] >= g.ny - 0.6;
            if (edge) {
              if (run.length > 3) { feats.push({ type: 'Feature', properties: { v: mp.value }, geometry: { type: 'LineString', coordinates: run } }); }
              run = [];
            } else { run.push(toLL(p)); }
          }
          if (run.length > 3) { feats.push({ type: 'Feature', properties: { v: mp.value }, geometry: { type: 'LineString', coordinates: run } }); }
        });
      });
    });
    var out = { type: 'FeatureCollection', features: feats };
    if (field === 'mslp') { out.features = out.features.concat(highsLows(g, vals)); }
    contourCache[k] = out;
    return out;
  }
  function highsLows(g, a) {
    // Candidate extremes: the highest (or lowest) value within R cells that also stands out
    // from the surrounding ring (0.5 mb for highs, 1 mb for lows). Flat-topped centers produce many tied
    // candidates, so keep only the most extreme one within SUP cells (non-max suppression).
    var R = Math.max(8, Math.round(3 / g.step)), SUP = Math.round(6 / g.step), cands = [];
    for (var y = R; y < g.ny - R; y += 2) {
      for (var x = R; x < g.nx - R; x += 2) {
        var v = a[y * g.nx + x], isMax = true, isMin = true, ring = 0, nr = 0;
        for (var dy = -R; dy <= R && (isMax || isMin); dy += 2) {
          for (var dx = -R; dx <= R; dx += 2) {
            var w = a[(y + dy) * g.nx + x + dx];
            if (w > v) { isMax = false; }
            if (w < v) { isMin = false; }
            if (Math.abs(dx) === R || Math.abs(dy) === R) { ring += w; nr++; }
          }
        }
        var mean = nr ? ring / nr : v;
        if (isMax && v >= 1016 && v - mean >= 0.5) { cands.push({ hl: 'H', v: v, x: x, y: y, s: v - mean }); }
        if (isMin && v <= 1012 && mean - v >= 1.0) { cands.push({ hl: 'L', v: v, x: x, y: y, s: mean - v }); }
      }
    }
    cands.sort(function (p, q) { return q.s - p.s; });
    var kept = [];
    cands.forEach(function (c) {
      for (var i = 0; i < kept.length; i++) {
        var k = kept[i];
        if (k.hl === c.hl && Math.abs(k.x - c.x) <= SUP && Math.abs(k.y - c.y) <= SUP) { return; }
      }
      kept.push(c);
    });
    return kept.map(function (c) { return pt(g, c.x, c.y, c.hl, Math.round(c.v)); });
  }
  function pt(g, x, y, hl, v) {
    return { type: 'Feature', properties: { hl: hl, v: v }, geometry: { type: 'Point', coordinates: [g.lon0 + x * g.step, g.lat1 - y * g.step] } };
  }

  // ── wind barbs ────────────────────────────────────────────────────────────
  function barbImage(kt) {
    var s = 2, w = 24 * s, h = 40 * s, c = document.createElement('canvas');
    c.width = w; c.height = h;
    var x = c.getContext('2d');
    x.strokeStyle = '#1e302b'; x.fillStyle = '#1e302b'; x.lineWidth = 1.5 * s; x.lineCap = 'round';
    x.shadowColor = 'rgba(253,251,244,.95)'; x.shadowBlur = 2.5 * s;
    var cx0 = 6 * s, base = h - 2 * s, top = 5 * s;
    if (kt < 3) {
      x.beginPath(); x.arc(cx0, base - 4 * s, 3 * s, 0, Math.PI * 2); x.stroke();
    } else {
      x.beginPath(); x.moveTo(cx0, base); x.lineTo(cx0, top); x.stroke();
      var r = Math.round(kt / 5) * 5, y = top, step = 4.2 * s;
      while (r >= 50) { x.beginPath(); x.moveTo(cx0, y); x.lineTo(cx0 + 13 * s, y + 2.5 * s); x.lineTo(cx0, y + 5 * s); x.closePath(); x.fill(); y += 6.2 * s; r -= 50; }
      while (r >= 10) { x.beginPath(); x.moveTo(cx0, y); x.lineTo(cx0 + 13 * s, y - 5 * s); x.stroke(); y += step; r -= 10; }
      if (r >= 5) { if (y === top) { y += step; } x.beginPath(); x.moveTo(cx0, y); x.lineTo(cx0 + 7 * s, y - 2.7 * s); x.stroke(); }
    }
    return { width: w, height: h, data: new Uint8Array(x.getImageData(0, 0, w, h).data.buffer) };
  }
  function addBarbImages(map) {
    for (var k = 0; k <= 200; k += 5) { if (!map.hasImage('b' + k)) { map.addImage('b' + k, barbImage(k), { pixelRatio: 2 }); } }
  }
  function barbFeatures(meta, u, v, frame, map) {
    var g = meta.grid, z = map.getZoom(), b = map.getBounds();
    var every = Math.max(1, Math.round((z < 4 ? 4 : z < 5 ? 3 : z < 6 ? 1.75 : z < 7 ? 1 : 0.5) / g.step));
    var Du = dec(meta, 'u10'), Dv = dec(meta, 'v10'), off = frame * g.nx * g.ny, feats = [];
    for (var y = 0; y < g.ny; y += every) {
      var lat = g.lat1 - y * g.step;
      if (lat < b.getSouth() - 1 || lat > b.getNorth() + 1) { continue; }
      for (var x = 0; x < g.nx; x += every) {
        var lon = g.lon0 + x * g.step;
        if (lon < b.getWest() - 1 || lon > b.getEast() + 1) { continue; }
        var uu = Du[u[off + y * g.nx + x]], vv = Dv[v[off + y * g.nx + x]];
        if (uu !== uu || vv !== vv) { continue; }
        var spd = Math.sqrt(uu * uu + vv * vv), dir = (270 - Math.atan2(vv, uu) * 180 / Math.PI + 360) % 360;
        feats.push({ type: 'Feature', properties: { i: 'b' + Math.min(200, Math.round(spd / 5) * 5), r: dir },
          geometry: { type: 'Point', coordinates: [lon, lat] } });
      }
    }
    return { type: 'FeatureCollection', features: feats };
  }

  // ── cities ────────────────────────────────────────────────────────────────
  var CITIES = [['Philadelphia', -75.17, 39.95, 1], ['New York', -74.0, 40.71], ['Baltimore', -76.61, 39.29], ['Washington', -77.04, 38.9],
    ['Pittsburgh', -80.0, 40.44], ['Harrisburg', -76.88, 40.27], ['Allentown', -75.49, 40.6], ['Scranton', -75.66, 41.41],
    ['Atlantic City', -74.42, 39.36], ['Wilmington', -75.55, 39.74], ['Trenton', -74.76, 40.22], ['Dover', -75.52, 39.16],
    ['Boston', -71.06, 42.36], ['Hartford', -72.68, 41.76], ['Providence', -71.41, 41.82], ['Albany', -73.76, 42.65],
    ['Buffalo', -78.88, 42.89], ['Burlington', -73.21, 44.48], ['Portland', -70.26, 43.66], ['Richmond', -77.44, 37.54],
    ['Norfolk', -76.29, 36.85], ['Raleigh', -78.64, 35.78], ['Charlotte', -80.84, 35.23], ['Atlanta', -84.39, 33.75],
    ['Nashville', -86.78, 36.16], ['Cleveland', -81.69, 41.5], ['Columbus', -83.0, 39.96], ['Detroit', -83.05, 42.33],
    ['Chicago', -87.63, 41.88], ['Indianapolis', -86.16, 39.77], ['Toronto', -79.38, 43.65], ['Montreal', -73.57, 45.5],
    ['Minneapolis', -93.27, 44.98], ['St. Louis', -90.2, 38.63], ['Kansas City', -94.58, 39.1], ['Dallas', -96.8, 32.78],
    ['Houston', -95.37, 29.76], ['New Orleans', -90.07, 29.95], ['Miami', -80.19, 25.76], ['Jacksonville', -81.66, 30.33],
    ['Denver', -104.99, 39.74], ['Salt Lake City', -111.89, 40.76], ['Phoenix', -112.07, 33.45], ['Los Angeles', -118.24, 34.05],
    ['San Francisco', -122.42, 37.77], ['Seattle', -122.33, 47.61], ['Memphis', -90.05, 35.15], ['Oklahoma City', -97.52, 35.47]];
  function cityFC() {
    return { type: 'FeatureCollection', features: CITIES.map(function (c) {
      return { type: 'Feature', properties: { n: c[0], p: c[3] ? 1 : 0 }, geometry: { type: 'Point', coordinates: [c[1], c[2]] } };
    }) };
  }
  function nearestCity(lon, lat) {
    var best = null, bd = 1e9;
    CITIES.forEach(function (c) {
      var dx = (c[1] - lon) * Math.cos(lat * Math.PI / 180), dy = c[2] - lat, d = Math.sqrt(dx * dx + dy * dy) * 111;
      if (d < bd) { bd = d; best = c[0]; }
    });
    return bd < 30 ? best : null;
  }

  // ── maps ──────────────────────────────────────────────────────────────────
  function style() {
    function gj(n) { return { type: 'geojson', data: DATA + 'geo/' + n + '.json' }; }
    return {
      version: 8, glyphs: GLYPHS,
      sources: { land: gj('land'), lakes: gj('lakes'), coast: gj('coast'), countries: gj('countries'), states: gj('states') },
      layers: [
        { id: 'bg', type: 'background', paint: { 'background-color': '#aac6c6' } },
        { id: 'land', type: 'fill', source: 'land', paint: { 'fill-color': '#d8d8bf' } },
        { id: 'lakes', type: 'fill', source: 'lakes', paint: { 'fill-color': '#aac6c6' } },
        { id: 'data-top', type: 'background', paint: { 'background-opacity': 0 } },
        { id: 'states', type: 'line', source: 'states', paint: { 'line-color': '#374c4c', 'line-opacity': 0.58, 'line-width': ['interpolate', ['linear'], ['zoom'], 3, 0.5, 7, 1.1] } },
        { id: 'countries', type: 'line', source: 'countries', paint: { 'line-color': '#334b48', 'line-opacity': 0.7, 'line-width': 1.1 } },
        { id: 'coast', type: 'line', source: 'coast', paint: { 'line-color': '#334b48', 'line-opacity': 0.75, 'line-width': ['interpolate', ['linear'], ['zoom'], 3, 0.7, 7, 1.3] } },
        { id: 'lines-top', type: 'background', paint: { 'background-opacity': 0 } }
      ]
    };
  }
  function makeMap(id) {
    var m = new maplibregl.Map({
      container: id, style: style(), center: [-77.5, 39.6], zoom: 4.6, minZoom: 2.5, maxZoom: 9,
      attributionControl: false, dragRotate: false, pitchWithRotate: false, renderWorldCopies: false
    });
    m.touchZoomRotate.disableRotation();
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
    m.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: 'Basemap: Natural Earth' }), 'bottom-right');
    m._pwa = { canvases: {}, ready: new Promise(function (res) { m.on('load', res); }) };
    m._pwa.ready.then(function () {
      // keep the basemap credit collapsed to its info button until tapped
      var at = m.getContainer().querySelector('.maplibregl-ctrl-attrib');
      if (at) { at.classList.remove('maplibregl-compact-show'); at.removeAttribute('open'); }
      addBarbImages(m);
      m.addSource('cities', { type: 'geojson', data: cityFC() });
      m.addLayer({ id: 'city-dot', type: 'circle', source: 'cities', paint: {
        'circle-radius': ['case', ['==', ['get', 'p'], 1], 4.5, 2.5], 'circle-color': ['case', ['==', ['get', 'p'], 1], '#f2c14e', '#e7eef8'],
        'circle-opacity': ['step', ['zoom'], ['case', ['==', ['get', 'p'], 1], 1, 0], 4.2, 1],
        'circle-stroke-opacity': ['step', ['zoom'], ['case', ['==', ['get', 'p'], 1], 1, 0], 4.2, 1],
        'circle-stroke-color': '#233b3c', 'circle-stroke-width': 1 } });
      m.addLayer({ id: 'city-lbl', type: 'symbol', source: 'cities', minzoom: 4.2, layout: {
        'text-field': ['get', 'n'], 'text-font': FONT, 'text-size': ['case', ['==', ['get', 'p'], 1], 13, 11],
        'text-offset': [0, 0.85], 'text-anchor': 'top', 'symbol-sort-key': ['-', 1, ['get', 'p']] },
        paint: { 'text-color': '#1d3633', 'text-halo-color': '#f7f3e5', 'text-halo-width': 1.4 } });
      // lines and their labels use separate sources so a label (font) failure never hides the lines
      ['mslp', 'z500', 'frz850', 'thk'].forEach(function (f) {
        m.addSource('ln-' + f, { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
        m.addSource('lb-' + f, { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
      });
      m.addSource('barbs', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
      m.addLayer({ id: 'ln-z500', type: 'line', source: 'ln-z500', paint: { 'line-color': '#8a5208', 'line-width': ['case', ['==', ['get', 'v'], 540], 2.4, 1.4], 'line-opacity': 0.95 } }, 'lines-top');
      m.addLayer({ id: 'ln-z500-l', type: 'symbol', source: 'lb-z500', layout: { 'symbol-placement': 'line', 'text-field': ['to-string', ['get', 'v']], 'text-font': FONT, 'text-size': 11, 'symbol-spacing': 260 },
        paint: { 'text-color': '#7a4806', 'text-halo-color': '#fdfbf4', 'text-halo-width': 1.8 } }, 'lines-top');
      m.addLayer({ id: 'ln-thk', type: 'line', source: 'ln-thk', paint: { 'line-color': '#6a3d9a',
        'line-width': ['case', ['==', ['get', 'v'], 540], 2.6, 1], 'line-dasharray': [4, 3], 'line-opacity': 0.9 } }, 'lines-top');
      m.addLayer({ id: 'ln-thk-l', type: 'symbol', source: 'lb-thk', layout: { 'symbol-placement': 'line', 'text-field': ['to-string', ['get', 'v']],
        'text-font': FONT, 'text-size': 10.5, 'symbol-spacing': 280 },
        paint: { 'text-color': '#4b2a70', 'text-halo-color': '#fdfbf4', 'text-halo-width': 1.8 } }, 'lines-top');
      m.addLayer({ id: 'ln-frz850', type: 'line', source: 'ln-frz850', paint: { 'line-color': '#1f5fbf', 'line-width': 2, 'line-dasharray': [3, 2] } }, 'lines-top');
      m.addLayer({ id: 'ln-mslp', type: 'line', source: 'ln-mslp', filter: ['==', ['geometry-type'], 'LineString'], paint: { 'line-color': '#1e302b', 'line-width': 1.1, 'line-opacity': 0.85 } }, 'lines-top');
      m.addLayer({ id: 'ln-mslp-l', type: 'symbol', source: 'lb-mslp', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'symbol-placement': 'line', 'text-field': ['to-string', ['get', 'v']], 'text-font': FONT, 'text-size': 10.5, 'symbol-spacing': 300 },
        paint: { 'text-color': '#1e302b', 'text-halo-color': '#fdfbf4', 'text-halo-width': 1.8 } }, 'lines-top');
      m.addLayer({ id: 'ln-hl', type: 'symbol', source: 'lb-mslp', filter: ['==', ['geometry-type'], 'Point'], layout: {
        'text-field': ['format', ['get', 'hl'], { 'font-scale': 1.6 }, '\n', {}, ['to-string', ['get', 'v']], { 'font-scale': 0.8 }],
        'text-font': ['Noto Sans Bold'], 'text-size': 14, 'text-allow-overlap': true, 'text-ignore-placement': true },
        paint: { 'text-color': ['case', ['==', ['get', 'hl'], 'H'], '#1f5fbf', '#c0392b'], 'text-halo-color': '#fdfbf4', 'text-halo-width': 2 } }, 'lines-top');
      m.addLayer({ id: 'barbs', type: 'symbol', source: 'barbs', layout: { 'icon-image': ['get', 'i'], 'icon-rotate': ['get', 'r'],
        'icon-rotation-alignment': 'map', 'icon-anchor': 'bottom', 'icon-allow-overlap': true, 'icon-size': 0.72 },
        paint: { 'icon-opacity': 0.85 } }, 'lines-top');
      m.moveLayer('city-dot'); m.moveLayer('city-lbl');
    });
    return m;
  }

  function setShaded(m, field, canvas, coords, opacity) {
    var id = 'sh-' + field, url = canvas.toDataURL();
    var src = m.getSource(id);
    if (src) { src.updateImage({ url: url, coordinates: coords }); }
    else {
      m.addSource(id, { type: 'image', url: url, coordinates: coords });
      var before = 'data-top';
      for (var i = DRAW_ORDER.indexOf(field) + 1; i < DRAW_ORDER.length; i++) {
        if (m.getLayer('sh-' + DRAW_ORDER[i])) { before = 'sh-' + DRAW_ORDER[i]; break; }
      }
      m.addLayer({ id: id, type: 'raster', source: id, paint: { 'raster-fade-duration': 0, 'raster-resampling': 'linear', 'raster-opacity': opacity } }, before);
    }
    m.setPaintProperty(id, 'raster-opacity', opacity);
  }
  function clearShaded(m, keep) {
    DRAW_ORDER.forEach(function (f) {
      if (keep.indexOf(f) === -1 && m.getLayer('sh-' + f)) { m.removeLayer('sh-' + f); m.removeSource('sh-' + f); }
    });
  }
  function emptyFC() { return { type: 'FeatureCollection', features: [] }; }

  // ── which frame of a model matches the primary valid time ─────────────────
  function frameFor(meta, when) {
    var best = -1;
    for (var i = 0; i < meta.hours.length; i++) {
      var t = validAt(meta, i).getTime();
      if (t === when) { return { i: i, exact: true }; }
      if (t < when && when - t <= 6 * 3600e3) { best = i; }
    }
    return best >= 0 ? { i: best, exact: false } : null;
  }

  function activeShaded() {
    var out = [];
    if (S.base !== 'none') { out.push(S.base); }
    OVER.concat(DIAGS).forEach(function (o) { if (S.over[o.id] && !isLines(o.id)) { out.push(o.id); } });
    return out;
  }
  function activeLineOverlays() {
    return OVER.concat(DIAGS).filter(function (o) { return S.over[o.id] && isLines(o.id); }).map(function (o) { return o.id; });
  }
  function lineColor(f, v) {
    var L = getLut(f), i = Math.max(0, Math.min(1023, Math.round((v - L.lo) / (L.hi - L.lo) * 1023)));
    // the lowest step of a fading scale is see-through, so take the first solid color instead
    while (L.t[i * 4 + 3] < 120 && i < 1023) { i++; }
    var h = function (n) { return ('0' + Math.round(n).toString(16)).slice(-2); };
    return '#' + h(L.t[i * 4]) + h(L.t[i * 4 + 1]) + h(L.t[i * 4 + 2]);
  }

  // ── ensemble storm tracks ─────────────────────────────────────────────────
  var trackData = {};
  function loadTracks(ens) {
    if (!trackData[ens]) {
      trackData[ens] = fetch(DATA + 'tracks/' + ens + '.json?t=' + Math.floor(Date.now() / 600000)).then(function (r) {
        if (!r.ok) { throw new Error('tracks ' + ens); }
        return r.json();
      }).then(function (d) { d.t0 = initDate(d).getTime(); trackInfo[ens] = d; return d; });
      trackData[ens].catch(function () { delete trackData[ens]; });
    }
    return trackData[ens];
  }
  var trackInfo = {};
  // position on a track at hour h, straight line between its 6-hour points
  function posAt(t, h) {
    for (var i = 0; i < t.length; i++) {
      if (t[i][0] === h) { return t[i]; }
      if (i && t[i][0] > h && t[i - 1][0] < h) {
        var a = t[i - 1], b = t[i], f = (h - a[0]) / (b[0] - a[0]);
        return [h, a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2]), a[3] + f * (b[3] - a[3])];
      }
    }
    return null;
  }
  function trackFeatures(d, when) {
    var h = (when - d.t0) / 3600e3, out = [];
    if (h < 0 || h > 240) { return emptyFC(); }
    function add(t, mean) {
      for (var i = 1; i < t.length; i++) {
        if (t[i][0] < h - TRK_WINDOW || t[i - 1][0] > h + TRK_WINDOW) { continue; }
        out.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: [[t[i - 1][2], t[i - 1][1]], [t[i][2], t[i][1]]] },
          properties: { c: trkColor((t[i][3] + t[i - 1][3]) / 2), mean: mean } });
      }
      var p = posAt(t, h);
      if (p) {
        out.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [p[2], p[1]] },
          properties: { c: trkColor(p[3]), mean: mean, t: mean ? d.label + ' mean ' + Math.round(p[3]) : '' } });
      }
    }
    Object.keys(d.members).forEach(function (m) { d.members[m].forEach(function (t) { add(t, 0); }); });
    d.means.forEach(function (t) { add(t, 1); });
    return { type: 'FeatureCollection', features: out };
  }
  function drawTracks(m, when, seq) {
    return Promise.all(TRACKS.map(function (k) {
      if (!S.lines[k.id]) { if (m.getSource(k.id)) { m.getSource(k.id).setData(emptyFC()); m.getSource(k.id + '-lb').setData(emptyFC()); } return null; }
      return loadTracks(k.ens).then(function (d) {
        if (m._pwa.trkSeq !== seq || !S.lines[k.id]) { return; }      // the user moved on while this loaded
        var fc = trackFeatures(d, when), first = !trackInfo[k.ens].seen;
        trackInfo[k.ens].seen = true;
        // labels get their own source: if the font fails to load, only the labels go missing
        var lb = { type: 'FeatureCollection', features: fc.features.filter(function (f) { return f.properties.t; }) };
        if (m.getSource(k.id)) { m.getSource(k.id).setData(fc); m.getSource(k.id + '-lb').setData(lb); }
        else {
          m.addSource(k.id, { type: 'geojson', data: fc });
          m.addSource(k.id + '-lb', { type: 'geojson', data: lb });
          var line = ['==', ['geometry-type'], 'LineString'], pt = ['==', ['geometry-type'], 'Point'];
          var dash = k.ens === 'gefs' ? { 'line-dasharray': [2.5, 1.5] } : {};
          function pn(o) { Object.keys(dash).forEach(function (q) { o[q] = dash[q]; }); return o; }
          m.addLayer({ id: k.id + '-m', type: 'line', source: k.id, filter: ['all', line, ['==', ['get', 'mean'], 0]], layout: { 'line-cap': 'butt' },
            paint: pn({ 'line-color': ['get', 'c'], 'line-width': 1.2, 'line-opacity': 0.55 }) });
          m.addLayer({ id: k.id + '-d', type: 'circle', source: k.id, filter: ['all', pt, ['==', ['get', 'mean'], 0]],
            paint: { 'circle-radius': 3.6, 'circle-color': ['get', 'c'], 'circle-stroke-color': '#fdfbf4', 'circle-stroke-width': 0.8 } });
          m.addLayer({ id: k.id + '-h', type: 'line', source: k.id, filter: ['all', line, ['==', ['get', 'mean'], 1]], layout: { 'line-cap': 'round' },
            paint: { 'line-color': '#fdfbf4', 'line-width': 6.5 } });
          m.addLayer({ id: k.id + '-b', type: 'line', source: k.id, filter: ['all', line, ['==', ['get', 'mean'], 1]], layout: { 'line-cap': 'butt' },
            paint: pn({ 'line-color': '#1e302b', 'line-width': 3.4 }) });
          m.addLayer({ id: k.id + '-l', type: 'symbol', source: k.id + '-lb',
            layout: { 'text-field': ['get', 't'], 'text-font': FONT, 'text-size': 12.5, 'text-offset': [0, k.ens === 'gefs' ? 1.3 : -1.3], 'text-allow-overlap': true },
            paint: { 'text-color': '#1e302b', 'text-halo-color': '#fdfbf4', 'text-halo-width': 2.2 } });
          m.addLayer({ id: k.id + '-c', type: 'circle', source: k.id, filter: ['all', pt, ['==', ['get', 'mean'], 1]],
            paint: { 'circle-radius': 6.5, 'circle-color': ['get', 'c'], 'circle-stroke-color': '#1e302b', 'circle-stroke-width': 2.2 } });
          m.moveLayer('city-dot'); m.moveLayer('city-lbl');
        }
        if (first) { updateLegend(); }
      }).catch(function (e) { console.warn(e); toast('Storm tracks are not available right now'); });
    }));
  }

  // ── draw one map ──────────────────────────────────────────────────────────
  var drawSeq = 0;
  function drawMap(which, model, run, when) {
    var m = maps[which];
    if (!m || !run) { return Promise.resolve(); }
    var seq = ++drawSeq;
    return Promise.all([m._pwa.ready, loadMeta(model, run)]).then(function (r) {
      var meta = r[1], fr = frameFor(meta, when), tag = $('tag-' + which);
      setBasemap(m);
      m._pwa.trkSeq = seq;
      var trkJob = drawTracks(m, when, seq);
      tag.innerHTML = '';
      var b = el('b', null, meta.label); tag.appendChild(b);
      tag.appendChild(document.createTextNode(', ' + runLabel(run) + ' run'));
      if (!fr) {
        tag.appendChild(el('span', 'miss', 'No data at this time'));
        clearShaded(m, []);
        ['mslp', 'z500', 'frz850', 'thk'].forEach(function (f) { m.getSource('ln-' + f).setData(emptyFC()); m.getSource('lb-' + f).setData(emptyFC()); });
        m.getSource('barbs').setData(emptyFC());
        return;
      }
      if (!fr.exact) { tag.appendChild(el('span', 'miss', 'Nearest frame: ' + meta.hours[fr.i] + ' h')); }
      var fields = activeShaded().filter(function (f) { return meta.fields[f]; });
      clearShaded(m, fields);
      var jobs = fields.map(function (f) {
        return loadSprite(model, run, f).then(function (data) {
          var c = m._pwa.canvases[f] || (m._pwa.canvases[f] = document.createElement('canvas'));
          var coords = drawField(meta, f, data, fr.i, c);
          var op = S.opacity[f] != null ? S.opacity[f] : (f === S.base ? 1 : 0.9);
          setShaded(m, f, c, coords, op);
        });
      });
      // lines
      var lineJobs = [
        ['mslp', 'mslp', range(940, 1068, 4)], ['z500', 'z500', range(462, 600, 6)], ['frz850', 't850', [0]],
        ['thk', 'thk', range(492, 582, 6)]
      ].map(function (L) {
        var src = m.getSource('ln-' + L[0]), lsrc = m.getSource('lb-' + L[0]);
        if (!S.lines[L[0]] || !meta.fields[L[1]]) { src.setData(emptyFC()); lsrc.setData(emptyFC()); return null; }
        return loadSprite(model, run, L[1]).then(function (data) {
          var fc = contourLines(meta, L[1], data, fr.i, L[2]);
          src.setData(fc); lsrc.setData(fc);
        });
      });
      var ovLines = activeLineOverlays().filter(function (f) { return meta.fields[f]; });
      (m._pwa.ovLines || []).forEach(function (f) {
        if (ovLines.indexOf(f) === -1) {
          ['ov-' + f + '-l', 'ov-' + f + '-n', 'ov-' + f].forEach(function (id) { if (m.getLayer(id)) { m.removeLayer(id); } });
          ['ov-' + f, 'ovl-' + f].forEach(function (id) { if (m.getSource(id)) { m.removeSource(id); } });
        }
      });
      m._pwa.ovLines = ovLines;
      var ovJobs = ovLines.map(function (f) {
        return loadSprite(model, run, f).then(function (data) {
          var fc = contourLines(meta, f, data, fr.i, LINE_LEVELS[f]);
          fc = { type: 'FeatureCollection', features: fc.features.map(function (ft) {
            return { type: 'Feature', geometry: ft.geometry,
              properties: { v: ft.properties.v, c: lineColor(f, ft.properties.v), neg: ft.properties.v < 0 ? 1 : 0,
                t: (f === 'qpf' || f === 'fgen700' || f === 'fgen850' || f === 'warm') ? String(ft.properties.v) : String(Math.round(ft.properties.v)) } };
          }) };
          if (!m.getSource('ov-' + f)) {
            m.addSource('ov-' + f, { type: 'geojson', data: fc });
            m.addSource('ovl-' + f, { type: 'geojson', data: fc });
            m.addLayer({ id: 'ov-' + f, type: 'line', source: 'ov-' + f, filter: ['==', ['get', 'neg'], 0], layout: { 'line-join': 'round' },
              paint: { 'line-color': ['get', 'c'], 'line-width': 2.2 } }, 'lines-top');
            m.addLayer({ id: 'ov-' + f + '-n', type: 'line', source: 'ov-' + f, filter: ['==', ['get', 'neg'], 1], layout: { 'line-join': 'round' },
              paint: { 'line-color': ['get', 'c'], 'line-width': 2.2, 'line-dasharray': [2, 1.5] } }, 'lines-top');
            m.addLayer({ id: 'ov-' + f + '-l', type: 'symbol', source: 'ovl-' + f, layout: { 'symbol-placement': 'line',
              'text-field': ['get', 't'], 'text-font': FONT, 'text-size': 11, 'symbol-spacing': 240 },
              paint: { 'text-color': ['get', 'c'], 'text-halo-color': '#fdfbf4', 'text-halo-width': 2 } }, 'lines-top');
          } else { m.getSource('ov-' + f).setData(fc); m.getSource('ovl-' + f).setData(fc); }
        });
      });
      var barbJob = null;
      if (S.lines.wind && meta.fields.u10) {
        barbJob = Promise.all([loadSprite(model, run, 'u10'), loadSprite(model, run, 'v10')]).then(function (uv) {
          m._pwa.barbArgs = [meta, uv[0], uv[1], fr.i];
          m.getSource('barbs').setData(barbFeatures(meta, uv[0], uv[1], fr.i, m));
        });
      } else { m._pwa.barbArgs = null; m.getSource('barbs').setData(emptyFC()); }
      m._pwa.meta = meta; m._pwa.frame = fr.i; m._pwa.model = model; m._pwa.run = run;
      return Promise.all(jobs.concat(lineJobs.filter(Boolean), ovJobs, [trkJob], barbJob ? [barbJob] : []));
    }).catch(function (e) { console.warn(e); });
  }
  function range(a, b, s) { var o = []; for (var v = a; v <= b; v += s) { o.push(v); } return o; }

  function primaryMeta() { return loadMeta(S.model, S.run); }
  // With "Plain map" as the base and data layers on, fade the atlas basemap to a pale
  // neutral so the shading reads; the full atlas colors return when nothing is shaded.
  var BASEMAP = { atlas: { bg: '#aac6c6', land: '#d8d8bf' }, quiet: { bg: '#e3e8ea', land: '#f4f3ef' } };
  function setBasemap(m) {
    if (!m || !m.getLayer('land')) { return; }
    var shaded = activeShaded().filter(function (f) { return f !== S.base; }).length > 0;
    var c = (S.base === 'none' && shaded) ? BASEMAP.quiet : BASEMAP.atlas;
    m.setPaintProperty('bg', 'background-color', c.bg);
    m.setPaintProperty('lakes', 'fill-color', c.bg);
    m.setPaintProperty('land', 'fill-color', c.land);
  }
  function render() {
    return primaryMeta().then(function (meta) {
      var i = Math.min(S.frame, meta.hours.length - 1), when = validAt(meta, i).getTime();
      updateWhen(meta, i);
      setBasemap(maps.a); setBasemap(maps.b);
      var p = [drawMap('a', S.model, S.run, when)];
      if (S.cmp) { p.push(drawMap('b', S.cmp, S.cmpRun, when)); }
      updateLegend();
      writeHash();
      drawColumns();
      return Promise.all(p);
    });
  }
  function updateWhen(meta, i) {
    var d = validAt(meta, i);
    $('when-main').textContent = fmtDay.format(d).replace(',', '') + ', ' + fmtHour.format(d);
    $('when-sub').textContent = 'Hour ' + meta.hours[i] + ' of the ' + runLabel(meta.run) + ' ' + meta.label + ' run';
    $('frame').value = i;
    drawStripCursor();
  }

  // ── timeline strip: day/night for Philadelphia + precipitation at Philly ──
  var stripState = null;
  function sunUp(d) {
    var doy = Math.floor((d - new Date(Date.UTC(d.getUTCFullYear(), 0, 0))) / 864e5);
    var decl = 23.44 * Math.sin(2 * Math.PI * (284 + doy) / 365) * Math.PI / 180;
    var lat = PHL.lat * Math.PI / 180;
    var solarHour = d.getUTCHours() + d.getUTCMinutes() / 60 + PHL.lon / 15;
    var ha = (solarHour - 12) * 15 * Math.PI / 180;
    return Math.sin(lat) * Math.sin(decl) + Math.cos(lat) * Math.cos(decl) * Math.cos(ha) > -0.01;
  }
  function drawStrip() {
    return primaryMeta().then(function (meta) {
      var cv = $('strip'), r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
      cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
      var x = cv.getContext('2d'), n = meta.hours.length, W = cv.width, H = cv.height;
      // the range input thumb travels between half-thumb insets
      var inset = 2 * dpr, colW = (W - 2 * inset) / Math.max(1, n - 1);
      function X(i) { return inset + i * colW; }
      x.clearRect(0, 0, W, H);
      var t0 = validAt(meta, 0).getTime(), t1 = validAt(meta, n - 1).getTime();
      function XT(t) { return inset + (t - t0) / (t1 - t0) * (W - 2 * inset); }
      for (var t = t0; t < t1; t += 1800e3) {
        if (!sunUp(new Date(t))) { x.fillStyle = 'rgba(5,10,20,.55)'; x.fillRect(XT(t), 0, XT(t + 1800e3) - XT(t) + 0.5, H); }
        else { x.fillStyle = 'rgba(91,155,224,.10)'; x.fillRect(XT(t), 0, XT(t + 1800e3) - XT(t) + 0.5, H); }
      }
      // day labels at ET midnight
      x.font = (12 * dpr) + 'px "Barlow Semi Condensed", sans-serif'; x.textBaseline = 'top';
      for (var tt = t0; tt <= t1; tt += 3600e3) {
        var d = new Date(tt);
        if (etHour(d) === 0) {
          var xx = XT(tt);
          x.fillStyle = 'rgba(231,238,248,.45)'; x.fillRect(xx, 0, dpr, H);
          x.fillStyle = 'rgba(231,238,248,.8)'; x.fillText(fmtDay.format(d).split(',')[0], xx + 4 * dpr, 3 * dpr);
        }
      }
      // frame ticks
      x.fillStyle = 'rgba(231,238,248,.35)';
      for (var i = 0; i < n; i++) { x.fillRect(X(i), H - 6 * dpr, dpr, 6 * dpr); }
      stripState = { X: X, n: n, dpr: dpr, W: W, H: H, base: x.getImageData(0, 0, W, H) };
      // Philadelphia precipitation bars
      if (meta.fields.prt) {
        loadSprite(meta.model, meta.run, 'prt').then(function (data) {
          var g = meta.grid, jx = Math.round((PHL.lon - g.lon0) / g.step), jy = Math.round((g.lat1 - PHL.lat) / g.step);
          var D = dec(meta, 'prt'), cols = S.cvd ? PT_COLORS_CVD : PT_COLORS, bw = Math.max(2 * dpr, colW * 0.7);
          for (var i2 = 0; i2 < n; i2++) {
            var k = data[i2 * g.nx * g.ny + jy * g.nx + jx], rate = D[k];
            if (rate < 0.004) { continue; }
            var hgt = Math.min(1, Math.log10(rate / 0.004) / Math.log10(1 / 0.004)) * (H * 0.55) + 3 * dpr;
            x.fillStyle = cols[k >> 6][Math.min(6, Math.max(2, Math.round(Math.log10(rate / 0.004) * 2)))];
            x.fillRect(X(i2) - bw / 2, H - 7 * dpr - hgt, bw, hgt);
          }
          stripState.base = x.getImageData(0, 0, W, H);
          drawStripCursor();
        }).catch(function () {});
      }
      drawStripCursor();
    });
  }
  function drawStripCursor() {
    if (!stripState) { return; }
    var x = $('strip').getContext('2d');
    x.putImageData(stripState.base, 0, 0);
  }

  // ── legend ────────────────────────────────────────────────────────────────
  function updateLegend() {
    var box = $('legend'); box.innerHTML = '';
    activeShaded().concat(activeLineOverlays()).forEach(function (f) {
      var info = ALL_LAYERS.filter(function (o) { return o.id === f; })[0];
      var L = el('div', 'leg'), nm = el('div', 'leg-name');
      nm.appendChild(el('span', null, info.name + (isLines(f) ? ' (lines)' : ''))); nm.appendChild(el('span', null, UNITS[f] === 'F' ? 'F' : (UNITS[f] || '')));
      L.appendChild(nm);
      if (f === 'prt') {
        var g = el('div', 'leg-pt'), cols = S.cvd ? PT_COLORS_CVD : PT_COLORS;
        ['Rain', 'Snow', 'Mix', 'Ice'].forEach(function (n, i) {
          g.appendChild(el('span', null, n));
          var bar = el('div', 'leg-bar'); bar.style.background = 'linear-gradient(90deg,' + cols[i].join(',') + ')';
          g.appendChild(bar);
        });
        L.appendChild(g);
        var tk = el('div', 'leg-ticks'); tk.style.marginLeft = '44px';
        ['light', 'moderate', 'heavy'].forEach(function (s) { tk.appendChild(el('span', null, s)); });
        L.appendChild(tk);
      } else {
        var bar2 = el('div', 'leg-bar'); bar2.style.background = rampCss(f); L.appendChild(bar2);
        var st = (S.cvd && RAMPS_CVD[f]) || RAMPS[f], lo = st[0][0], hi = st[st.length - 1][0];
        var ticks = el('div', 'leg-ticks'); ticks.style.position = 'relative'; ticks.style.height = '14px';
        (LEG_TICKS[f] || []).forEach(function (v) {
          var s = el('span', null, String(v)); s.style.position = 'absolute';
          s.style.left = Math.max(0, Math.min(94, (v - lo) / (hi - lo) * 100)) + '%'; s.style.transform = 'translateX(-50%)';
          ticks.appendChild(s);
        });
        L.appendChild(ticks);
      }
      box.appendChild(L);
    });
    var on = TRACKS.filter(function (k) { return S.lines[k.id]; });
    if (!on.length) { return; }
    var T = el('div', 'leg'), tn = el('div', 'leg-name');
    tn.appendChild(el('span', null, 'Storm tracks')); tn.appendChild(el('span', null, 'mb')); T.appendChild(tn);
    TRK_COLORS.forEach(function (c) {
      var row = el('div', 'leg-trk'), sw = el('i'); sw.style.background = c[1];
      row.appendChild(sw); row.appendChild(el('span', null, c[2])); T.appendChild(row);
    });
    on.forEach(function (k) {
      var d = trackInfo[k.ens];
      if (d) {
        T.appendChild(el('div', 'leg-trknote', d.label + (k.ens === 'gefs' ? ' (dashed)' : '') + ': ' + d.n_members + ' members, ' + runLabel(d.run) + ' run'));
      }
    });
    T.appendChild(el('div', 'leg-trknote', 'Dots: each low at this time. Bold: average track.'));
    box.appendChild(T);
  }

  // ── readout (hover) and point drawer (click) ──────────────────────────────
  function valueAt(meta, field, data, frame, lon, lat) {
    var g = meta.grid, x = Math.round((lon - g.lon0) / g.step), y = Math.round((g.lat1 - lat) / g.step);
    if (x < 0 || y < 0 || x >= g.nx || y >= g.ny) { return null; }
    var k = data[frame * g.nx * g.ny + y * g.nx + x];
    if (field === 'prt') { return { rate: dec(meta, 'prt')[k], type: k >> 6 }; }
    var v = dec(meta, field)[k];
    return v === v ? v : null;
  }
  function fmtVal(f, v) {
    if (v == null) { return '-'; }
    if (f === 'prt') { return v.rate < 0.004 ? 'None' : PT_NAMES[v.type] + ', ' + v.rate.toFixed(2) + ' in/hr'; }
    if (f === 't2') { return Math.round(v) + ' F'; }
    if (f === 't850') { return Math.round(v) + ' C'; }
    if (f === 'qpf') { return v.toFixed(2) + ' in'; }
    if (f === 'snow10' || f === 'snowku') { return v.toFixed(1) + ' in'; }
    if (f === 'mslp') { return Math.round(v) + ' mb'; }
    if (f === 'z500') { return Math.round(v) + ' dam'; }
    if (f === 'fgen700' || f === 'fgen850') { return v.toFixed(1); }
    if (f === 'warm') { return v.toFixed(1) + ' C aloft'; }
    if (f === 'qvec') { return (v > 0 ? '+' : '') + v.toFixed(1) + (v > 2 ? ' (lift)' : v < -2 ? ' (sinking)' : ''); }
    if (f === 'w700') { return (v > 0 ? '+' : '') + Math.round(v) + (v > 2 ? ' (rising)' : v < -2 ? ' (sinking)' : ''); }
    return Math.round(v) + (UNITS[f] ? ' ' + UNITS[f] : '');
  }
  var hoverTimer = null;
  function onHover(e) {
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(function () {
      var m = maps.a; if (!m._pwa.meta || S.tool !== 'point' && !$('drawer').hidden) { return; }
      var meta = m._pwa.meta, fr = m._pwa.frame, ll = e.lngLat, box = $('readout');
      var fields = activeShaded().concat(activeLineOverlays(), S.lines.mslp ? ['mslp'] : []).filter(function (f) { return meta.fields[f]; });
      Promise.all(fields.map(function (f) { return loadSprite(meta.model, meta.run, f); })).then(function (datas) {
        box.innerHTML = '';
        var city = nearestCity(ll.lng, ll.lat);
        box.appendChild(el('span', 'place', city ? 'Near ' + city : ll.lat.toFixed(2) + ', ' + ll.lng.toFixed(2)));
        fields.forEach(function (f, i) {
          var row = el('div');
          var nm = ALL_LAYERS.filter(function (o) { return o.id === f; })[0];
          row.appendChild(el('span', null, f === 'mslp' ? 'Pressure' : nm.name.replace(' (Kuchera)', ' Kuchera').replace('Precipitation type and rate', 'Precip')));
          row.appendChild(el('span', null, fmtVal(f, valueAt(meta, f, datas[i], fr, ll.lng, ll.lat))));
          box.appendChild(row);
        });
        box.hidden = false;
      });
    }, 40);
  }
  function openDrawer(lon, lat) {
    var drawer = $('drawer'), body = $('drawer-body');
    drawer.classList.remove('side'); $('col-bar').hidden = true;
    var city = nearestCity(lon, lat);
    $('drawer-title').textContent = 'Forecast ' + (city ? 'near ' + city : 'at ' + lat.toFixed(2) + ', ' + lon.toFixed(2));
    body.innerHTML = '<p class="sum">Loading...</p>';
    drawer.hidden = false; setDrawerMin(false);
    var list = [[S.model, S.run]];
    if (S.cmp) { list.push([S.cmp, S.cmpRun]); }
    Promise.all(list.map(function (mr) {
      return loadMeta(mr[0], mr[1]).then(function (meta) {
        var fs = ['t2', 'prt', 'snowku', 'snow10', 'qpf', 'gust'].filter(function (f) { return meta.fields[f]; });
        return Promise.all(fs.map(function (f) { return loadSprite(mr[0], mr[1], f); })).then(function (ds) {
          var series = { meta: meta };
          fs.forEach(function (f, i) {
            series[f] = meta.hours.map(function (h, k) { return valueAt(meta, f, ds[i], k, lon, lat); });
          });
          return series;
        });
      });
    })).then(function (all) { body.innerHTML = ''; body.appendChild(meteogram(all)); })
      .catch(function () { body.innerHTML = '<p class="sum">This forecast did not load. Check your connection and click the map again.</p>'; });
  }
  function meteogram(all) {
    var W = 980, H = 250, L = 44, R = 50, T = 26, B = 30, ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg'); svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    function E(tag, at, txt) { var e = document.createElementNS(ns, tag); for (var k in at) { e.setAttribute(k, at[k]); } if (txt != null) { e.textContent = txt; } svg.appendChild(e); return e; }
    var p = all[0], meta = p.meta, n = meta.hours.length;
    var t0 = validAt(meta, 0).getTime(), t1 = validAt(meta, n - 1).getTime();
    all.forEach(function (s) { var m = s.meta; t1 = Math.max(t1, validAt(m, m.hours.length - 1).getTime()); });
    function X(t) { return L + (t - t0) / (t1 - t0) * (W - L - R); }
    var temps = [];
    all.forEach(function (s) { (s.t2 || []).forEach(function (v) { if (v != null) { temps.push(v); } }); });
    var tmin = Math.floor((Math.min.apply(null, temps.concat([32])) - 4) / 10) * 10, tmax = Math.ceil((Math.max.apply(null, temps.concat([40])) + 4) / 10) * 10;
    function Y(v) { return T + (1 - (v - tmin) / (tmax - tmin)) * (H - T - B); }
    // night shading and day labels
    for (var t = t0; t < t1; t += 3600e3) {
      if (!sunUp(new Date(t))) { E('rect', { x: X(t), y: T, width: X(t + 3600e3) - X(t) + 0.3, height: H - T - B, fill: 'rgba(5,10,20,.5)' }); }
      if (etHour(new Date(t)) === 0) {
        E('line', { x1: X(t), x2: X(t), y1: T, y2: H - B, stroke: 'rgba(231,238,248,.25)' });
        E('text', { x: X(t) + 4, y: H - 10, fill: '#9aacc8', 'font-size': 12 }, fmtDay.format(new Date(t)).split(',')[0]);
      }
    }
    for (var gv = tmin; gv <= tmax; gv += 10) {
      E('line', { x1: L, x2: W - R, y1: Y(gv), y2: Y(gv), stroke: gv === 30 ? 'none' : 'rgba(231,238,248,.08)' });
      E('text', { x: L - 6, y: Y(gv) + 4, fill: '#9aacc8', 'font-size': 12, 'text-anchor': 'end' }, gv + 'F');
    }
    E('line', { x1: L, x2: W - R, y1: Y(32), y2: Y(32), stroke: '#7fd3ff', 'stroke-dasharray': '4 3', 'stroke-width': 1 });
    // precipitation bars (primary model)
    var cols = S.cvd ? PT_COLORS_CVD : PT_COLORS;
    if (p.prt) {
      var step = (validAt(meta, 1) - validAt(meta, 0));
      p.prt.forEach(function (v, i) {
        if (!v || v.rate < 0.004) { return; }
        var tv = validAt(meta, i).getTime(), hgt = Math.min(1, Math.log10(v.rate / 0.004) / Math.log10(1 / 0.004)) * (H - T - B) * 0.45 + 3;
        E('rect', { x: X(tv - step), y: H - B - hgt, width: Math.max(2, X(tv) - X(tv - step) - 1), height: hgt,
          fill: cols[v.type][Math.min(6, Math.max(2, Math.round(Math.log10(v.rate / 0.004) * 2)))], opacity: 0.9 });
      });
    }
    // temperature lines
    var lineCols = ['#f9997b', '#ebcc86'];
    all.forEach(function (s, si) {
      if (!s.t2) { return; }
      var d = '';
      s.t2.forEach(function (v, i) { if (v == null) { return; } d += (d ? 'L' : 'M') + X(validAt(s.meta, i).getTime()).toFixed(1) + ',' + Y(v).toFixed(1); });
      E('path', { d: d, fill: 'none', stroke: lineCols[si], 'stroke-width': 2.4, 'stroke-dasharray': si ? '6 4' : '' });
    });
    // snow totals on the right axis
    var snowMax = 0;
    all.forEach(function (s) { (s.snowku || s.snow10 || []).forEach(function (v) { snowMax = Math.max(snowMax, v || 0); }); });
    if (snowMax >= 0.1) {
      var smax = Math.max(2, Math.ceil(snowMax * 1.2));
      var YS = function (v) { return T + (1 - v / smax) * (H - T - B); };
      all.forEach(function (s, si) {
        var arr = s.snowku || s.snow10; if (!arr) { return; }
        var d2 = ''; arr.forEach(function (v, i) { d2 += (d2 ? 'L' : 'M') + X(validAt(s.meta, i).getTime()).toFixed(1) + ',' + YS(v || 0).toFixed(1); });
        E('path', { d: d2, fill: 'none', stroke: si ? '#c7b8ff' : '#8fb8ff', 'stroke-width': 2, 'stroke-dasharray': si ? '6 4' : '' });
      });
      for (var sv = 0; sv <= smax; sv += Math.max(1, Math.round(smax / 4))) {
        E('text', { x: W - R + 6, y: YS(sv) + 4, fill: '#8fb8ff', 'font-size': 12 }, sv + '"');
      }
    }
    // legend line
    var lx = L;
    all.forEach(function (s, si) {
      E('line', { x1: lx, x2: lx + 22, y1: 12, y2: 12, stroke: lineCols[si], 'stroke-width': 2.4, 'stroke-dasharray': si ? '6 4' : '' });
      var tx = E('text', { x: lx + 28, y: 16, fill: '#e7eef8', 'font-size': 13 }, s.meta.label + ' temperature');
      lx += 28 + s.meta.label.length * 7 + 100;
    });
    if (snowMax >= 0.1) { E('text', { x: lx, y: 16, fill: '#8fb8ff', 'font-size': 13 }, 'Snowfall total, Kuchera (right axis)'); }
    var wrap = el('div');
    var tot = function (s) { var q = s.qpf || []; return q.length ? (q[q.length - 1] || 0) : 0; };
    var sn = function (s) { var a = s.snowku || s.snow10 || []; return a.length ? (a[a.length - 1] || 0) : 0; };
    var sum = el('p', 'sum');
    var gustTxt = function (s) {
      var best = -1, bi = -1;
      (s.gust || []).forEach(function (v, i) { if (v != null && v > best) { best = v; bi = i; } });
      return bi < 0 ? '' : ', peak gust ' + Math.round(best) + ' mph ' + fmtWd.format(validAt(s.meta, bi)) + ' ' + fmtHour.format(validAt(s.meta, bi));
    };
    sum.innerHTML = all.map(function (s) {
      return '<b>' + s.meta.label + '</b>: ' + tot(s).toFixed(2) + ' in of precipitation, ' + sn(s).toFixed(1) + ' in of snow' + gustTxt(s) + ' (through hour ' + s.meta.hours[s.meta.hours.length - 1] + ')';
    }).join('&nbsp;&nbsp;&nbsp;');
    wrap.appendChild(sum); wrap.appendChild(svg);
    return wrap;
  }

  // ── skew-T and cross sections (columns.js) ────────────────────────────────
  var colSeq = 0;
  function r2(v) { return Math.round(v * 100) / 100; }
  function place(ll) { return nearestCity(ll[0], ll[1]) || ll[1].toFixed(1) + 'N ' + Math.abs(ll[0]).toFixed(1) + 'W'; }
  function onPick(e) {
    var ll = [e.lngLat.lng, e.lngLat.lat];
    if (S.tool === 'point') { openDrawer(ll[0], ll[1]); return; }
    if (S.tool === 'snd') { S.snd = ll; } else if (S.xs.length === 1) { S.xs.push(ll); } else { S.xs = [ll]; }
    drawMarks(); drawColumns(); writeHash();
  }
  function setTool(t) {
    S.tool = t;
    Array.prototype.forEach.call(document.querySelectorAll('.tool button'), function (b) { b.setAttribute('aria-checked', String(b.dataset.tool === t)); });
    $('drawer').hidden = true; $('readout').hidden = true;
    if (t === 'snd' && !S.snd) { S.snd = [PHL.lon, PHL.lat]; }
    drawMarks(); drawColumns(); writeHash();
  }
  function closeDrawer() { $('drawer').hidden = true; if (S.tool !== 'point') { if (S.tool === 'xs') { S.xs = []; } setTool('point'); } }
  function drawMarks() {
    ['a', 'b'].forEach(function (w) {
      var m = maps[w]; if (!m) { return; }
      (m._pwa.marks || []).forEach(function (k) { k.remove(); }); m._pwa.marks = [];
      var pts = S.tool === 'snd' && S.snd ? [S.snd] : S.tool === 'xs' ? S.xs : [];
      pts.forEach(function (ll, i) {
        var d = el('div', 'mark' + (S.tool === 'snd' ? ' pin' : ''), S.tool === 'xs' ? 'AB'[i] : '');
        var k = new maplibregl.Marker({ element: d, draggable: true }).setLngLat(ll).addTo(m);
        d.addEventListener('click', function (ev) { ev.stopPropagation(); });
        k.on('drag', function () { if (S.tool === 'xs') { var p = k.getLngLat(); S.xs[i] = [p.lng, p.lat]; drawPath(); } });
        k.on('dragend', function () { var p = k.getLngLat(); if (S.tool === 'snd') { S.snd = [p.lng, p.lat]; } else { S.xs[i] = [p.lng, p.lat]; } drawMarks(); drawColumns(); writeHash(); });
        m._pwa.marks.push(k);
      });
    });
    drawPath();
  }
  function drawPath() {
    ['a', 'b'].forEach(function (w) {
      var m = maps[w]; if (!m) { return; }
      m._pwa.ready.then(function () {
        var fc = emptyFC();
        if (S.tool === 'xs' && S.xs.length === 2) { fc.features.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: PWAColumns.great(S.xs[0], S.xs[1], 40).pts } }); }
        if (m.getSource('xs-path')) { m.getSource('xs-path').setData(fc); return; }
        m.addSource('xs-path', { type: 'geojson', data: fc });
        m.addLayer({ id: 'xs-halo', type: 'line', source: 'xs-path', layout: { 'line-cap': 'round' }, paint: { 'line-color': '#fdfbf4', 'line-width': 7, 'line-opacity': 0.9 } });
        m.addLayer({ id: 'xs-line', type: 'line', source: 'xs-path', layout: { 'line-cap': 'round' }, paint: { 'line-color': '#1e302b', 'line-width': 3 } });
      });
    });
  }
  // storm view: the model's precipitation rate at the ground along the slice (from the map layers)
  function addWeather(s, model, run, when) {
    return loadMeta(model, run).then(function (mm) {
      var fr = frameFor(mm, when); if (!fr || !mm.fields.prt) { return s; }
      return loadSprite(model, run, 'prt').then(function (data) {
        s.rate = s.pts.map(function (p) { var v = valueAt(mm, 'prt', data, fr.i, p[0], p[1]); return v ? v.rate : 0; }); return s;
      });
    }).catch(function () { return s; });
  }
  function townsOn(s) {
    var out = [];
    CITIES.forEach(function (c) {
      var bd = 1e9, bi = 0;
      s.pts.forEach(function (p, i) { var d = Math.hypot((p[0] - c[1]) * Math.cos(p[1] * Math.PI / 180), p[1] - c[2]) * 111; if (d < bd) { bd = d; bi = i; } });
      if (bd < Math.max(22, s.km * 0.035)) { out.push({ name: c[0], x: bi / (s.pts.length - 1), d: c[0] === 'Philadelphia' ? -1 : bd }); }
    });
    return out.sort(function (a, b) { return a.d - b.d; });
  }
  // shift the map so the chosen points are not under the panel
  function reveal() {
    var d = $('drawer'), full = $('maps'), side = d.classList.contains('side') && d.clientWidth < full.clientWidth - 60;
    var pad = { top: side ? 60 : 30, left: 30, right: side && !S.cmp ? d.offsetWidth + 20 : 30, bottom: side ? 30 : Math.min(d.offsetHeight + 28, full.clientHeight - 60) };
    var pts = S.tool === 'snd' ? [S.snd] : S.xs, m = maps.a, W = m.getContainer().clientWidth, H = m.getContainer().clientHeight;
    var hid = pts.some(function (p) { var q = m.project(p); return q.x < 20 || q.y < 30 || q.x > W - pad.right || q.y > H - pad.bottom; });
    if (!hid || H < 160) { return; }
    if (pts.length === 1) { m.easeTo({ center: pts[0], offset: [(pad.left - pad.right) / 2, (pad.top - pad.bottom) / 2], duration: 450 }); }
    else {
      m.fitBounds([[Math.min(pts[0][0], pts[1][0]), Math.min(pts[0][1], pts[1][1])], [Math.max(pts[0][0], pts[1][0]), Math.max(pts[0][1], pts[1][1])]],
        { padding: pad, maxZoom: m.getZoom(), duration: 450 });
    }
  }
  function radios(items, cur, label, pick) {
    var g = el('div', 'col-pick'); g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-label', label);
    items.forEach(function (it) {
      var b = el('button', null, it[1]); b.type = 'button'; b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(it[0] === cur));
      b.onclick = function () { pick(it[0]); }; g.appendChild(b);
    });
    return g;
  }
  function choose(items, cur, label, pick) {
    var s = el('select'); s.setAttribute('aria-label', label);
    items.forEach(function (it) { var o = el('option', null, it[1]); o.value = it[0]; o.selected = it[0] === cur; s.appendChild(o); });
    s.onchange = function () { pick(s.value); }; return s;
  }
  function drawColumns() {
    var seq = ++colSeq, drawer = $('drawer'), body = $('drawer-body'), hint = $('hint');
    var need = S.tool === 'xs' && S.xs.length < 2;
    hint.hidden = !need; if (need) { hint.textContent = S.xs.length ? 'Now pick point B' : 'Pick point A on the map'; }
    if (S.tool === 'point') { return; }
    if (need) { drawer.hidden = true; return; }
    function lowView() { return S.xf !== 'sky' && (S.xh ? S.xh === 'low' : ['force', 'fg', 'qg', 'w'].indexOf(S.xf) >= 0); }
    var C = PWAColumns, fresh = drawer.hidden, snd = S.tool === 'snd';
    drawer.classList.toggle('side', snd);
    if (fresh) { body.innerHTML = '<p class="sum">Loading...</p>'; drawer.hidden = false; setDrawerMin(false); }
    $('drawer-title').textContent = snd ? 'Skew-T: ' + place(S.snd) : place(S.xs[0]) + ' to ' + place(S.xs[1]);
    Promise.all([C.index(), primaryMeta()]).then(function (r) {
      var idx = r[0].models, main = r[1], when = validAt(main, Math.min(S.frame, main.hours.length - 1)).getTime();
      var model = idx[S.col] ? S.col : idx[S.model] ? S.model : idx.gfs ? 'gfs' : Object.keys(idx)[0];
      var run = idx[model].runs.indexOf(S.run) >= 0 ? S.run : idx[model].runs[0];
      return C.meta(model, run).then(function (meta) {
        if (seq !== colSeq) { return null; }
        var bar = $('col-bar'); bar.innerHTML = ''; bar.hidden = false;
        bar.appendChild(radios(['gfs', 'ifs', 'aifs', 'woofnam'].filter(function (m) { return idx[m]; }).map(function (m) { return [m, idx[m].label]; }), model, 'Model', function (m) { S.col = m; drawColumns(); }));
        if (!snd && (C.shades[S.xf].needs || []).some(function (v) { return meta.vars.indexOf(v) < 0; })) { S.xf = 'sky'; }
        if (!snd) {
          bar.appendChild(choose(Object.keys(C.shades).filter(function (k) { return (C.shades[k].needs || []).every(function (v) { return meta.vars.indexOf(v) >= 0; }); }).map(function (k) { return [k, C.shades[k].name]; }), S.xf, 'Shading', function (v) { S.xf = v; S.xh = null; drawColumns(); writeHash(); }));
          if (S.xf !== 'sky') {                                            // forcing lives in the lower and middle levels: start there
            bar.appendChild(choose([['low', 'Ground to 30,000 ft'], ['full', 'Full height']], lowView() ? 'low' : 'full', 'Height', function (v) { S.xh = v; drawColumns(); }));
          }
          if (S.xf !== 'sky' && S.xf !== 'force') { bar.appendChild(choose([['th', 'Potential temp. lines'], ['te', 'Theta-e lines']], S.xt, 'Lines', function (v) { S.xt = v; drawColumns(); })); }
        }
        function msg(t) { body.innerHTML = ''; body.appendChild(el('p', 'sum', t)); return null; }
        var pts = snd ? [S.snd] : S.xs;
        if (!pts.every(function (p) { return C.inside(meta, p[0], p[1]); })) {
          return msg(meta.label + ' data does not reach ' + (snd ? 'that spot' : 'both points') + '. ' + (model === 'woofnam' ? 'It covers the Northeast, Mid-Atlantic and Ohio Valley; pick another model above.' : 'Click inside the shaded map area.'));
        }
        if (!snd && C.great(pts[0], pts[1], 2).km < 60) { return msg('Those points are too close together. Drag A or B at least 40 miles apart.'); }
        var fr = frameFor(meta, when);
        if (!fr) { return msg(meta.label + ' has no data at this time. It runs through hour ' + meta.hours[meta.hours.length - 1] + '.'); }
        var h = meta.hours[fr.i], d = validAt(meta, fr.i);
        var cap = el('p', 'sum', meta.label + ' ' + runLabel(meta.run) + ' run, hour ' + h + ': ' + fmtDay.format(d) + ', ' + fmtHour.format(d) + ' ET.' +
          (!idx[S.model] && !S.col ? ' ' + main.label + ' is an average, so this uses one model.' : ''));
        var job = snd ? C.profile(meta, h, S.snd[0], S.snd[1]).then(C.sounding)
          : C.slice(meta, h, S.xs[0], S.xs[1], S.xf, S.xt === 'te', lowView()).then(function (s) { return S.xf === 'sky' ? addWeather(s, model, run, when) : s; }).then(function (s) { s.theta = S.xt; s.towns = townsOn(s); s.all = s.towns; return C.section(s, S.xf, body.clientWidth - 32, $('maps').clientHeight * (lowView() ? 0.86 : 0.78) - 188, cap); });
        return job.then(function (view) { if (seq === colSeq) { body.innerHTML = ''; if (snd) { body.appendChild(cap); } body.appendChild(view); if (fresh) { reveal(); } } });
      });
    }).catch(function (e) {
      console.warn(e);
      if (seq === colSeq) { body.innerHTML = '<p class="sum">This did not load. Check your connection and click the map again.</p>'; }
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll('.tool button'), function (b) { b.onclick = function () { if (b.dataset.tool === 'xs') { S.xs = []; } setTool(b.dataset.tool); }; });

  // ── controls ──────────────────────────────────────────────────────────────
  function buildModelButtons(boxId, cur, onPick, exclude) {
    var box = $(boxId); box.innerHTML = '';
    MODEL_ORDER.forEach(function (m) {
      if (!INDEX.models[m] || m === exclude) { return; }
      var b = el('button', 'model' + (m === 'blend' ? ' blend' : ''));
      b.type = 'button'; b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(m === cur));
      b.appendChild(el('b', null, INDEX.models[m].label)); b.appendChild(el('span', null, MODEL_INFO[m] || ''));
      b.onclick = function () { onPick(m); };
      box.appendChild(b);
    });
  }
  function buildRunButtons(boxId, model, cur, onPick) {
    var box = $(boxId); box.innerHTML = '';
    if (!model || !INDEX.models[model]) { return; }
    INDEX.models[model].runs.forEach(function (r, i) {
      var b = el('button', 'run', runLabel(r) + (i === 0 ? ' (latest)' : ''));
      b.type = 'button'; b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(r === cur));
      b.onclick = function () { onPick(r); };
      box.appendChild(b);
    });
  }
  function rebuildModelUI() {
    buildModelButtons('models', S.model, function (m) {
      keepTime(function () { S.model = m; S.run = INDEX.models[m].runs[0]; S.col = null; });
    });
    buildRunButtons('runs', S.model, S.run, function (r) { keepTime(function () { S.run = r; }); });
    $('cmp-group').hidden = !S.cmp;
    if (S.cmp) {
      buildModelButtons('cmp-models', S.cmp, function (m) { S.cmp = m; S.cmpRun = INDEX.models[m].runs[0]; rebuildModelUI(); render(); });
      buildRunButtons('cmp-runs', S.cmp, S.cmpRun, function (r) { S.cmpRun = r; rebuildModelUI(); render(); });
    }
    loadMeta(S.model, S.run).then(function (meta) {
      $('credit').innerHTML = '';
      $('credit').appendChild(document.createTextNode(meta.credit + '. Precipitation type: ' + meta.ptype_source + '. '));
      if (meta.method) { $('credit').appendChild(document.createTextNode(meta.method + ' ')); }
      $('credit').appendChild(document.createTextNode('Not an official NOAA/NWS forecast.'));
      buildLayerUI(meta);
    });
  }
  // switching model or run keeps the same valid time when possible
  function keepTime(change) {
    primaryMeta().then(function (old) {
      var when = validAt(old, Math.min(S.frame, old.hours.length - 1)).getTime();
      change();
      return primaryMeta().then(function (meta) {
        var fr = frameFor(meta, when); S.frame = fr ? fr.i : 0;
        $('frame').max = meta.hours.length - 1;
        rebuildModelUI(); drawStrip(); render();
      });
    });
  }
  function layerRow(box, item, kind, meta) {
    var avail = item.ens ? true : item.id === 'none' || item.id === 'wind' ? !!(item.id === 'none' || meta.fields.u10)
      : item.id === 'frz850' ? !!meta.fields.t850 : !!meta.fields[item.id];
    var on = kind === 'base' ? S.base === item.id : ((kind === 'over' || kind === 'diag') ? !!S.over[item.id] : !!S.lines[item.id]);
    var row = el('label', 'layer' + (on ? ' on' : '') + (avail ? '' : ' na'));
    var inp = el('input'); inp.type = kind === 'base' ? 'radio' : 'checkbox'; inp.name = kind; inp.checked = on && avail; inp.disabled = !avail;
    row.appendChild(inp);
    row.appendChild(el('span', 'nm', item.name));
    var rp = el('span', 'ramp');
    if (RAMPS[item.id] || item.id === 'prt') { rp.style.background = rampCss(item.id); }
    row.appendChild(rp);
    if (!avail) { row.appendChild(el('span', 'note', 'Not in this model')); }
    if (on && avail && (kind === 'over' || kind === 'diag') && canLine(item.id)) {
      var sw = el('span', 'mode');
      [['fill', 'Shade'], ['lines', 'Lines']].forEach(function (md) {
        var b = el('button', 'mode-btn', md[1]); b.type = 'button';
        var cur = isLines(item.id) ? 'lines' : 'fill';
        b.setAttribute('aria-pressed', String(cur === md[0]));
        b.onclick = function (e) {
          e.preventDefault(); e.stopPropagation();
          S.asLines[item.id] = md[0] === 'lines';
          buildLayerUI(meta); render();
        };
        sw.appendChild(b);
      });
      row.appendChild(sw);
    }
    if (on && avail && kind !== 'lines' && item.id !== 'none' && !isLines(item.id)) {
      var op = el('input', 'op'); op.type = 'range'; op.min = 20; op.max = 100;
      op.value = Math.round(100 * (S.opacity[item.id] != null ? S.opacity[item.id] : (kind === 'base' ? 1 : 0.9)));
      op.setAttribute('aria-label', item.name + ' opacity');
      op.oninput = function () {
        S.opacity[item.id] = op.value / 100;
        ['a', 'b'].forEach(function (w) { var m = maps[w]; if (m && m.getLayer('sh-' + item.id)) { m.setPaintProperty('sh-' + item.id, 'raster-opacity', S.opacity[item.id]); } });
      };
      op.onclick = function (e) { e.stopPropagation(); };
      row.appendChild(op);
    }
    inp.onchange = function () {
      if (kind === 'base') { S.base = item.id; }
      else if (kind === 'over' || kind === 'diag') {
        if (inp.checked && canLine(item.id) && S.asLines[item.id] == null) {
          // something already shaded on top of the base: bring this one in as lines
          var shadedNow = activeShaded().filter(function (f) { return f !== S.base; });
          S.asLines[item.id] = shadedNow.length > 0;
        }
        S.over[item.id] = inp.checked;
        if (!inp.checked) { delete S.asLines[item.id]; }
      }
      else { S.lines[item.id] = inp.checked; }
      if (inp.checked && kind !== 'base' && item.id !== 'wind' && item.id !== 'frz850' && meta.fields[item.id]) {
        row.classList.add('loading');
        loadSprite(meta.model, meta.run, item.id).then(function () { row.classList.remove('loading'); }, function () { row.classList.remove('loading'); });
      }
      buildLayerUI(meta); render();
    };
    box.appendChild(row);
  }
  function updateLayerSummary(boxId) {
    var group = $(boxId).parentElement;
    var summary = group.querySelector('summary');
    var count = summary.querySelector('.layer-count');
    if (!count) { count = el('span', 'layer-count'); summary.appendChild(count); }
    var selected = $(boxId).querySelectorAll('input:checked').length;
    count.textContent = selected ? selected + ' selected' : '';
  }
  function buildLayerUI(meta) {
    $('base').innerHTML = ''; $('over').innerHTML = ''; $('lines').innerHTML = ''; $('diag').innerHTML = '';
    BASE.forEach(function (b) { layerRow($('base'), b, 'base', meta); });
    OVER.forEach(function (o) { layerRow($('over'), o, 'over', meta); });
    DIAGS.forEach(function (o) { layerRow($('diag'), o, 'diag', meta); });
    LINES.forEach(function (l) { layerRow($('lines'), l, 'lines', meta); });
    $('tracks').innerHTML = ''; TRACKS.forEach(function (t) { layerRow($('tracks'), t, 'lines', meta); });
    ['base', 'over', 'diag', 'lines', 'tracks'].forEach(updateLayerSummary);
  }

  // ── playback ──────────────────────────────────────────────────────────────
  function setFrame(i) {
    primaryMeta().then(function (meta) {
      var n = meta.hours.length; S.frame = ((i % n) + n) % n; render();
    });
  }
  function play(on) {
    S.playing = on;
    $('play-icon').setAttribute('d', on ? 'M5 4h4v12H5zM11 4h4v12h-4z' : 'M6 4l10 6-10 6z');
    $('btn-play').setAttribute('aria-label', on ? 'Pause' : 'Play');
    clearTimeout(timer);
    if (!on) { return; }
    (function tick() {
      var t0 = performance.now();
      primaryMeta().then(function (meta) {
        S.frame = (S.frame + 1) % meta.hours.length;
        return render();
      }).then(function () {
        if (!S.playing) { return; }
        timer = setTimeout(tick, Math.max(30, +$('speed').value - (performance.now() - t0)));
      });
    })();
  }

  // ── compare mode ──────────────────────────────────────────────────────────
  var syncing = false;
  function sync(from, to) {
    from.on('move', function () {
      if (syncing || !to || !$('wrap-b') || $('wrap-b').hidden) { return; }
      syncing = true; to.jumpTo({ center: from.getCenter(), zoom: from.getZoom() }); syncing = false;
    });
  }
  function setCompare(on) {
    $('btn-compare').setAttribute('aria-pressed', String(on));
    $('btn-compare').textContent = on ? 'Single map' : 'Compare';
    $('wrap-b').hidden = !on;
    if (on) {
      if (!S.cmp) {
        var pick = ['ifs', 'gfs', 'blend', 'aifs'].filter(function (m) { return m !== S.model && INDEX.models[m]; })[0];
        S.cmp = pick; S.cmpRun = INDEX.models[pick].runs[0];
      }
      if (!maps.b) {
        maps.b = makeMap('map-b'); sync(maps.a, maps.b); sync(maps.b, maps.a);
        maps.b.on('click', onPick);
        maps.b.on('moveend', function () { refreshBarbs(maps.b); });
      }
      maps.b.jumpTo({ center: maps.a.getCenter(), zoom: maps.a.getZoom() });
    } else { S.cmp = null; S.cmpRun = null; }
    drawMarks();
    setTimeout(function () { maps.a.resize(); if (maps.b) { maps.b.resize(); } drawStrip(); }, 30);
    rebuildModelUI(); render();
  }
  function refreshBarbs(m) {
    if (m && m._pwa.barbArgs && S.lines.wind) {
      var a = m._pwa.barbArgs; m.getSource('barbs').setData(barbFeatures(a[0], a[1], a[2], a[3], m));
    }
  }

  // ── share links ───────────────────────────────────────────────────────────
  function writeHash() {
    if (!maps.a) { return; }
    var c = maps.a.getCenter();
    var parts = ['m=' + S.model, 'r=' + S.run, 'f=' + S.frame, 'b=' + S.base,
      'o=' + Object.keys(S.over).filter(function (k) { return S.over[k]; }).join(','),
      'l=' + Object.keys(S.lines).filter(function (k) { return S.lines[k]; }).join(','),
      'c=' + c.lng.toFixed(2) + ',' + c.lat.toFixed(2) + ',' + maps.a.getZoom().toFixed(1)];
    if (S.cmp) { parts.push('x=' + S.cmp, 'xr=' + S.cmpRun); }
    if (S.tool === 'snd' && S.snd) { parts.push('sk=' + S.snd.map(r2).join(',')); }
    if (S.tool === 'xs' && S.xs.length === 2) { parts.push('xs=' + S.xs[0].concat(S.xs[1]).map(r2).join(',') + ',' + S.xf); }
    if (S.cvd) { parts.push('cvd=1'); }
    if (!S.legend) { parts.push('lg=0'); }
    if (!S.panel) { parts.push('pn=0'); }
    var ln = Object.keys(S.asLines).filter(function (k) { return S.asLines[k] && S.over[k]; });
    if (ln.length) { parts.push('ln=' + ln.join(',')); }
    history.replaceState(null, '', '#' + parts.join('&'));
  }
  function readHash() {
    var h = {}; location.hash.replace(/^#/, '').split('&').forEach(function (kv) { var p = kv.split('='); if (p[0]) { h[p[0]] = decodeURIComponent(p[1] || ''); } });
    return h;
  }

  // ── start ─────────────────────────────────────────────────────────────────
  function start() {
    fetch(DATA + 'index.json?t=' + Math.floor(Date.now() / 120000), { cache: 'no-cache' }).then(function (r) { return r.json(); }).then(function (idx) {
      INDEX = idx;
      var h = readHash();
      var first = MODEL_ORDER.filter(function (m) { return idx.models[m]; })[0];
      S.model = idx.models[h.m] ? h.m : first;
      S.run = (idx.models[S.model].runs.indexOf(h.r) >= 0) ? h.r : idx.models[S.model].runs[0];
      if (h.b) { S.base = h.b; }
      if (h.o != null) { S.over = {}; h.o.split(',').forEach(function (k) { if (k) { S.over[k] = true; } }); }
      if (h.ln) { h.ln.split(',').forEach(function (k) { if (k) { S.asLines[k] = true; } }); }
      if (h.l != null) { S.lines = {}; h.l.split(',').forEach(function (k) { if (k) { S.lines[k] = true; } }); }
      if (h.cvd) { S.cvd = true; $('cvd').checked = true; }
      if (h.lg === '0') { setLegend(false); }
      if (h.pn === '0') { setPanel(false); }
      maps.a = makeMap('map-a');
      if (h.c) { var c = h.c.split(','); maps.a.jumpTo({ center: [+c[0], +c[1]], zoom: +c[2] }); }
      maps.a.on('mousemove', onHover);
      maps.a.on('mouseout', function () { $('readout').hidden = true; });
      maps.a.on('click', onPick);
      maps.a.on('moveend', function () { refreshBarbs(maps.a); writeHash(); });
      return primaryMeta().then(function (meta) {
        S.frame = h.f != null ? Math.min(+h.f, meta.hours.length - 1) : nowFrame(meta);
        $('frame').max = meta.hours.length - 1;
        rebuildModelUI();
        if (h.x && idx.models[h.x]) { S.cmp = h.x; S.cmpRun = idx.models[h.x].runs.indexOf(h.xr) >= 0 ? h.xr : idx.models[h.x].runs[0]; setCompare(true); }
        drawStrip();
        if (h.sk) { S.snd = h.sk.split(',').map(Number); setTool('snd'); }
        else if (h.xs) { var q = h.xs.split(','); S.xs = [[+q[0], +q[1]], [+q[2], +q[3]]]; if (PWAColumns.shades[q[4]]) { S.xf = q[4]; } setTool('xs'); }
        return render();
      });
    }).catch(function (e) {
      console.warn(e);
      var n = $('notice'); n.textContent = 'Model data is not loading right now. Check your connection, then reload the page.'; n.hidden = false;
    });
  }
  function nowFrame(meta) {
    var now = Date.now(), best = 0;
    for (var i = 0; i < meta.hours.length; i++) { if (validAt(meta, i).getTime() <= now) { best = i; } }
    return best;
  }

  $('frame').addEventListener('input', function () { play(false); S.frame = +this.value; render(); });
  $('btn-play').onclick = function () { play(!S.playing); };
  $('btn-compare').onclick = function () { setCompare($('btn-compare').getAttribute('aria-pressed') !== 'true'); };
  $('btn-share').onclick = function () {
    writeHash();
    var url = location.href;
    if (navigator.clipboard) { navigator.clipboard.writeText(url).then(function () { toast('Link copied'); }, function () { prompt('Copy this link', url); }); }
    else { prompt('Copy this link', url); }
  };
  $('btn-rail').onclick = function () {
    var r = $('rail'), open = !r.classList.contains('open');
    r.classList.toggle('open', open); this.setAttribute('aria-expanded', String(open));
  };
  $('drawer-close').onclick = function () { closeDrawer(); };
  function setLegend(on) {
    S.legend = on;
    $('legend').hidden = !on;
    $('btn-legend').setAttribute('aria-pressed', String(on));
    $('btn-legend').innerHTML = '<span class="long">' + (on ? 'Hide legend' : 'Show legend') + '</span><span class="short">Legend</span>';
    writeHash();
  }
  $('btn-legend').onclick = function () { setLegend(!S.legend); };

  // ── map size: hide the side panel, full-screen focus mode, minimized forecast graph ──
  function relayout() {
    ['a', 'b'].forEach(function (w) { if (maps[w]) { maps[w].resize(); refreshBarbs(maps[w]); } });
    if (INDEX) { drawStrip(); }
  }
  if (window.ResizeObserver) {
    var ro, roT; ro = new ResizeObserver(function () { clearTimeout(roT); roT = setTimeout(relayout, 60); });
    ro.observe(document.querySelector('.map-body'));
  }
  function setPanel(on) {
    S.panel = on;
    $('app').classList.toggle('no-rail', !on);
    $('btn-panel').setAttribute('aria-pressed', String(!on));
    $('btn-panel').textContent = on ? 'Hide panel' : 'Show panel';
    writeHash();
  }
  $('btn-panel').onclick = function () { setPanel(!S.panel); };
  function fsEl() { return document.fullscreenElement || document.webkitFullscreenElement; }
  function setFocus(on) {
    S.focus = on;
    $('app').classList.toggle('focus', on);
    $('btn-focus').setAttribute('aria-pressed', String(on));
    $('btn-focus').innerHTML = on ? '<span class="long">Exit full screen</span><span class="short">Exit</span>'
      : '<span class="long">Full screen</span><span class="short">Full</span>';
    var app = $('app');
    try {
      if (on && !fsEl()) {
        var req = app.requestFullscreen || app.webkitRequestFullscreen;
        if (req && (document.fullscreenEnabled || document.webkitFullscreenEnabled)) { var pr = req.call(app); if (pr && pr.catch) { pr.catch(function () {}); } }
      } else if (!on && fsEl()) {
        (document.exitFullscreen || document.webkitExitFullscreen).call(document);
      }
    } catch (err) { /* browser full screen is optional; the focus layout still applies */ }
  }
  $('btn-focus').onclick = function () { setFocus(!S.focus); };
  ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (ev) {
    document.addEventListener(ev, function () { if (!fsEl() && S.focus) { setFocus(false); } });
  });
  function setDrawerMin(min) {
    $('drawer').classList.toggle('min', min);
    $('drawer-min').textContent = min ? 'Expand' : 'Minimize';
    $('drawer-min').setAttribute('aria-expanded', String(!min));
  }
  $('drawer-min').onclick = function () { setDrawerMin(!$('drawer').classList.contains('min')); };
  $('cvd').onchange = function () {
    S.cvd = this.checked; contourCache = {};
    primaryMeta().then(function (meta) { buildLayerUI(meta); });
    drawStrip(); render();
  };
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && $('rail').classList.contains('open')) {
      $('rail').classList.remove('open'); $('btn-rail').setAttribute('aria-expanded', 'false');
      if ($('btn-rail').offsetWidth) { $('btn-rail').focus(); }
      return;
    }
    if (e.target && e.target.tagName === 'SUMMARY' && e.key === ' ') { return; }
    if (e.target && (e.target.tagName === 'INPUT' && e.target.type !== 'range' || e.target.tagName === 'SELECT')) { return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); play(false); setFrame(S.frame + 1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); play(false); setFrame(S.frame - 1); }
    else if (e.key === ' ' && e.target.tagName !== 'BUTTON') { e.preventDefault(); play(!S.playing); }
    else if (e.key === 'Escape') { closeDrawer(); }
    else if (e.key === 's' || e.key === 'S') { setTool('snd'); }
    else if (e.key === 'x' || e.key === 'X') { setTool('xs'); }
    else if (e.key === 'l' || e.key === 'L') { setLegend(!S.legend); }
    else if (e.key === 'c' || e.key === 'C') { setCompare($('btn-compare').getAttribute('aria-pressed') !== 'true'); }
    else if (e.key === 'p' || e.key === 'P') { setPanel(!S.panel); }
    else if (e.key === 'f' || e.key === 'F') { setFocus(!S.focus); }
  });
  var rz; window.addEventListener('resize', function () { clearTimeout(rz); rz = setTimeout(drawStrip, 120); });
  if (document.fonts && document.fonts.ready) { document.fonts.ready.then(function () { if (INDEX) { drawStrip(); } }); }
  window.PWALab = { maps: maps, state: S };
  start();
})();
