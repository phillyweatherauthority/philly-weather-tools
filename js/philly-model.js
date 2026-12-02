/* Philly Model viewer - phillyweatherauthority.com
   Draws NOAA RRFS data cut to the Philadelphia region (built every 6 hours by
   scripts/philly_model.py). Every hour of a field arrives in one small PNG, so
   moving between hours is instant. Tap anywhere for that spot's forecast. */
(function () {
  var root = document.getElementById('pwa-pm');
  if (!root) { return; }
  var BASE = root.getAttribute('data-src') ||
    'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/model-data/philly-model/';
  var TZ = { timeZone: 'America/New_York' };
  var COS = Math.cos(40 * Math.PI / 180);

  var TOWNS = [
    ['Philadelphia', 39.9526, -75.1635, 1], ['Allentown', 40.6023, -75.4714], ['Reading', 40.3356, -75.9269],
    ['Lancaster', 40.0379, -76.3055], ['Trenton', 40.2206, -74.7597], ['Wilmington', 39.7391, -75.5398],
    ['Doylestown', 40.3101, -75.1299], ['Norristown', 40.1215, -75.3399], ['West Chester', 39.9607, -75.6055],
    ['Media', 39.9168, -75.3877], ['Cherry Hill', 39.9348, -75.0307], ['Mount Holly', 39.9929, -74.7874],
    ['Atlantic City', 39.3643, -74.4229], ['Dover', 39.1582, -75.5244], ['Pottstown', 40.2454, -75.6496],
    ['Quakertown', 40.4418, -75.3416], ['Glassboro', 39.7029, -75.1118], ['Vineland', 39.4864, -75.0260],
    ['Princeton', 40.3573, -74.6672], ['Easton', 40.6884, -75.2207], ['Toms River', 39.9537, -74.1979],
    ['Cape May', 38.9351, -74.9060], ['Coatesville', 39.9832, -75.8238], ['Lansdale', 40.2415, -75.2838]
  ];

  // color scales: [upper bound, color]; values above the last bound use the last color
  var SCALES = {
    temp: { label: 'Temperature (F)', grad: [[-10, '#6b2d8c'], [0, '#5a4fcf'], [10, '#3b7ddd'], [20, '#5fb3f0'], [31.9, '#c4e8fb'], [32, '#d7f0c9'], [40, '#9fd89b'], [50, '#5fbf6e'], [58, '#e8e07a'], [66, '#f2b552'], [75, '#ee8a3c'], [85, '#de5a2f'], [95, '#b8302a'], [105, '#7d1a2c']], ticks: [0, 20, 32, 50, 70, 90], unit: '\u00b0' },
    gust: { label: 'Wind gusts (mph)', grad: [[0, '#f4f7fa'], [15, '#cfe3f0'], [25, '#8fc0e0'], [35, '#f2d36b'], [45, '#ef9a45'], [55, '#dc4b3a'], [70, '#8e2c8c']], ticks: [10, 25, 40, 55, 70], unit: '' },
    qpf: { label: 'Total rain + melted snow (in)', stops: [[0.01, null], [0.1, '#c9ebc3'], [0.25, '#8fd18a'], [0.5, '#4fb06a'], [0.75, '#2a8a5a'], [1, '#f2d36b'], [1.5, '#ef9a45'], [2, '#dc4b3a'], [3, '#a8325f'], [99, '#7b3fa0']] },
    snow: { label: 'Total snowfall (in, 10:1-type model snow)', stops: [[0.1, null], [1, '#d4e6f7'], [2, '#a9cbef'], [3, '#7eaee6'], [4, '#5590d8'], [6, '#3a6fc4'], [8, '#6e55c2'], [12, '#9b4dbb'], [18, '#c94aa3'], [99, '#e07fbf']] }
  };
  var RAIN = [[20, '#9fd89b'], [30, '#4fb06a'], [40, '#f2d36b'], [50, '#ef8a3c'], [999, '#d23b2f']];
  var SNOW = [[20, '#a9cbef'], [30, '#6f9fe0'], [40, '#3a6fc4'], [999, '#24408f']];
  var SLEET = [[25, '#e3b5e0'], [999, '#b55fb0']];
  var FRZR = [[25, '#f4a6b8'], [999, '#d0386a']];
  var PRODUCTS = {
    precip: { name: 'Precip type', fields: ['radar', 'ptype', 'temp'] },
    temp: { name: 'Temperature', fields: ['temp'] },
    snow: { name: 'Total snow', fields: ['snow'] },
    qpf: { name: 'Total precip', fields: ['qpf'] },
    gust: { name: 'Wind gusts', fields: ['gust'] }
  };

  var el = function (c) { return root.querySelector(c); };
  var cv = el('.pwa-pm-map'), ctx = cv.getContext('2d');
  var slider = el('.pwa-pm-hr'), lbl = el('.pwa-pm-lbl'), playBtn = el('.pwa-pm-play');
  var legend = el('.pwa-pm-legend'), here = el('.pwa-pm-here'), metaEl = el('.pwa-pm-meta');
  var chart = el('.pwa-pm-chart'), cctx = chart.getContext('2d'), ptitle = el('.pwa-pm-ptitle'), psum = el('.pwa-pm-psum');
  var st = { prod: 'precip', i: 0, meta: null, data: {}, loading: {}, outlines: null, pt: { name: 'Philadelphia', lat: 39.9526, lon: -75.1635 }, timer: null };
  var off = document.createElement('canvas'), octx = off.getContext('2d');

  function hex(c) { return [parseInt(c.substr(1, 2), 16), parseInt(c.substr(3, 2), 16), parseInt(c.substr(5, 2), 16)]; }
  function lerp(grad, v) {
    if (v <= grad[0][0]) { return hex(grad[0][1]); }
    for (var i = 1; i < grad.length; i++) {
      if (v <= grad[i][0]) {
        var a = hex(grad[i - 1][1]), b = hex(grad[i][1]), t = (v - grad[i - 1][0]) / (grad[i][0] - grad[i - 1][0]);
        return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
      }
    }
    return hex(grad[grad.length - 1][1]);
  }
  function pick(stops, v) { for (var i = 0; i < stops.length; i++) { if (v < stops[i][0]) { return stops[i][1]; } } return stops[stops.length - 1][1]; }
  function val(f, b) { var e = st.meta.fields[f]; return b * e.scale + e.offset; }

  function loadField(f) {
    if (st.data[f] || st.loading[f]) { return st.loading[f] || Promise.resolve(); }
    st.loading[f] = fetch(BASE + f + '.png?r=' + encodeURIComponent(st.meta.run_utc))
      .then(function (r) { if (!r.ok) { throw new Error(r.status); } return r.blob(); })
      .then(function (b) { return createImageBitmap(b, { colorSpaceConversion: 'none', premultiplyAlpha: 'none' }); })
      .then(function (bmp) {
        var c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
        var x = c.getContext('2d', { willReadFrequently: true }); x.drawImage(bmp, 0, 0);
        var px = x.getImageData(0, 0, bmp.width, bmp.height).data, n = bmp.width * bmp.height, out = new Uint8Array(n);
        for (var k = 0; k < n; k++) { out[k] = px[k * 4]; }
        st.data[f] = out;
      });
    return st.loading[f];
  }
  function frame(f, i) {
    var g = st.meta.grid, n = g.nx * g.ny, d = st.data[f];
    return d ? d.subarray(i * n, (i + 1) * n) : null;
  }
  function ready(p) { return PRODUCTS[p].fields.every(function (f) { return st.data[f]; }); }

  function size() {
    var g = st.meta.grid, w = cv.clientWidth || cv.parentNode.clientWidth;
    var h = Math.round(w * g.ny / (g.nx * COS));
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    cv.style.height = h + 'px'; cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    return dpr;
  }
  function xy(lat, lon) {
    var g = st.meta.grid;
    return [(lon - g.lon_west) / g.step / (g.nx - 1) * cv.width, (g.lat_north - lat) / g.step / (g.ny - 1) * cv.height];
  }
  function draw() {
    if (!st.meta) { return; }
    var g = st.meta.grid, dpr = size(), img = octx.createImageData(g.nx, g.ny), p = img.data, i = st.i;
    off.width = g.nx; off.height = g.ny;
    var prod = st.prod;
    if (ready(prod)) {
      if (prod === 'precip') {
        var r = frame('radar', i), t = frame('ptype', i);
        for (var k = 0; k < r.length; k++) {
          var dbz = val('radar', r[k]);
          if (r[k] === 0 || dbz < 10) { continue; }
          var ty = t[k], sc = ty === 2 ? SNOW : ty === 3 ? SLEET : ty === 4 ? FRZR : RAIN;
          var c = hex(pick(sc, dbz));
          p[k * 4] = c[0]; p[k * 4 + 1] = c[1]; p[k * 4 + 2] = c[2]; p[k * 4 + 3] = ty === 0 ? 120 : 235;
        }
      } else {
        var d = frame(prod, i), SC = SCALES[prod], cache = {};
        for (var k2 = 0; k2 < d.length; k2++) {
          var b = d[k2], col = cache[b];
          if (col === undefined) {
            if (SC.grad) { col = cache[b] = lerp(SC.grad, val(prod, b)); } else { var s = pick(SC.stops, val(prod, b)); col = cache[b] = s ? hex(s) : null; }
          }
          if (!col) { continue; }
          p[k2 * 4] = col[0]; p[k2 * 4 + 1] = col[1]; p[k2 * 4 + 2] = col[2]; p[k2 * 4 + 3] = prod === 'temp' ? 200 : 225;
        }
      }
    }
    octx.putImageData(img, 0, 0);
    ctx.fillStyle = '#f7f9fb'; ctx.fillRect(0, 0, cv.width, cv.height);
    ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(off, 0, 0, cv.width, cv.height);
    if ((prod === 'precip' || prod === 'temp') && st.data.temp) { freezeLine(frame('temp', i), dpr); }
    lines(dpr); towns(dpr); marker(dpr);
    if (!ready(prod)) {
      ctx.fillStyle = 'rgba(29,61,82,.8)'; ctx.font = (14 * dpr) + 'px sans-serif'; ctx.fillText('Loading…', 12 * dpr, 24 * dpr);
    }
    label(); readout();
  }
  function freezeLine(tf, dpr) {
    // 32 F line by marching squares on the temperature grid
    var g = st.meta.grid, nx = g.nx, ny = g.ny, sx = cv.width / (nx - 1), sy = cv.height / (ny - 1);
    var T = function (j, i) { return val('temp', tf[j * nx + i]) - 32; };
    ctx.beginPath();
    for (var j = 0; j < ny - 1; j++) {
      for (var i = 0; i < nx - 1; i++) {
        var a = T(j, i), b = T(j, i + 1), c = T(j + 1, i + 1), d = T(j + 1, i), pts = [];
        if ((a < 0) !== (b < 0)) { pts.push([i + a / (a - b), j]); }
        if ((b < 0) !== (c < 0)) { pts.push([i + 1, j + b / (b - c)]); }
        if ((d < 0) !== (c < 0)) { pts.push([i + d / (d - c), j + 1]); }
        if ((a < 0) !== (d < 0)) { pts.push([i, j + a / (a - d)]); }
        if (pts.length >= 2) {
          ctx.moveTo(pts[0][0] * sx, pts[0][1] * sy); ctx.lineTo(pts[1][0] * sx, pts[1][1] * sy);
          if (pts.length === 4) { ctx.moveTo(pts[2][0] * sx, pts[2][1] * sy); ctx.lineTo(pts[3][0] * sx, pts[3][1] * sy); }
        }
      }
    }
    ctx.strokeStyle = '#1f4fbf'; ctx.lineWidth = 2.2 * dpr; ctx.setLineDash([6 * dpr, 4 * dpr]); ctx.stroke(); ctx.setLineDash([]);
  }
  function lines(dpr) {
    if (!st.outlines) { return; }
    [['county', 'rgba(70,85,100,.35)', 0.8], ['state', 'rgba(40,50,60,.8)', 1.6]].forEach(function (s) {
      ctx.beginPath();
      st.outlines[s[0]].forEach(function (ln) {
        ln.forEach(function (q, k) { var a = xy(q[1], q[0]); if (k) { ctx.lineTo(a[0], a[1]); } else { ctx.moveTo(a[0], a[1]); } });
      });
      ctx.strokeStyle = s[1]; ctx.lineWidth = s[2] * dpr; ctx.stroke();
    });
  }
  function towns(dpr) {
    var small = cv.clientWidth < 520;
    ctx.textBaseline = 'middle';
    TOWNS.forEach(function (t) {
      if (small && !t[3] && ['Allentown', 'Reading', 'Lancaster', 'Trenton', 'Wilmington', 'Atlantic City', 'Dover', 'Doylestown', 'West Chester', 'Vineland', 'Toms River'].indexOf(t[0]) < 0) { return; }
      var a = xy(t[1], t[2]);
      ctx.fillStyle = '#1d3d52'; ctx.beginPath(); ctx.arc(a[0], a[1], (t[3] ? 3.5 : 2.2) * dpr, 0, 6.3); ctx.fill();
      ctx.font = (t[3] ? 'bold ' : '') + ((small ? 10 : 11.5) * dpr) + 'px sans-serif';
      ctx.lineWidth = 3 * dpr; ctx.lineJoin = 'round'; ctx.strokeStyle = 'rgba(255,255,255,.85)';
      var txt = t[0] + townVal(t), tw = ctx.measureText(txt).width, tx = a[0] + 5 * dpr;
      if (tx + tw > cv.width - 2 * dpr) { tx = a[0] - 5 * dpr - tw; }
      ctx.strokeText(txt, tx, a[1]); ctx.fillText(txt, tx, a[1]);
    });
  }
  function townVal(t) {
    var p = st.prod, k = cell(t[1], t[2]);
    if (p === 'precip' || k < 0 || !st.data[p]) { return ''; }
    var v = val(p, at(p, st.i, k));
    if (p === 'temp') { return ' ' + Math.round(v) + '\u00b0'; }
    if (p === 'gust') { return ' ' + Math.round(v); }
    if (p === 'snow') { return v >= 0.1 ? ' ' + v.toFixed(1) + '"' : ''; }
    return v >= 0.01 ? ' ' + v.toFixed(2) + '"' : '';
  }
  function marker(dpr) {
    var a = xy(st.pt.lat, st.pt.lon);
    ctx.strokeStyle = '#d6336c'; ctx.lineWidth = 3 * dpr; ctx.beginPath(); ctx.arc(a[0], a[1], 7 * dpr, 0, 6.3); ctx.stroke();
  }
  function cell(lat, lon) {
    var g = st.meta.grid, j = Math.round((g.lat_north - lat) / g.step), i = Math.round((lon - g.lon_west) / g.step);
    if (i < 0 || j < 0 || i >= g.nx || j >= g.ny) { return -1; }
    return j * g.nx + i;
  }
  var PT = ['', 'rain', 'snow', 'sleet', 'freezing rain'];
  function at(f, i, k) { var fr = frame(f, i); return fr ? fr[k] : null; }
  function describe(i, k) {
    var bits = [];
    if (st.data.temp) { bits.push(Math.round(val('temp', at('temp', i, k))) + '°F'); }
    if (st.data.radar) {
      var dbz = val('radar', at('radar', i, k)), ty = st.data.ptype ? at('ptype', i, k) : 0;
      if (at('radar', i, k) > 0 && dbz >= 10 && ty) {
        bits.push((dbz < 25 ? 'light ' : dbz < 40 ? '' : 'heavy ') + PT[ty]);
      } else { bits.push('dry'); }
    }
    if (st.data.gust) { bits.push('gusts ' + Math.round(val('gust', at('gust', i, k))) + ' mph'); }
    if (st.data.snow && val('snow', at('snow', i, k)) >= 0.1) { bits.push(val('snow', at('snow', i, k)).toFixed(1) + '" snow so far'); }
    return bits.join(', ');
  }
  function readout() {
    var k = cell(st.pt.lat, st.pt.lon);
    here.textContent = k < 0 ? '' : st.pt.name + ' at this hour: ' + describe(st.i, k) + '.';
  }
  function when(i) {
    var d = new Date(st.meta.valid_utc[i]);
    return d.toLocaleDateString('en-US', Object.assign({ weekday: 'short' }, TZ)) + ' ' +
      d.toLocaleTimeString('en-US', Object.assign({ hour: 'numeric' }, TZ));
  }
  function label() { lbl.textContent = when(st.i) + ' (+' + st.meta.hours[st.i] + 'h)'; slider.value = st.i; }
  function drawLegend() {
    if (st.prod === 'precip') {
      legend.innerHTML = [['Rain', RAIN], ['Snow', SNOW], ['Sleet', SLEET], ['Freezing rain', FRZR]].map(function (x) {
        return '<span class="pwa-pm-lg"><i style="background:linear-gradient(90deg,' + x[1].map(function (s) { return s[1]; }).join(',') + ')"></i>' + x[0] + '</span>';
      }).join('') + '<span class="pwa-pm-lg"><i class="pwa-pm-dash"></i>32°F line</span>';
      return;
    }
    var s = SCALES[st.prod];
    if (s.grad) {
      var g0 = s.grad[0][0], g1 = s.grad[s.grad.length - 1][0];
      legend.innerHTML = '<span class="pwa-pm-lgt">' + s.label + '</span><span class="pwa-pm-bar" style="background:linear-gradient(90deg,' +
        s.grad.map(function (x) { return x[1] + ' ' + ((x[0] - g0) / (g1 - g0) * 100).toFixed(1) + '%'; }).join(',') + ')">' +
        s.ticks.map(function (t) { return '<b style="left:' + ((t - g0) / (g1 - g0) * 100).toFixed(1) + '%">' + t + s.unit + '</b>'; }).join('') + '</span>';
      return;
    }
    legend.innerHTML = '<span class="pwa-pm-lgt">' + s.label + '</span>' + s.stops.map(function (x, k) {
      if (!x[1]) { return ''; }
      var lo = k ? s.stops[k - 1][0] : null;
      return '<span class="pwa-pm-sw" style="background:' + x[1] + '">' + (lo === null ? '&lt;' + x[0] : lo + '+') + '</span>';
    }).join('');
  }

  /* point forecast chart for the selected spot */
  function pointChart() {
    var k = cell(st.pt.lat, st.pt.lon), m = st.meta;
    if (k < 0 || !st.data.temp) { return; }
    var n = m.hours.length, w = chart.clientWidth, h = 170, dpr = Math.min(window.devicePixelRatio || 1, 2);
    chart.width = w * dpr; chart.height = h * dpr; chart.style.height = h + 'px';
    var c = cctx; c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, w, h);
    var temps = [], lo = 999, hi = -999;
    for (var i = 0; i < n; i++) { var t = val('temp', at('temp', i, k)); temps.push(t); lo = Math.min(lo, t); hi = Math.max(hi, t); }
    lo = Math.floor((lo - 3) / 5) * 5; hi = Math.ceil((hi + 3) / 5) * 5;
    var L = 30, R = w - 8, T = 10, B = h - 44, X = function (i) { return L + (R - L) * i / (n - 1); }, Y = function (v) { return B - (B - T) * (v - lo) / (hi - lo); };
    c.font = '11px sans-serif'; c.fillStyle = '#56677a'; c.strokeStyle = '#e3e8ee'; c.lineWidth = 1;
    for (var v = lo; v <= hi; v += (hi - lo > 30 ? 10 : 5)) { c.beginPath(); c.moveTo(L, Y(v)); c.lineTo(R, Y(v)); c.stroke(); c.fillText(v + '°', 2, Y(v) + 4); }
    if (lo < 32 && hi > 32) { c.strokeStyle = '#1f4fbf'; c.setLineDash([4, 3]); c.beginPath(); c.moveTo(L, Y(32)); c.lineTo(R, Y(32)); c.stroke(); c.setLineDash([]); }
    // day dividers
    c.fillStyle = '#56677a';
    for (var i2 = 0; i2 < n; i2++) {
      var d = new Date(m.valid_utc[i2]), hr = Number(d.toLocaleTimeString('en-US', Object.assign({ hour: 'numeric', hour12: false }, TZ)));
      if (hr === 0 || hr === 24) {
        c.strokeStyle = '#c9d3dd'; c.beginPath(); c.moveTo(X(i2), T); c.lineTo(X(i2), B + 22); c.stroke();
        c.fillText(d.toLocaleDateString('en-US', Object.assign({ weekday: 'short' }, TZ)), X(i2) + 3, h - 6);
      }
    }
    c.strokeStyle = '#d6336c'; c.lineWidth = 2; c.beginPath();
    temps.forEach(function (t, i) { if (i) { c.lineTo(X(i), Y(t)); } else { c.moveTo(X(i), Y(t)); } }); c.stroke();
    // precip strip
    if (st.data.radar && st.data.ptype) {
      for (var i3 = 0; i3 < n; i3++) {
        var dbz = val('radar', at('radar', i3, k)), ty = at('ptype', i3, k);
        if (at('radar', i3, k) === 0 || dbz < 10 || !ty) { continue; }
        c.fillStyle = pick(ty === 2 ? SNOW : ty === 3 ? SLEET : ty === 4 ? FRZR : RAIN, dbz);
        c.fillRect(X(i3) - (R - L) / n / 2, B + 6, Math.max(2, (R - L) / n), 12);
      }
    }
    c.strokeStyle = '#1d3d52'; c.lineWidth = 1; c.beginPath(); c.moveTo(X(st.i), T); c.lineTo(X(st.i), B + 18); c.stroke();
    var snow = st.data.snow ? val('snow', at('snow', n - 1, k)) : 0, qpf = st.data.qpf ? val('qpf', at('qpf', n - 1, k)) : 0;
    ptitle.textContent = 'Next ' + m.hours[n - 1] + ' hours at ' + st.pt.name;
    psum.textContent = 'Temperature ' + Math.round(Math.min.apply(null, temps)) + ' to ' + Math.round(Math.max.apply(null, temps)) + '°F. ' +
      'Total precip ' + qpf.toFixed(2) + ' in' + (snow >= 0.1 ? ', snowfall ' + snow.toFixed(1) + ' in.' : ', no meaningful snow.') +
      ' Colored strip: model precipitation type by hour.';
  }

  function setI(i) { var n = st.meta.hours.length; st.i = (i + n) % n; draw(); pointChart(); }
  function stop() { if (st.timer) { clearInterval(st.timer); st.timer = null; playBtn.textContent = 'Play'; } }
  root.querySelectorAll('[data-prod]').forEach(function (b) {
    b.addEventListener('click', function () {
      root.querySelectorAll('[data-prod]').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on'); st.prod = b.getAttribute('data-prod'); drawLegend(); draw();
      Promise.all(PRODUCTS[st.prod].fields.map(loadField)).then(function () { draw(); pointChart(); });
    });
  });
  slider.addEventListener('input', function () { stop(); setI(Number(slider.value)); });
  el('.pwa-pm-prev').addEventListener('click', function () { stop(); setI(st.i - 1); });
  el('.pwa-pm-next').addEventListener('click', function () { stop(); setI(st.i + 1); });
  playBtn.addEventListener('click', function () {
    if (st.timer) { stop(); return; }
    playBtn.textContent = 'Pause'; st.timer = setInterval(function () { setI(st.i + 1); }, 350);
  });
  cv.addEventListener('click', function (e) {
    var r = cv.getBoundingClientRect(), g = st.meta.grid;
    var fx = (e.clientX - r.left) / r.width, fy = (e.clientY - r.top) / r.height;
    var lon = g.lon_west + fx * (g.nx - 1) * g.step, lat = g.lat_north - fy * (g.ny - 1) * g.step, best = null, bd = 9;
    TOWNS.forEach(function (t) { var d = Math.hypot((t[1] - lat), (t[2] - lon) * COS); if (d < bd) { bd = d; best = t; } });
    st.pt = { lat: lat, lon: lon, name: best && bd < 0.06 ? best[0] : 'this spot (' + lat.toFixed(2) + ', ' + lon.toFixed(2) + ')' };
    if (best && bd < 0.06) { st.pt.lat = best[1]; st.pt.lon = best[2]; }
    draw(); pointChart();
  });
  window.addEventListener('resize', function () { if (st.meta) { draw(); pointChart(); } });

  fetch(BASE + 'meta.json?t=' + Math.floor(Date.now() / 300000)).then(function (r) { return r.json(); }).then(function (m) {
    st.meta = m;
    slider.max = m.hours.length - 1;
    // start at the current hour (or the first one)
    var nowMs = Date.now(), best = 0;
    m.valid_utc.forEach(function (v, i) { if (new Date(v).getTime() <= nowMs) { best = i; } });
    st.i = best;
    var run = new Date(m.run_utc);
    metaEl.textContent = 'NOAA RRFS ' + run.toISOString().substr(11, 2) + 'Z run from ' +
      run.toLocaleString('en-US', Object.assign({ weekday: 'short', hour: 'numeric', minute: '2-digit' }, TZ)) +
      '. Updates every 6 hours. Model output, not an official forecast.';
    drawLegend(); draw();
    fetch(BASE + 'outlines.json?r=1').then(function (r) { return r.json(); }).then(function (o) { st.outlines = o; draw(); });
    return Promise.all(PRODUCTS[st.prod].fields.map(loadField)).then(function () {
      draw(); pointChart();
      return Promise.all(['snow', 'qpf', 'gust'].map(loadField));
    }).then(function () { readout(); pointChart(); });
  }).catch(function () {
    metaEl.textContent = 'The Philly Model could not load right now. Try again in a few minutes.';
  });
})();
