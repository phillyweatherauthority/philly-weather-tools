/* Model Lab soundings and cross sections - Philadelphia Weather Authority.
   Reads full model columns (column-data branch: one 8-bit PNG per variable and hour, pressure
   levels stacked) and draws a skew-T with hodograph, or a vertical slice between two points. */
(function (root) {
  'use strict';
  var DATA = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/column-data/';
  var KT = 1.94384, RD = 287.047, CP = 1005.7, G = 9.80665, LV = 2.501e6, EPS = 0.62198, KAPPA = RD / CP;

  // ── thermodynamics (temperatures in C, pressure in mb) ────────────────────
  function es(t) { return 6.112 * Math.exp(17.67 * t / (t + 243.5)); }
  function dewFromE(e) { var l = Math.log(Math.max(e, 1e-6) / 6.112); return 243.5 * l / (17.67 - l); }
  function dewpoint(t, rh) { return dewFromE(es(t) * Math.max(rh, 0.5) / 100); }
  function mix(p, td) { var e = Math.min(es(td), 0.5 * p); return EPS * e / (p - e); }              // kg/kg
  function theta(p, t) { return (t + 273.15) * Math.pow(1000 / p, KAPPA); }
  function tvirt(t, r) { return (t + 273.15) * (1 + r / EPS) / (1 + r); }                            // K
  function thetaE(p, t, td) {                                                                        // Bolton 1980
    var tk = t + 273.15, tdk = td + 273.15, r = mix(p, td), e = es(td);
    var tl = 56 + 1 / (1 / (tdk - 56) + Math.log(tk / tdk) / 800);
    var thl = tk * Math.pow(1000 / (p - e), KAPPA) * Math.pow(tk / tl, 0.28 * r);
    return thl * Math.exp((3036 / tl - 1.78) * r * (1 + 0.448 * r));
  }
  function lcl(p, t, td) {
    var tk = t + 273.15, tdk = td + 273.15, tl = 1 / (1 / (tdk - 56) + Math.log(tk / tdk) / 800) + 56;
    return { p: p * Math.pow(tl / tk, 1 / KAPPA), t: tl - 273.15 };
  }
  function dMoist(p, t) {                                                                            // dT/dp, C per mb
    var tk = t + 273.15, r = mix(p, t);
    return (RD * tk + LV * r) / (CP + LV * LV * r * EPS / (RD * tk * tk)) / p;
  }
  function moistTo(p0, t0, p1) {                                                                     // along a moist adiabat
    var n = Math.max(1, Math.ceil(Math.abs(p1 - p0) / 5)), h = (p1 - p0) / n, p = p0, t = t0;
    for (var i = 0; i < n; i++) {
      var k1 = dMoist(p, t), k2 = dMoist(p + h / 2, t + h * k1 / 2), k3 = dMoist(p + h / 2, t + h * k2 / 2), k4 = dMoist(p + h, t + h * k3);
      t += h * (k1 + 2 * k2 + 2 * k3 + k4) / 6; p += h;
    }
    return t;
  }
  function wetBulb(p, t, td) { var c = lcl(p, t, td); return c.p >= p - 0.5 ? t : moistTo(c.p, c.t, p); }

  // profile: {p, t, td, u, v (m/s), w} arrays from the ground up -> interpolated value at a pressure
  function at(pr, k, p) {
    var P = pr.p, a = pr[k];
    if (p >= P[0]) { return a[0]; }
    for (var i = 1; i < P.length; i++) {
      if (P[i] <= p) { var f = Math.log(P[i - 1] / p) / Math.log(P[i - 1] / P[i]); return a[i - 1] + f * (a[i] - a[i - 1]); }
    }
    return a[a.length - 1];
  }
  function heights(pr) {                                                                             // metres above ground
    var z = [0];
    for (var i = 1; i < pr.p.length; i++) {
      var tv = (tvirt(pr.t[i], mix(pr.p[i], pr.td[i])) + tvirt(pr.t[i - 1], mix(pr.p[i - 1], pr.td[i - 1]))) / 2;
      z.push(z[i - 1] + RD * tv / G * Math.log(pr.p[i - 1] / pr.p[i]));
    }
    return z;
  }
  function pAtZ(pr, z) {
    for (var i = 1; i < pr.z.length; i++) {
      if (pr.z[i] >= z) { var f = (z - pr.z[i - 1]) / (pr.z[i] - pr.z[i - 1]); return pr.p[i - 1] * Math.pow(pr.p[i] / pr.p[i - 1], f); }
    }
    return pr.p[pr.p.length - 1];
  }
  function zAtP(pr, p) { return at(pr, 'z', p); }

  // lift a parcel; trace is [[p, t], ...] from its start to the top of the profile
  function parcel(pr, p0, t0, td0) {
    var c = lcl(p0, t0, td0), r0 = mix(p0, td0), top = pr.p[pr.p.length - 1], trace = [], th = theta(p0, t0);
    var cape = 0, cin = 0, buoy = [], prevP = p0, tm = c.t, lastMoist = c.p;
    for (var p = p0; p >= top; p -= 5) {
      var t;
      if (p >= c.p) { t = th * Math.pow(p / 1000, KAPPA) - 273.15; }
      else { tm = moistTo(lastMoist, tm, p); lastMoist = p; t = tm; }
      trace.push([p, t]);
      var pv = tvirt(t, p >= c.p ? r0 : mix(p, t)), ev = tvirt(at(pr, 't', p), mix(p, at(pr, 'td', p)));
      buoy.push([p, pv - ev]);
      prevP = p;
    }
    // equilibrium level: highest crossing from buoyant to stable; LFC: base of the layer holding most energy
    var el = null, lfc = null, i;
    for (i = buoy.length - 1; i > 0; i--) { if (buoy[i][1] <= 0 && buoy[i - 1][1] > 0) { el = buoy[i][0]; break; } }
    if (el == null && buoy.length && buoy[buoy.length - 1][1] > 0) { el = buoy[buoy.length - 1][0]; }
    if (el != null) {
      for (i = 0; i < buoy.length; i++) { if (buoy[i][0] <= c.p && buoy[i][1] > 0 && buoy[i][0] > el) { lfc = buoy[i][0]; break; } }
    }
    if (lfc != null) {
      for (i = 1; i < buoy.length; i++) {
        var pa = buoy[i - 1][0], pb = buoy[i][0], b = (buoy[i][1] + buoy[i - 1][1]) / 2 * RD * Math.log(pa / pb);
        if (pb >= lfc) { cin += Math.min(0, b); }
        else if (pb >= el) { cape += Math.max(0, b); }
      }
    }
    return { p0: p0, t0: t0, td0: td0, lcl: c, lfc: lfc, el: el, cape: cape, cin: cin, trace: trace, buoy: buoy };
  }
  function wind(pr, z) { var p = pAtZ(pr, z); return [at(pr, 'u', p), at(pr, 'v', p)]; }
  function meanWind(pr, z0, z1) {                                                                    // pressure-weighted
    var p0 = pAtZ(pr, z0), p1 = pAtZ(pr, z1), n = 40, s = [0, 0];
    for (var i = 0; i < n; i++) { var p = p0 + (p1 - p0) * (i + 0.5) / n; s[0] += at(pr, 'u', p) / n; s[1] += at(pr, 'v', p) / n; }
    return s;
  }
  function bunkers(pr) {                                                                             // right-moving storm motion
    var m = meanWind(pr, 0, 6000), a = meanWind(pr, 0, 500), b = meanWind(pr, 5500, 6000);
    var sx = b[0] - a[0], sy = b[1] - a[1], s = Math.hypot(sx, sy) || 1;
    return [m[0] + 7.5 * sy / s, m[1] - 7.5 * sx / s];
  }
  function srh(pr, depth, c) {
    var h = 0, w0 = wind(pr, 0);
    for (var z = 100; z <= depth; z += 100) {
      var w1 = wind(pr, z);
      h += (w1[0] - c[0]) * (w0[1] - c[1]) - (w0[0] - c[0]) * (w1[1] - c[1]);
      w0 = w1;
    }
    return h;
  }
  // What a snowflake becomes on the way down (after Bourgouin 2000, on the wet-bulb profile): melting
  // energy in warm layers, then refreezing energy in cold ones. tw(p) in C; returns [[p, state], ...].
  function journey(tw, top, ps) {
    var melt = 0, cold = 0, base = 'snow', s = 'snow', out = [], dp = 5;
    for (var p = top; p <= ps; p += dp) {
      var t = tw(p), e = RD * Math.abs(t) * dp / p;
      if (t > 0) {
        if (cold > 0) { if (s === 'sleet') { base = 'sleet'; melt = 0; } cold = 0; }
        melt += e; s = melt < 5.6 ? base : melt < 13.2 ? 'mix' : 'rain';
      } else if (melt >= 5.6) {
        cold += e; s = cold > 66 + 0.66 * melt ? 'sleet' : cold > 46 + 0.66 * melt || melt < 13.2 ? 'mix' : 'rain';
      }
      out.push([p, s]);
    }
    if (s === 'rain' && tw(ps) <= 0) {                                        // supercooled: freezes on contact
      out[out.length - 1][1] = 'ice';
    }
    return out;
  }
  var FALL = { snow: ['Snow', '#5e9cf0'], mix: ['Mix', '#bf55b6'], rain: ['Rain', '#2fa64b'], sleet: ['Sleet', '#9d3698'], ice: ['Freezing rain', '#dc3434'] };
  function analyze(pr) {
    pr.z = heights(pr);
    var ps = pr.p[0], o = { ps: ps }, i;
    o.sb = parcel(pr, ps, pr.t[0], pr.td[0]);
    // most unstable parcel in the lowest 300 mb
    var best = -1, bp = ps;
    for (var p = ps; p >= ps - 300; p -= 10) { var te = thetaE(p, at(pr, 't', p), at(pr, 'td', p)); if (te > best) { best = te; bp = p; } }
    o.mu = bp > ps - 5 ? o.sb : parcel(pr, bp, at(pr, 't', bp), at(pr, 'td', bp));
    if (o.sb.cape > o.mu.cape) { o.mu = o.sb; }
    // mixed layer: lowest 100 mb
    var th = 0, r = 0, n = 0;
    for (p = ps; p >= ps - 100; p -= 5) { th += theta(p, at(pr, 't', p)); r += mix(p, at(pr, 'td', p)); n++; }
    th /= n; r /= n;
    o.ml = parcel(pr, ps, th * Math.pow(ps / 1000, KAPPA) - 273.15, dewFromE(ps * r / (EPS + r)));
    var pw = 0;
    for (p = ps; p - 5 >= pr.p[pr.p.length - 1]; p -= 5) { pw += mix(p - 2.5, at(pr, 'td', p - 2.5)) * 500 / G; }
    o.pw = pw / 25.4;
    // (wet bulb first: the melting-layer and flake calculations need it)
    // every crossing of 0 C, by temperature and by wet bulb
    pr.tw = pr.p.map(function (q, k) { return wetBulb(q, pr.t[k], pr.td[k]); });
    function zeros(k) {
      var out = [], a0 = at(pr, k, ps);
      for (var q = ps - 5; q >= 400; q -= 5) { var a1 = at(pr, k, q); if ((a0 > 0) !== (a1 > 0)) { out.push({ p: q, z: zAtP(pr, q), up: a1 > 0 }); } a0 = a1; }
      return out;
    }
    o.fall = journey(function (q) { return at(pr, 'tw', q); }, 400, ps); o.ends = o.fall[o.fall.length - 1][1];
    o.frz = zeros('t'); o.wbz = zeros('tw');
    // warmest air above the lowest 25 mb up to 600 mb, for sleet and freezing rain
    o.warm = -99; o.warmP = null;
    for (p = ps - 25; p >= 600; p -= 5) { var tt = at(pr, 't', p); if (tt > o.warm) { o.warm = tt; o.warmP = p; } }
    // dendritic growth zone: first layer from -12 to -18 C
    var d0 = null, d1 = null;
    for (p = ps; p >= 250; p -= 5) {
      tt = at(pr, 't', p);
      if (tt <= -12 && tt >= -18) { if (d0 == null) { d0 = p; } d1 = p; } else if (d0 != null && tt < -18) { break; }
    }
    if (d0 != null) {
      var rhs = 0, m = 0, up = -999;
      for (p = d0; p >= d1; p -= 5) { rhs += 100 * es(at(pr, 'td', p)) / es(at(pr, 't', p)); m++; if (pr.w) { up = Math.max(up, at(pr, 'w', p)); } }
      o.dgz = { p0: d0, p1: d1, depth: zAtP(pr, d1) - zAtP(pr, d0), rh: rhs / m, w: pr.w ? up : null };
    }
    if (ps > 700) { o.lr75 = (at(pr, 't', 700) - at(pr, 't', 500)) / (zAtP(pr, 500) - zAtP(pr, 700)) * 1000; }
    var w0 = wind(pr, 0), w1 = wind(pr, 1000), w6 = wind(pr, 6000);
    o.sh1 = Math.hypot(w1[0] - w0[0], w1[1] - w0[1]) * KT; o.sh6 = Math.hypot(w6[0] - w0[0], w6[1] - w0[1]) * KT;
    o.storm = bunkers(pr); o.srh1 = srh(pr, 1000, o.storm); o.srh3 = srh(pr, 3000, o.storm);
    return o;
  }

  // ── data ──────────────────────────────────────────────────────────────────
  var IDX = null, metas = {}, imgs = {}, order = [];
  function index() {
    if (!IDX) {
      IDX = fetch(DATA + 'index.json?t=' + Math.floor(Date.now() / 120000), { cache: 'no-cache' }).then(function (r) {
        if (!r.ok) { throw new Error('index'); } return r.json();
      });
      IDX.catch(function () { IDX = null; });
    }
    return IDX;
  }
  function loadMeta(model, run) {
    var k = model + '/' + run;
    if (!metas[k]) {
      metas[k] = fetch(DATA + k + '/meta.json').then(function (r) { if (!r.ok) { throw new Error('meta'); } return r.json(); });
      metas[k].catch(function () { delete metas[k]; });
    }
    return metas[k];
  }
  function loadImg(meta, v, h) {
    var k = [meta.model, meta.run, v + '_' + ('00' + h).slice(-3)].join('/');
    if (!imgs[k]) {
      order.push(k);
      if (order.length > 90) { delete imgs[order.shift()]; }                 // keep memory in check
      imgs[k] = new Promise(function (res, rej) {
        var im = new Image(); im.crossOrigin = 'anonymous';
        im.onload = function () {
          var c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
          var x = c.getContext('2d', { willReadFrequently: true }); x.drawImage(im, 0, 0);
          var d = x.getImageData(0, 0, c.width, c.height).data, o = new Uint8Array(c.width * c.height);
          for (var i = 0, j = 0; i < o.length; i++, j += 4) { o[i] = d[j]; }
          res(o);
        };
        im.onerror = function () { delete imgs[k]; rej(new Error('column ' + k)); };
        im.src = DATA + k + '.png';
      });
    }
    return imgs[k];
  }
  function inside(meta, lon, lat) { var g = meta.grid; return lon >= g.lon0 && lon <= g.lon1 && lat >= g.lat0 && lat <= g.lat1; }
  // bilinear value of one level (or surface field) at a point
  function sample(meta, img, z, r, lon, lat) {
    var g = meta.grid, x = (lon - g.lon0) / g.step, y = (g.lat1 - lat) / g.step;
    x = Math.max(0, Math.min(g.nx - 1.001, x)); y = Math.max(0, Math.min(g.ny - 1.001, y));
    var i = Math.floor(x), j = Math.floor(y), fx = x - i, fy = y - j, o = z * g.nx * g.ny, s = 0, w = 0;
    [[i, j, (1 - fx) * (1 - fy)], [i + 1, j, fx * (1 - fy)], [i, j + 1, (1 - fx) * fy], [i + 1, j + 1, fx * fy]].forEach(function (c) {
      var k = img[o + c[1] * g.nx + c[0]]; if (k) { s += k * c[2]; w += c[2]; }
    });
    return w ? r[0] + (s / w - 1) / 254 * (r[1] - r[0]) : NaN;
  }
  function surface(meta, img, lon, lat) {
    var o = {}; meta.sfc.forEach(function (k, z) { o[k] = sample(meta, img, z, meta.sscale[k], lon, lat); }); return o;
  }
  function profile(meta, h, lon, lat) {
    var vs = ['t', 'rh', 'u', 'v'].concat(meta.vars.indexOf('w') >= 0 ? ['w'] : []);
    return Promise.all(vs.concat(['sfc']).map(function (v) { return loadImg(meta, v, h); })).then(function (d) {
      var s = surface(meta, d[vs.length], lon, lat);
      var pr = { p: [s.ps], t: [s.t2 - 273.15], td: [s.td2 - 273.15], u: [s.u10], v: [s.v10], w: [0] };
      meta.levels.forEach(function (p, z) {
        if (p > s.ps - 4) { return; }                                        // below ground
        var q = {}; vs.forEach(function (v, n) { q[v] = sample(meta, d[n], z, meta.scale[v][z], lon, lat); });
        var t = q.t - 273.15;
        pr.p.push(p); pr.t.push(t); pr.td.push(dewpoint(t, q.rh)); pr.u.push(q.u); pr.v.push(q.v); pr.w.push(q.w == null ? 0 : q.w);
      });
      if (vs.indexOf('w') < 0) { delete pr.w; }
      return pr;
    });
  }

  // ── drawing helpers ───────────────────────────────────────────────────────
  var NS = 'http://www.w3.org/2000/svg';
  var INK = '#1e302b', QUIET = '#5c6a61', GRID = '#d9d8ca', PAPER = '#fdfbf4', RED = '#c23b2e', GREEN = '#23804a', BLUE = '#2f6fb5';
  function node(tag, a, txt) { var e = document.createElementNS(NS, tag); for (var k in a) { e.setAttribute(k, a[k]); } if (txt != null) { e.textContent = txt; } return e; }
  function el(tag, cls, txt) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (txt != null) { e.textContent = txt; } return e; }
  function path(pts) { return pts.map(function (q, i) { return (i ? 'L' : 'M') + q[0].toFixed(1) + ',' + q[1].toFixed(1); }).join(''); }
  function barb(parent, x, y, u, v, len) {
    var kt = Math.hypot(u, v) * KT, g = node('g', { stroke: INK, fill: INK, 'stroke-width': 1.15, 'stroke-linecap': 'round' });
    if (kt < 2.5) { g.appendChild(node('circle', { cx: x, cy: y, r: 2.6, fill: 'none' })); parent.appendChild(g); return; }
    var deg = Math.atan2(-u, -v) * 180 / Math.PI;               // staff points to where the wind comes from
    g.setAttribute('transform', 'translate(' + x + ',' + y + ') rotate(' + deg + ')');
    g.appendChild(node('line', { x1: 0, y1: 0, x2: 0, y2: -len }));
    var r = Math.round(kt / 5) * 5, at_ = -len, s = len / 7;
    while (r >= 50) { g.appendChild(node('path', { d: 'M0,' + at_ + 'L' + 2.6 * s + ',' + (at_ + 0.6 * s) + 'L0,' + (at_ + 1.2 * s) + 'Z', stroke: 'none' })); at_ += 1.5 * s; r -= 50; }
    while (r >= 10) { g.appendChild(node('line', { x1: 0, y1: at_, x2: 2.6 * s, y2: at_ - 1.0 * s })); at_ += s; r -= 10; }
    if (r >= 5) { if (at_ === -len) { at_ += s; } g.appendChild(node('line', { x1: 0, y1: at_, x2: 1.3 * s, y2: at_ - 0.5 * s })); }
    parent.appendChild(g);
  }
  function ft(m) { return (Math.round(m * 3.28084 / 100) * 100).toLocaleString('en-US'); }

  // ── skew-T ────────────────────────────────────────────────────────────────
  function skewT(pr, o) {
    var W = 560, H = 560, L = 44, R = 92, T = 12, B = 44, P0 = 1050, P1 = 100, T0 = -40, T1 = 45;
    var pw = W - L - R, ph = H - T - B, SK = pw * 0.98;
    function Y(p) { return T + ph * Math.log(p / P1) / Math.log(P0 / P1); }
    function X(t, p) { return L + (t - T0) / (T1 - T0) * pw + (1 - (Y(p) - T) / ph) * SK; }
    var svg = node('svg', { viewBox: '0 0 ' + W + ' ' + H, 'class': 'skewt', role: 'img', 'aria-label': 'Skew-T log-P diagram' });
    var id = 'sk' + Math.random().toString(36).slice(2, 8);
    var defs = node('defs', {}), cp = node('clipPath', { id: id }); cp.appendChild(node('rect', { x: L, y: T, width: pw, height: ph }));
    defs.appendChild(cp); svg.appendChild(defs);
    svg.appendChild(node('rect', { x: 0, y: 0, width: W, height: H, fill: PAPER }));
    var g = node('g', { 'clip-path': 'url(#' + id + ')' }); svg.appendChild(g);
    var p, t, q, i;
    if (o.dgz) {                                                             // snow-growth layer
      g.appendChild(node('path', { d: path([[X(-12, P0), Y(P0)], [X(-12, P1), Y(P1)], [X(-18, P1), Y(P1)], [X(-18, P0), Y(P0)]]) + 'Z', fill: '#7a5cc0', opacity: 0.11 }));
    }
    // the sky at this spot: warm and cold air tinted like the map, with cloud layers drawn in
    var ga = node('linearGradient', { id: id + 'a', x1: 0, y1: 0, x2: 0, y2: 1 }), gb = node('linearGradient', { id: id + 'b', x1: 0, y1: 0, x2: 0, y2: 1 });
    for (p = P1; p <= P0; p += 10) {
      var pq = Math.min(p, o.ps), hum = 100 * es(at(pr, 'td', pq)) / es(at(pr, 't', pq)), off = ((Y(p) - T) / ph).toFixed(4);
      ga.appendChild(node('stop', { offset: off, 'stop-color': 'rgb(' + color(SKY, at(pr, 't', pq)).map(Math.round).join(',') + ')', 'stop-opacity': 0.17 }));
      gb.appendChild(node('stop', { offset: off, 'stop-color': '#7f8f96', 'stop-opacity': (0.42 * cloud(hum, pq)).toFixed(3) }));
    }
    defs.appendChild(ga); defs.appendChild(gb);
    [id + 'a', id + 'b'].forEach(function (u) { g.appendChild(node('rect', { x: L, y: T, width: pw, height: ph, fill: 'url(#' + u + ')' })); });
    for (t = -120; t <= 40; t += 10) {
      g.appendChild(node('line', { x1: X(t, P0), y1: Y(P0), x2: X(t, P1), y2: Y(P1), stroke: t === 0 ? BLUE : GRID, 'stroke-width': t === 0 ? 1.6 : 1 }));
    }
    for (var th = 250; th <= 460; th += 20) {
      q = []; for (p = P0; p >= P1; p -= 25) { t = th * Math.pow(p / 1000, KAPPA) - 273.15; q.push([X(t, p), Y(p)]); }
      g.appendChild(node('path', { d: path(q), fill: 'none', stroke: '#c9955a', 'stroke-width': 0.7, opacity: 0.5 }));
    }
    for (t = -20; t <= 36; t += 8) {
      q = [[X(t, 1000), Y(1000)]]; var tm = t, last = 1000;
      for (p = 975; p >= 200; p -= 25) { tm = moistTo(last, tm, p); last = p; q.push([X(tm, p), Y(p)]); }
      g.appendChild(node('path', { d: path(q), fill: 'none', stroke: '#5c9a72', 'stroke-width': 0.7, opacity: 0.5, 'stroke-dasharray': '5 3' }));
    }
    [1, 2, 4, 7, 10, 16, 24].forEach(function (w) {
      q = []; for (p = P0; p >= 500; p -= 50) { q.push([X(dewFromE(p * w / 1000 / (EPS + w / 1000)), p), Y(p)]); }
      g.appendChild(node('path', { d: path(q), fill: 'none', stroke: '#6b8fb0', 'stroke-width': 0.7, opacity: 0.55, 'stroke-dasharray': '1.5 3' }));
    });
    [1000, 925, 850, 700, 500, 400, 300, 250, 200, 150, 100].forEach(function (pp) {
      svg.appendChild(node('line', { x1: L, x2: L + pw, y1: Y(pp), y2: Y(pp), stroke: '#bfc0b0', 'stroke-width': 0.8 }));
      svg.appendChild(node('text', { x: L - 5, y: Y(pp) + 4, 'text-anchor': 'end', 'class': 'ax' }, pp));
    });
    for (t = -40; t <= 40; t += 10) { svg.appendChild(node('text', { x: X(t, P0), y: H - 14, 'text-anchor': 'middle', 'class': 'ax' + (t === 0 ? ' zero' : '') }, t)); }
    for (t = -40; t <= 40; t += 20) { svg.appendChild(node('text', { x: X(t, P0), y: H - 2, 'text-anchor': 'middle', 'class': 'ax f' }, Math.round(t * 1.8 + 32) + ' F')); }
    svg.appendChild(node('text', { x: 2, y: H - 14, 'class': 'ax' }, 'C'));
    [5, 10, 20, 30, 40, 50].forEach(function (k) {                             // real heights at this spot
      var pp = pAtZ(pr, k * 304.8); if (pp <= P1 + 1) { return; }
      svg.appendChild(node('text', { x: L + 5, y: Y(pp) + 4, 'class': 'ax ft' }, k + ',000 ft'));
    });
    // the flake's journey
    var fx = L + pw + 7, runs = [];
    o.fall.forEach(function (c) { var l = runs[runs.length - 1]; if (l && l[2] === c[1]) { l[1] = c[0] + 5; } else { runs.push([c[0], c[0] + 5, c[1]]); } });
    runs.forEach(function (c) {
      var ya = Y(c[0]), yb = Y(Math.min(c[1], o.ps)); svg.appendChild(node('rect', { x: fx, y: ya, width: 13, height: Math.max(3, yb - ya + 0.5), fill: FALL[c[2]][1] }));
      if (yb - ya > 44) { svg.appendChild(node('text', { transform: 'translate(' + (fx + 10) + ',' + (ya + yb) / 2 + ') rotate(-90)', 'text-anchor': 'middle', 'class': 'fall' }, FALL[c[2]][0])); }
    });
    // ground
    svg.appendChild(node('rect', { x: L, y: Y(Math.min(o.ps, P0)), width: pw + 20, height: Math.max(0, T + ph - Y(Math.min(o.ps, P0))), fill: '#8d7350', opacity: 0.35 }));
    var pc = o.mu.cape > 25 ? o.mu : o.sb, g2 = node('g', { 'clip-path': 'url(#' + id + ')' }); svg.appendChild(g2);
    if (pc.cape > 25) {                                                      // energy between parcel and air
      var a = [], b = [];
      pc.trace.forEach(function (c) { if (c[0] <= pc.lfc && c[0] >= pc.el) { a.push([X(c[1], c[0]), Y(c[0])]); b.push([X(at(pr, 't', c[0]), c[0]), Y(c[0])]); } });
      if (a.length > 1) { g2.appendChild(node('path', { d: path(a.concat(b.reverse())) + 'Z', fill: RED, opacity: 0.16 })); }
    }
    function line(k, col, w, dash) {
      var at2 = { d: path(pr.p.map(function (pp, n) { return [X(pr[k][n], pp), Y(pp)]; })), fill: 'none', stroke: col, 'stroke-width': w, 'stroke-linejoin': 'round' };
      if (dash) { at2['stroke-dasharray'] = dash; }
      g2.appendChild(node('path', at2));
    }
    line('tw', BLUE, 1.1);
    g2.appendChild(node('path', { d: path(pc.trace.map(function (c) { return [X(c[1], c[0]), Y(c[0])]; })), fill: 'none', stroke: INK, 'stroke-width': 1.3, 'stroke-dasharray': '6 4' }));
    line('td', GREEN, 2.6); line('t', RED, 2.6);
    svg.appendChild(node('rect', { x: L, y: T, width: pw, height: ph, fill: 'none', stroke: INK, 'stroke-width': 1 }));
    [['LCL', pc.lcl.p], ['LFC', pc.cape > 25 ? pc.lfc : null], ['EL', pc.cape > 25 ? pc.el : null]].forEach(function (m) {
      if (m[1] == null || m[1] > o.ps - 2) { return; }
      svg.appendChild(node('line', { x1: L + pw - 14, x2: L + pw, y1: Y(m[1]), y2: Y(m[1]), stroke: INK, 'stroke-width': 1.6 }));
      svg.appendChild(node('text', { x: L + pw - 17, y: Y(m[1]) + 4, 'text-anchor': 'end', 'class': 'mk' }, m[0]));
    });
    var lastY = 1e9;
    for (i = 0; i < pr.p.length; i++) { if (lastY - Y(pr.p[i]) >= 15) { barb(svg, W - 30, Y(pr.p[i]), pr.u[i], pr.v[i], 24); lastY = Y(pr.p[i]); } }
    // reader: move over the diagram for values at that height
    var cur = node('line', { x1: L, x2: L + pw, stroke: INK, 'stroke-width': 0.8, 'stroke-dasharray': '2 2', visibility: 'hidden' }); svg.appendChild(cur);
    svg._read = function (ev, out) {
      var b2 = svg.getBoundingClientRect(), y = (ev.clientY - b2.top) / b2.height * H;
      if (y < T || y > T + ph) { return; }
      var pp = Math.min(o.ps, P1 * Math.pow(P0 / P1, (y - T) / ph));
      cur.setAttribute('y1', Y(pp)); cur.setAttribute('y2', Y(pp)); cur.setAttribute('visibility', 'visible');
      var u = at(pr, 'u', pp), v = at(pr, 'v', pp), d = Math.round((Math.atan2(-u, -v) * 180 / Math.PI + 360) % 360);
      out.textContent = Math.round(pp) + ' mb, ' + ft(zAtP(pr, pp)) + ' ft: ' + at(pr, 't', pp).toFixed(1) + ' C, dew point ' + at(pr, 'td', pp).toFixed(1) +
        ' C, wind ' + ('00' + d).slice(-3) + ' at ' + Math.round(Math.hypot(u, v) * KT) + ' kt';
    };
    return svg;
  }
  function hodograph(pr, o) {
    var S = 230, c = S / 2, max = 20, z;
    for (z = 0; z <= 9000; z += 500) { var w = wind(pr, z); max = Math.max(max, Math.hypot(w[0], w[1]) * KT); }
    var ring = max > 120 ? 40 : max > 60 ? 20 : 10, lim = Math.ceil(max / ring) * ring, k = (c - 12) / lim;
    var svg = node('svg', { viewBox: '0 0 ' + S + ' ' + S, 'class': 'hodo', role: 'img', 'aria-label': 'Hodograph' });
    svg.appendChild(node('rect', { width: S, height: S, fill: PAPER }));
    for (var r = ring; r <= lim; r += ring) {
      svg.appendChild(node('circle', { cx: c, cy: c, r: r * k, fill: 'none', stroke: GRID }));
      svg.appendChild(node('text', { x: c + 3, y: c + r * k - 3, 'class': 'ax' }, r));
    }
    svg.appendChild(node('line', { x1: 8, x2: S - 8, y1: c, y2: c, stroke: '#bfc0b0' })); svg.appendChild(node('line', { x1: c, x2: c, y1: 8, y2: S - 8, stroke: '#bfc0b0' }));
    [[0, 1000, RED], [1000, 3000, '#d98a1f'], [3000, 6000, GREEN], [6000, 9000, BLUE]].forEach(function (s) {
      var q = []; for (var zz = s[0]; zz <= s[1]; zz += 100) { var w2 = wind(pr, zz); q.push([c + w2[0] * KT * k, c - w2[1] * KT * k]); }
      svg.appendChild(node('path', { d: path(q), fill: 'none', stroke: s[2], 'stroke-width': 2.6, 'stroke-linecap': 'round' }));
    });
    var m = o.storm; svg.appendChild(node('circle', { cx: c + m[0] * KT * k, cy: c - m[1] * KT * k, r: 3.6, fill: 'none', stroke: INK, 'stroke-width': 1.6 }));
    return svg;
  }
  function headline(pr, o) {
    var s = [], tF = pr.t[0] * 1.8 + 32;
    var up = o.wbz.length ? ft(o.wbz[o.wbz.length - 1].z) + ' ft' : '';
    if (o.ends === 'snow') { s.push('Anything that falls here lands as snow' + (tF > 34 ? ', though the ground is ' + Math.round(tF) + ' F.' : '.')); }
    else if (o.ends === 'ice') { s.push('Flakes melt about ' + up + ' up, then freeze on contact with the ground: freezing rain.'); }
    else if (o.ends === 'sleet') { s.push('Flakes melt about ' + up + ' up, then refreeze before landing: sleet.'); }
    else if (o.ends === 'mix') { s.push('Flakes only partly melt on the way down: a wintry mix.'); }
    else if (tF < 60 && up) { s.push('Flakes melt about ' + up + ' up: rain at the ground.'); }
    if (o.mu.cape >= 250) { s.push('Unstable: ' + Math.round(o.mu.cape / 10) * 10 + ' J/kg of energy for thunderstorms.'); }
    if (o.dgz && o.ends === 'snow' && o.dgz.rh >= 85) { s.push('The snow-growth layer is ' + ft(o.dgz.depth) + ' ft deep and moist.'); }
    return s.join(' ');
  }
  function stats(pr, o) {
    function J(x) { return Math.round(x) + ' J/kg'; }
    var top = function (a) { return a.length ? ft(a[a.length - 1].z) + ' ft' : pr.t[0] <= 0 ? 'At the surface' : '-'; };
    var rows = [['Surface', Math.round(pr.t[0] * 1.8 + 32) + ' F, dew point ' + Math.round(pr.td[0] * 1.8 + 32) + ' F'],
      ['Freezing level', top(o.frz)], ['Wet-bulb zero', top(o.wbz)], ['Warmest air aloft', o.warm.toFixed(1) + ' C at ' + Math.round(o.warmP) + ' mb'],
      ['Snow-growth layer', o.dgz ? ft(o.dgz.depth) + ' ft, ' + Math.round(o.dgz.rh) + '% RH' : '-'], ['Precipitable water', o.pw.toFixed(2) + ' in'],
      ['CAPE, surface', J(o.sb.cape)], ['CAPE, mixed layer', J(o.ml.cape)], ['CAPE, most unstable', J(o.mu.cape)], ['CIN, mixed layer', J(o.ml.cin)],
      ['LCL height', ft(zAtP(pr, o.sb.lcl.p)) + ' ft'], ['Lapse rate, 700-500 mb', o.lr75 == null ? '-' : o.lr75.toFixed(1) + ' C/km'],
      ['Shear, 0-1 km', Math.round(o.sh1) + ' kt'], ['Shear, 0-6 km', Math.round(o.sh6) + ' kt'], ['Helicity, 0-1 km', Math.round(o.srh1) + ' m2/s2'], ['Helicity, 0-3 km', Math.round(o.srh3) + ' m2/s2']];
    var dl = el('dl', 'snd-stats');
    rows.forEach(function (r) { dl.appendChild(el('dt', null, r[0])); dl.appendChild(el('dd', null, r[1])); });
    return dl;
  }
  function key(items) {
    var k = el('div', 'snd-key');
    items.forEach(function (i) { var s = el('span', null), sw = el('i'); sw.style.cssText = i[1]; s.appendChild(sw); s.appendChild(document.createTextNode(i[0])); k.appendChild(s); });
    return k;
  }
  function soundingView(pr) {
    var o = analyze(pr), wrap = el('div', 'snd'), left = el('div', 'snd-main'), side = el('div', 'snd-side'), h = headline(pr, o);
    if (h) { wrap.appendChild(el('p', 'sum', h)); }
    var sk = skewT(pr, o), rd = el('p', 'snd-read', 'Move over the diagram to read a level.');
    sk.addEventListener('pointermove', function (e) { sk._read(e, rd); }); sk.addEventListener('pointerdown', function (e) { sk._read(e, rd); });
    left.appendChild(sk); left.appendChild(rd);
    left.appendChild(el('p', 'snd-land', 'The bar beside the diagram follows a falling flake: it lands as ' + FALL[o.ends][0].toLowerCase() + '.'));
    left.appendChild(key([['Temperature', 'background:' + RED], ['Dew point', 'background:' + GREEN], ['Wet bulb', 'background:' + BLUE + ';height:2px'],
      ['Lifted parcel', 'height:0;border-top:2px dashed #dbe3d2'], ['Clouds', 'background:#aab4b6;height:9px'], ['Snow-growth zone', 'background:#a493d6;height:9px']]));
    side.appendChild(stats(pr, o));
    var hw = el('div', 'hodo-wrap'); hw.appendChild(hodograph(pr, o));
    hw.appendChild(el('p', 'snd-note', 'Hodograph, kt: 0-1 km red, 1-3 orange, 3-6 green, 6-9 blue. Circle: expected storm motion.'));
    side.appendChild(hw); wrap.appendChild(left); wrap.appendChild(side);
    return wrap;
  }

  // ── cross section ─────────────────────────────────────────────────────────
  function hex(h) { return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]; }
  function color(st, v) {
    if (v <= st[0][0]) { return hex(st[0][1]); }
    for (var i = 1; i < st.length; i++) {
      if (v <= st[i][0]) { var f = (v - st[i - 1][0]) / (st[i][0] - st[i - 1][0]), a = hex(st[i - 1][1]), b = hex(st[i][1]); return [0, 1, 2].map(function (k) { return a[k] + f * (b[k] - a[k]); }); }
    }
    return hex(st[st.length - 1][1]);
  }
  // sky colors by temperature (C) for the storm view; clouds are laid over them
  var SKY = [[-75, '#1f3a57'], [-50, '#2f5a7d'], [-30, '#4d7f9e'], [-12, '#7da6b6'], [-0.01, '#a9c5c4'], [0, '#b6c59a'], [8, '#d3c283'], [18, '#dca265'], [30, '#c46a44']];
  function cloud(rh, p) {                                                     // 0 clear .. 1 thick; ice cloud forms at lower humidity
    var k = Math.max(0, Math.min(1, (p - 300) / 300)), lo = 55 + 25 * k, hi = 85 + 12 * k, f = Math.max(0, Math.min(1, (rh - lo) / (hi - lo)));
    return f * f * (3 - 2 * f);
  }
  function pStd(ftv) { var z = ftv * 0.3048; return z < 11000 ? 1013.25 * Math.pow(1 - 2.25577e-5 * z, 5.25588) : 226.32 * Math.exp(-(z - 11000) / 6341.6); }
  function zStd(p) { return p > 226.32 ? (1 - Math.pow(p / 1013.25, 1 / 5.25588)) / 2.25577e-5 : 11000 - 6341.6 * Math.log(p / 226.32); }
  var SHADE = {
    sky: { name: 'Storm view', unit: 'F', st: SKY, ticks: [-60, -40, -20, 0, 15], show: function (v) { return Math.round(v * 1.8 + 32); } },
    force: { name: 'Forcing view', unit: 'K/100 km/3 h', st: [[0, '#f6f3e6'], [0.5, '#f6f3e6'], [1, '#f3d3e2'], [2, '#e39cc4'], [4, '#c65aa3'], [7, '#932a83'], [11, '#5b0f5c']], ticks: [0, 1, 2, 4, 7, 10], needs: ['fg', 'w'] },
    pv: { name: 'Potential vorticity', unit: 'PVU', st: [[-1, '#2b3a80'], [-0.3, '#4f7bb5'], [0.2, '#8fb9d3'], [0.6, '#c5dde4'], [1, '#e9efe6'], [1.5, '#fbf3cf'], [2, '#fbe3a0'], [3, '#f6bd70'], [4.5, '#ea8751'], [6.5, '#d1523c'], [9, '#9d2230']], ticks: [-1, 0, 1, 2, 4, 6, 8] },
    rh: { name: 'Relative humidity', unit: '%', st: [[0, '#8a5a2b'], [20, '#c99e63'], [40, '#ecd9b0'], [60, '#f4f2e4'], [75, '#c3e2c4'], [90, '#5fae7b'], [100, '#1c6b52']], ticks: [0, 20, 40, 60, 80, 100] },
    spd: { name: 'Wind speed', unit: 'kt', st: [[0, '#f7f5ea'], [25, '#d3e6e7'], [50, '#8fbfd9'], [75, '#5a8fd0'], [100, '#6a5ac2'], [130, '#a13db0'], [160, '#d8487f'], [200, '#f7a35c']], ticks: [0, 50, 100, 150, 200] },
    t: { name: 'Temperature', unit: 'C', st: [[-70, '#5b3a78'], [-50, '#6f6bb5'], [-30, '#4f83bd'], [-18, '#7fb0d2'], [-0.01, '#dbeaf0'], [0, '#f4ecc8'], [8, '#eec47a'], [18, '#dd8448'], [30, '#a83a2e']], ticks: [-60, -40, -20, 0, 20] },
    w: { name: 'Vertical motion (omega)', unit: 'microbar/s, up positive', st: [[-30, '#4b2a86'], [-10, '#8d74c4'], [-3, '#d3cbe6'], [0, '#f8f6ec'], [3, '#cfe5cb'], [10, '#5cb070'], [30, '#0b5a2a']], ticks: [-30, -15, 0, 15, 30], needs: ['w'] },
    fg: { name: 'Frontogenesis', unit: 'K/100 km/3 h', st: [[-4, '#3f6f9c'], [-1, '#c4d7de'], [0, '#f6f3e6'], [0.5, '#f6f3e6'], [1, '#f3d3e2'], [2, '#e39cc4'], [4, '#c65aa3'], [7, '#932a83'], [11, '#5b0f5c']], ticks: [-4, 0, 2, 4, 7, 10], needs: ['fg'] },
    qg: { name: 'QG forcing (Q-vectors)', unit: 'lift positive', st: [[-20, '#1d3f8a'], [-8, '#5b8bd0'], [-2, '#cfdcea'], [0, '#f6f3e6'], [2, '#f7dcc4'], [8, '#e8834a'], [20, '#9c1f1a']], ticks: [-20, -8, 0, 8, 20], needs: ['qg'] }
  };
  function gc(a, b, n) {                                                     // points along the great circle, and its length
    var r = Math.PI / 180, la1 = a[1] * r, lo1 = a[0] * r, la2 = b[1] * r, lo2 = b[0] * r;
    var d = 2 * Math.asin(Math.sqrt(Math.pow(Math.sin((la2 - la1) / 2), 2) + Math.cos(la1) * Math.cos(la2) * Math.pow(Math.sin((lo2 - lo1) / 2), 2))), out = [];
    for (var i = 0; i < n; i++) {
      var f = i / (n - 1), A = Math.sin((1 - f) * d) / Math.sin(d), B = Math.sin(f * d) / Math.sin(d);
      var x = A * Math.cos(la1) * Math.cos(lo1) + B * Math.cos(la2) * Math.cos(lo2), y = A * Math.cos(la1) * Math.sin(lo1) + B * Math.cos(la2) * Math.sin(lo2), z = A * Math.sin(la1) + B * Math.sin(la2);
      out.push([Math.atan2(y, x) / r, Math.atan2(z, Math.hypot(x, y)) / r]);
    }
    return { pts: out, km: d * 6371 };
  }
  // regular grid of the slice: columns along the path, rows from 100 mb down to 1050 mb in log pressure
  var ROSE = [['north', 'N'], ['northeast', 'NE'], ['east', 'E'], ['southeast', 'SE'], ['south', 'S'], ['southwest', 'SW'], ['west', 'W'], ['northwest', 'NW']];
  function rose(dx, dy) { return ROSE[Math.round(((Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360) / 45) % 8]; }   // compass point of a vector (east, north)
  function slice(meta, h, a, b, field, wantTe, low) {
    var vs = ['t', 'u', 'v', 'pv']; if (field === 'rh' || field === 'sky' || field === 'force' || wantTe) { vs.push('rh'); } ['w', 'fg', 'qg', 'mpv'].forEach(function (v) { if ((field === v || field === 'force') && meta.vars.indexOf(v) >= 0) { vs.push(v); } });
    var NX = 141, NY = 96, path_ = gc(a, b, NX);
    return Promise.all(vs.concat(['sfc']).map(function (v) { return loadImg(meta, v, h); })).then(function (d) {
      LOW = !!low;
      var out = { low: LOW, nx: NX, ny: NY, km: path_.km, pts: path_.pts, ps: [], slope: [], f: {} }, lev = meta.levels, nl = lev.length, ax = 0, ay = 0;
      ['t', 'th', 'pv', 'spd', 'out', 'rh', 'w', 'te', 'fg', 'qg', 'mpv', 'u', 'v'].forEach(function (k) { out.f[k] = new Float64Array(NX * NY).fill(NaN); });
      for (var i = 0; i < NX; i++) {
        var ll = path_.pts[i], n0 = path_.pts[Math.max(0, i - 1)], n1 = path_.pts[Math.min(NX - 1, i + 1)];
        var tx = (n1[0] - n0[0]) * Math.cos(ll[1] * Math.PI / 180), ty = n1[1] - n0[1], tl = Math.hypot(tx, ty); tx /= tl; ty /= tl; ax += tx; ay += ty;
        var sf = function (k, dx, dy) { return sample(meta, d[vs.length], meta.sfc.indexOf(k), meta.sscale[k], ll[0] + (dx || 0), ll[1] + (dy || 0)); };
        out.ps.push(sf('ps'));
        var hs = meta.grid.step, ky = 222400 * hs, kx = ky * Math.cos(ll[1] * Math.PI / 180);       // wind pushed up (or down) sloping ground, microbar/s
        out.slope.push(-(sf('u10') * (sf('ps', hs) - sf('ps', -hs)) / kx + sf('v10') * (sf('ps', 0, hs) - sf('ps', 0, -hs)) / ky) * 1000);
        var c = {}; vs.forEach(function (v, n) { c[v] = lev.map(function (_, z) { return sample(meta, d[n], z, meta.scale[v][z], ll[0], ll[1]); }); });
        for (var j = 0; j < NY; j++) {
          var p = rowP(j, NY), z1 = 1; while (z1 < nl - 1 && lev[z1] > p) { z1++; }
          var f = Math.log(lev[z1 - 1] / p) / Math.log(lev[z1 - 1] / lev[z1]); f = Math.max(0, Math.min(1, f));
          var g = function (v) { return c[v][z1 - 1] + f * (c[v][z1] - c[v][z1 - 1]); }, o = j * NX + i, tk = g('t'), u = g('u'), v_ = g('v');
          out.f.t[o] = tk - 273.15; out.f.th[o] = tk * Math.pow(1000 / p, KAPPA); out.f.pv[o] = g('pv');
          out.f.u[o] = u; out.f.v[o] = v_; out.f.spd[o] = Math.hypot(u, v_) * KT; out.f.out[o] = (u * ty - v_ * tx) * KT;
          if (c.rh) { out.f.rh[o] = g('rh'); out.f.te[o] = thetaE(p, tk - 273.15, dewpoint(tk - 273.15, out.f.rh[o])); }
          ['w', 'fg', 'qg', 'mpv'].forEach(function (k) { if (c[k]) { out.f[k][o] = g(k); } });
        }
      }
      out.from = [rose(-ay, ax)[0], rose(ay, -ax)[0]];           // where the wind across the line comes from: toward the reader (solid), away (dashed)
      return out;
    });
  }
  // two height scales: the whole depth of the weather (log pressure), or the ground to 30,000 ft, evenly by pressure,
  // which gives the lower and middle levels most of the picture. A section remembers its own (s.low).
  var PT = 100, PB = 1050, LOW = false;
  function rowP(j, ny) { var f = j / (ny - 1); return LOW ? 300 + (PB - 300) * f : PT * Math.pow(PB / PT, f); }
  function rowF(p) { return LOW ? (p - 300) / (PB - 300) : Math.log(p / PT) / Math.log(PB / PT); }
  function drawSection(cv, s, field, W, H) {
    var dpr = Math.min(2.5, root.devicePixelRatio || 1); cv.width = W * dpr; cv.height = H * dpr; cv.style.width = '100%';
    var x = cv.getContext('2d'); x.scale(dpr, dpr);
    var L = 52, R = 40, T = 10, B = 44, sky = field === 'sky', tags = [], pw = W - L - R, ph = H - T - B, sans = '"Barlow Semi Condensed", "Segoe UI", Arial, sans-serif';
    LOW = !!s.low;
    function Y(p) { return T + ph * rowF(p); }
    x.fillStyle = PAPER; x.fillRect(0, 0, W, H);
    if (sky) {                                                               // upper levels only: no low-level jets or shallow PV blobs
      s.f.jet = s.f.spd.map(function (v, n) { var q = rowP(Math.floor(n / s.nx), s.ny); return v * Math.max(0, Math.min(1, (620 - q) / 120)); });
      s.f.trop = s.f.pv.map(function (v, n) { return rowP(Math.floor(n / s.nx), s.ny) > 640 ? 0 : v; });
    }
    var im = document.createElement('canvas'); im.width = s.nx * 3; im.height = s.ny * 3;
    var ix = im.getContext('2d'), id = ix.createImageData(im.width, im.height), a = s.f[sky ? 't' : field === 'force' ? 'fg' : field], st = SHADE[field].st;
    for (var j = 0; j < im.height; j++) {
      for (var i = 0; i < im.width; i++) {
        var gx = Math.min(s.nx - 1.001, i / (im.width - 1) * (s.nx - 1)), gy = Math.min(s.ny - 1.001, j / (im.height - 1) * (s.ny - 1));
        var i0 = Math.floor(gx), j0 = Math.floor(gy), fx = gx - i0, fy = gy - j0, o = j0 * s.nx + i0;
        var v = (a[o] * (1 - fx) + a[o + 1] * fx) * (1 - fy) + (a[o + s.nx] * (1 - fx) + a[o + s.nx + 1] * fx) * fy;
        var c = color(st, v), q = (j * im.width + i) * 4;
        if (sky) {
          var hh = s.f.rh, r_ = (hh[o] * (1 - fx) + hh[o + 1] * fx) * (1 - fy) + (hh[o + s.nx] * (1 - fx) + hh[o + s.nx + 1] * fx) * fy;
          var ca = 0.88 * cloud(r_, rowP(gy, s.ny)); c = [c[0] + (250 - c[0]) * ca, c[1] + (249 - c[1]) * ca, c[2] + (244 - c[2]) * ca];
          var jj = s.f.jet, kt = (jj[o] * (1 - fx) + jj[o + 1] * fx) * (1 - fy) + (jj[o + s.nx] * (1 - fx) + jj[o + s.nx + 1] * fx) * fy;    // the jet glows gold
          var ga = 0.62 * Math.max(0, Math.min(1, (kt - 85) / 85)); c = [c[0] + (240 - c[0]) * ga, c[1] + (178 - c[1]) * ga, c[2] + (72 - c[2]) * ga];
        } id.data[q] = c[0]; id.data[q + 1] = c[1]; id.data[q + 2] = c[2]; id.data[q + 3] = 255;
      }
    }
    ix.putImageData(id, 0, 0); x.imageSmoothingEnabled = true; x.drawImage(im, L, T, pw, ph);
    x.save(); x.beginPath(); x.rect(L, T, pw, ph); x.clip();
    function lines(vals, levels, col, w, dash, label) {
      var used = [];
      root.d3.contours().size([s.nx, s.ny]).thresholds(levels)(vals).forEach(function (m) {
        x.strokeStyle = col(m.value); x.lineWidth = w(m.value); x.setLineDash(dash(m.value));
        m.coordinates.forEach(function (poly) {
          poly.forEach(function (ring) {
            var on = false, seg = []; x.beginPath();
            ring.forEach(function (pt) {
              var e = pt[0] <= 0.01 || pt[1] <= 0.01 || pt[0] >= s.nx - 0.01 || pt[1] >= s.ny - 0.01;
              var X_ = L + (pt[0] - 0.5) / (s.nx - 1) * pw, Y_ = T + (pt[1] - 0.5) / (s.ny - 1) * ph;
              if (e) { on = false; return; }
              if (on) { x.lineTo(X_, Y_); } else { x.moveTo(X_, Y_); on = true; }
              seg.push([X_, Y_]);
            });
            x.stroke();
            if (label && seg.length > 40) { used.push([seg, m.value]); }
          });
        });
      });
      x.setLineDash([]);
      var placed = [];
      used.forEach(function (u, n) {                                         // one label per line, spread out
        for (var t = 0; t < 6; t++) {
          var q = u[0][Math.floor(u[0].length * (0.18 + ((n * 0.37 + t * 0.13) % 0.7)))];
          if (q[0] < L + 20 || q[0] > L + pw - 20 || q[1] < T + 10 || q[1] > T + ph - 12) { continue; }
          if (placed.some(function (z) { return Math.abs(z[0] - q[0]) < 34 && Math.abs(z[1] - q[1]) < 15; })) { continue; }
          placed.push(q); x.font = '600 11px ' + sans; x.textAlign = 'center'; x.textBaseline = 'middle';
          x.lineWidth = 3; x.strokeStyle = 'rgba(253,251,244,.9)'; var tx = String(Math.round(Math.abs(u[1]))); x.strokeText(tx, q[0], q[1]); x.fillStyle = col(u[1]); x.fillText(tx, q[0], q[1]);
          break;
        }
      });
    }
    function rng(lo, hi, st_) { var r = []; for (var v2 = lo; v2 <= hi; v2 += st_) { r.push(v2); } return r; }
    if (sky) { storm(); } else if (field === 'force') { forcing(); } else {
    lines(s.f[s.theta], rng(230, 345, 5).concat(rng(360, 480, 20)), function () { return '#2d5c46'; }, function (v) { return v % 20 === 0 ? 1.3 : 0.8; }, function () { return []; }, true);
    // wind across the line, toward the reader: solid; away: dashed (drawn on the negated field so zero is never a line)
    var neg = s.f.out.map(function (v) { return -v; }), wl = rng(20, 240, 20), purple = function () { return '#6b2f86'; };
    lines(s.f.out, wl, purple, function () { return 1.3; }, function () { return []; }, true);
    lines(neg, wl, purple, function () { return 1.3; }, function () { return [6, 4]; }, true);
    lines(s.f.pv, [2], function () { return '#111'; }, function () { return 2.4; }, function () { return [2, 4]; }, false);
    [s.f.out, neg].forEach(function (a, n) {                                 // name each side at its strongest point
      var m = 0, at = 0; a.forEach(function (v, o) { if (v > m && rowP(Math.floor(o / s.nx), s.ny) < s.ps[o % s.nx] - 25) { m = v; at = o; } });
      if (m >= 30) { tag('From the ' + s.from[n] + ', ' + Math.round(m) + ' kt', L + (at % s.nx) / (s.nx - 1) * pw, T + Math.floor(at / s.nx) / (s.ny - 1) * ph, '#6b2f86', true); }
    });
    if (field === 't') { lines(s.f.t, [0], function () { return BLUE; }, function () { return 2.4; }, function () { return []; }, false); }
    }
    function tag(txt, tx, ty, col, big) {
      x.font = (big ? '700 14px ' : '600 12px ') + sans; x.textAlign = 'center'; x.textBaseline = 'middle';
      var w_ = x.measureText(txt).width / 2 + 4; tx = Math.max(L + w_, Math.min(L + pw - w_, tx)); ty = Math.max(T + 10, ty);
      for (var n_ = 0; n_ < 8 && tags.some(function (z) { return Math.abs(z[0] - tx) < z[2] + w_ && Math.abs(z[1] - ty) < 18; }); n_++) { ty += 9; }
      tags.push([tx, ty, w_]);
      x.lineWidth = 3.5; x.lineJoin = 'round'; x.strokeStyle = 'rgba(253,251,244,.92)'; x.strokeText(txt, tx, ty); x.fillStyle = col; x.fillText(txt, tx, ty);
    }
    function forcing() {
      var F = s.f, n = F.t.length, i5, j5, o5, above = function (q) { return rowP(Math.floor(q / s.nx), s.ny) < s.ps[q % s.nx] - 5; };
      // instability for saturated air: hatched where it is moist enough to matter
      x.strokeStyle = '#c98a12'; x.lineWidth = 1.5;
      for (j5 = 0; j5 < s.ny; j5 += 2) {
        for (i5 = (j5 / 2) % 2; i5 < s.nx; i5 += 2) {
          o5 = j5 * s.nx + i5; if (!unstable(s, o5) || !above(o5)) { continue; }
          var hx = L + i5 / (s.nx - 1) * pw, hy = T + j5 / (s.ny - 1) * ph; x.beginPath(); x.moveTo(hx - 3.2, hy + 3); x.lineTo(hx + 3.2, hy - 3); x.stroke();
        }
      }
      var none = function () { return []; };
      lines(F.t, [-18, -12], function () { return '#7a5cc0'; }, function () { return 1.3; }, function () { return [1.5, 3.5]; }, false);
      if (F.qg[0] === F.qg[0] || F.qg.some(function (v) { return v === v; })) { x.save(); x.beginPath(); x.rect(L, Y(300), pw, ph); x.clip(); lines(F.qg, [3, 8, 16], function () { return '#d2602a'; }, function (v) { return v >= 8 ? 2.2 : 1.5; }, function () { return [8, 4]; }, false); x.restore(); }
      lines(F.w, [3, 6, 10, 15, 20, 30, 40, 50], function () { return '#fdfbf4'; }, function () { return 3.6; }, none, false);
      lines(F.w, [3, 6, 10, 15, 20, 30, 40, 50], function () { return '#17663a'; }, function (v) { return v >= 10 ? 2.1 : 1.3; }, none, true);
      lines(F.t, [0], function () { return BLUE; }, function () { return 2; }, none, false);
      s.lifts.forEach(function (m, k) {
        var mx = L + m.i / (s.nx - 1) * pw, my = T + m.j / (s.ny - 1) * ph;
        x.fillStyle = '#17663a'; x.beginPath(); x.arc(mx, my, 10.5, 0, 7); x.fill(); x.strokeStyle = PAPER; x.lineWidth = 2; x.stroke();
        x.fillStyle = PAPER; x.font = '700 13px ' + sans; x.textAlign = 'center'; x.textBaseline = 'middle'; x.fillText(k + 1, mx, my + 0.5);
      });
    }
    function storm() {
      var F = s.f, i3, j3, o3, k3, seed = 7;
      function rnd() { seed = (seed * 16807) % 2147483647; return seed / 2147483647; }
      // falling precipitation: the model's own rate at the ground, drawn from cloud down, typed at every height
      if (s.rate) {
        for (i3 = 0; i3 < s.nx; i3++) {
          if (!(s.rate[i3] >= 0.004)) { continue; }
          var col = [], topj = -1;
          for (j3 = 0; j3 < s.ny; j3++) {
            var pj = rowP(j3, s.ny); o3 = j3 * s.nx + i3; col.push(null);
            if (topj < 0 && pj >= 400 && F.rh[o3] >= 85) { topj = j3; }
          }
          if (topj < 0) { continue; }
          var twAt = function (p3) { var jj = Math.max(0, Math.min(s.ny - 1, Math.round(Math.log(p3 / PT) / Math.log(PB / PT) * (s.ny - 1)))) * s.nx + i3; return wetBulb(p3, F.t[jj], dewpoint(F.t[jj], F.rh[jj])); };
          var jr = journey(twAt, Math.round(rowP(topj, s.ny)), s.ps[i3]);
          var n3 = Math.max(1, Math.round((3 + 5 * Math.min(1, Math.log10(s.rate[i3] / 0.004) / 2)) * pw / 1000 * jr.length / 90 * 2.6));
          for (k3 = 0; k3 < n3; k3++) {
            var c3 = jr[Math.floor(rnd() * jr.length)]; if (c3[0] < 400 + 130 * rnd()) { continue; }
            var kind = c3[1] === 'ice' ? 'rain' : c3[1], px = L + (i3 + rnd() - 0.5) / (s.nx - 1) * pw, py = Y(c3[0]) + rnd() * 5;
            if (jr[jr.length - 1][1] === 'ice' && c3[0] > s.ps[i3] - 60) { kind = 'ice'; }
            x.globalAlpha = 0.9;
            if (kind === 'snow' || kind === 'sleet') {
              x.beginPath(); x.arc(px, py, kind === 'snow' ? 1.7 : 1.4, 0, 7); x.fillStyle = kind === 'snow' ? '#3a6fdc' : FALL.sleet[1]; x.fill();
            } else {
              x.beginPath(); x.moveTo(px, py); x.lineTo(px - 1.6, py + 6); x.strokeStyle = kind === 'mix' ? FALL.mix[1] : kind === 'ice' ? FALL.ice[1] : '#1f8a3c'; x.lineWidth = 1.3; x.stroke();
            }
            x.globalAlpha = 1;
          }
        }
      }
      // freezing line, tropopause and the jet
      function edge(levels, vals, col2, w, dash) {
        lines(vals, levels, function () { return 'rgba(253,251,244,.85)'; }, function () { return w + 2.4; }, function () { return []; }, false);
        lines(vals, levels, function () { return col2; }, function () { return w; }, function () { return dash; }, false);
      }
      x.save(); x.beginPath(); x.rect(L, T, pw, Y(640) - T); x.clip(); edge([2], F.pv, '#33465c', 1.4, [2, 4]); x.restore();
      edge([0], F.t, BLUE, 2.4, []);
      var best = 0, bo = 0;
      for (o3 = 0; o3 < F.spd.length; o3++) { if (F.spd[o3] > best && rowP(Math.floor(o3 / s.nx), s.ny) < 600) { best = F.spd[o3]; bo = o3; } }
      if (best >= 80) {
        lines(F.jet, [100, 150].filter(function (v) { return v < best; }), function () { return '#c97a12'; }, function (v) { return v / 100; }, function () { return []; }, false);
        tag('Jet stream ' + Math.round(best) + ' kt', L + (bo % s.nx) / (s.nx - 1) * pw, T + Math.floor(bo / s.nx) / (s.ny - 1) * ph, '#9a5608', true);
      }
      // name the two boundaries where they are clearest: scan in from A
      var fz = null, tr = null;
      for (i3 = Math.round(s.nx * 0.04); i3 < s.nx * 0.96 && !(fz && tr); i3 += 3) {
        for (j3 = 1; j3 < s.ny; j3++) {
          o3 = j3 * s.nx + i3; var pp = rowP(j3, s.ny);
          if (!tr && pp > 130 && F.trop[o3 - s.nx] >= 2 && F.trop[o3] < 2) { tr = [i3 + s.nx * 0.05, j3]; }
          if (!fz && pp < s.ps[i3] - 70 && F.t[o3 - s.nx] <= 0 && F.t[o3] > 0) { fz = [i3 + s.nx * 0.04, j3]; }
        }
      }
      if (tr) { tag('Top of the weather', L + tr[0] / s.nx * pw, T + tr[1] / s.ny * ph - 11, '#33465c'); }
      if (fz) { tag('Freezing line', L + fz[0] / s.nx * pw, T + fz[1] / s.ny * ph - 11, '#235a96'); }
    }
    x.fillStyle = '#8d7350'; x.beginPath(); x.moveTo(L, T + ph);
    s.ps.forEach(function (p, i2) { x.lineTo(L + i2 / (s.nx - 1) * pw, Y(Math.min(p, PB))); }); x.lineTo(L + pw, T + ph); x.closePath(); x.fill(); x.restore();
    x.strokeStyle = INK; x.lineWidth = 1; x.strokeRect(L, T, pw, ph);
    x.fillStyle = INK; x.font = '12px ' + sans; x.textBaseline = 'middle'; x.textAlign = 'right';
    (s.low ? [2, 5, 10, 15, 20, 25, 30] : [5, 10, 20, 30, 40, 50]).forEach(function (k) { var p = pStd(k * 1000); x.fillText(k + 'k ft', L - 6, Y(p)); x.fillRect(L - 4, Y(p) - 0.5, 4, 1); });
    x.textAlign = 'left'; x.fillStyle = QUIET;
    (s.low ? [1000, 925, 850, 700, 600, 500, 400, 300] : [1000, 850, 700, 500, 400, 300, 200, 150, 100]).forEach(function (p) { x.fillText(p, L + pw + 7, Y(p)); x.fillRect(L + pw, Y(p) - 0.5, 4, 1); }); x.fillStyle = INK;
    var nt = W < 520 ? 3 : 6; x.textBaseline = 'alphabetic';
    var towns = (s.towns || []).filter(function (c) { return c.x > 0.05 && c.x < 0.95; }), shown = [];
    x.font = '600 12.5px ' + sans; x.textAlign = 'center';
    towns.forEach(function (c) {                                             // towns on or near the line; Philadelphia first
      var xx2 = L + c.x * pw, w2 = x.measureText(c.name).width / 2 + 9;
      if (xx2 - w2 < L + 38 || xx2 + w2 > L + pw - 38 || shown.some(function (z) { return Math.abs(z[0] - xx2) < z[1] + w2; })) { return; }
      shown.push([xx2, w2]); var ph2 = c.name === 'Philadelphia';
      x.fillStyle = ph2 ? '#ecc784' : PAPER; x.strokeStyle = INK; x.lineWidth = 1.4; x.beginPath(); x.arc(xx2, T + ph, ph2 ? 5 : 3.6, 0, 7); x.fill(); x.stroke();
      x.fillStyle = INK; x.font = (ph2 ? '700' : '600') + ' 12.5px ' + sans; x.fillText(c.name, xx2, T + ph + 18);
    });
    x.font = '12px ' + sans;
    for (var k = 0; k <= nt; k++) {
      if (shown.length && k > 0 && k < nt) {
        x.fillStyle = QUIET; x.textAlign = 'center'; x.fillText(Math.round(k / nt * s.km * 0.621371) + ' mi', L + k / nt * pw, T + ph + 34); x.fillStyle = INK; continue;
      }
      var f2 = k / nt, pt = s.pts[Math.round(f2 * (s.nx - 1))], xx = L + f2 * pw; x.textAlign = k === 0 ? 'left' : k === nt ? 'right' : 'center';
      x.fillText(pt[1].toFixed(1) + 'N ' + Math.abs(pt[0]).toFixed(1) + 'W', xx, T + ph + 17); x.fillStyle = QUIET; x.fillText(Math.round(f2 * s.km * 0.621371) + ' mi', xx, T + ph + 34); x.fillStyle = INK;
    }
    [['A', L + 15], ['B', L + pw - 15]].forEach(function (m) { x.fillStyle = INK; x.beginPath(); x.arc(m[1], T + ph - 17, 11, 0, 7); x.fill(); x.fillStyle = PAPER; x.font = '700 14px ' + sans; x.textAlign = 'center'; x.textBaseline = 'middle'; x.fillText(m[0], m[1], T + ph - 16.5); });
    return { L: L, T: T, pw: pw, ph: ph };
  }
  function unstable(s, o) { return s.f.mpv[o] < -0.05 && s.f.rh[o] >= 80; }
  // the strongest separate areas of rising air, and which lifting mechanisms sit with each
  function lifts(s) {
    var F = s.f, c = [], out = [], i, j, o;
    for (j = 0; j < s.ny; j++) { for (i = 2; i < s.nx - 2; i++) { o = j * s.nx + i; var p = rowP(j, s.ny); if (p > 250 && p < s.ps[i] - 25 && F.w[o] >= 5) { c.push([F.w[o], i, j]); } } }
    c.sort(function (a, b) { return b[0] - a[0]; });
    c.forEach(function (q) {
      if (out.length >= 3 || q[0] < 0.3 * c[0][0] || out.some(function (m) { return Math.abs(m.i - q[1]) < s.nx * 0.14; })) { return; }
      out.push({ w: q[0], i: q[1], j: q[2] });
    });
    out.forEach(function (m) {
      var p0 = rowP(m.j, s.ny), w = Math.max(2, Math.round(60 / s.km * s.nx)), fg = 0, qg = 0, un = 0, n = 0;      // look within 60 km, from 200 mb below to 50 mb above
      for (j = 0; j < s.ny; j++) {
        var p = rowP(j, s.ny); if (p > p0 + 200 || p < p0 - 50) { continue; }
        for (i = Math.max(0, m.i - w); i <= Math.min(s.nx - 1, m.i + w); i++) {
          if (p > s.ps[i] - 5) { continue; }
          o = j * s.nx + i; fg = Math.max(fg, F.fg[o] || 0); if (Math.abs(p - p0) <= 120) { qg += F.qg[o] || 0; n++; un += unstable(s, o) ? 1 : 0; }
        }
      }
      m.p = p0; m.x = m.i / (s.nx - 1); m.t = F.t[m.j * s.nx + m.i]; m.rh = F.rh[m.j * s.nx + m.i]; m.why = [];
      if (fg >= 1.5) { m.why.push((fg >= 4 ? 'strong ' : '') + 'frontogenesis'); }
      if (n && qg / n >= 2) { m.why.push((qg / n >= 7 ? 'strong ' : '') + 'QG forcing'); }
      if (n && un / n >= 0.2) { m.why.push('unstable moist air'); }
      if (s.slope[m.i] >= 2 && p0 > s.ps[m.i] - 220) { m.why.push('upslope flow'); }
    });
    return out;
  }
  function liftText(s) {
    var ul = el('ol', 'lift-list');
    if (!s.lifts.length) { return el('p', 'snd-land', 'No organized area of strong lift on this slice at this time.'); }
    s.lifts.forEach(function (m) {
      var near = null; (s.all || []).forEach(function (t) { if (Math.abs(t.x - m.x) < 0.06 && (!near || Math.abs(t.x - m.x) < Math.abs(near.x - m.x))) { near = t; } });
      var li = el('li', null), why = m.why.length > 1 ? m.why.slice(0, -1).join(', ') + ' and ' + m.why[m.why.length - 1] : m.why[0];
      li.appendChild(el('b', null, (near ? (Math.abs(near.x - m.x) < 0.02 ? 'Over ' : 'Near ') + near.name : Math.round(m.x * s.km * 0.621371) + ' mi from A') + ', ' + ft(zStd(m.p)) + ' ft'));
      li.appendChild(document.createTextNode(': lift of ' + Math.round(m.w) + ' microbar/s, ' + (why ? 'lines up with ' + why : 'not clearly tied to any of these mechanisms') + '.' +
        (m.t <= -12 && m.t >= -18 && m.rh >= 80 ? ' In the snow-growth zone: a heavy snow signal if it stays cold below.' : '')));
      ul.appendChild(li);
    });
    return ul;
  }
  function shadeBar(field) {
    var s = SHADE[field], lo = s.st[0][0], hi = s.st[s.st.length - 1][0], b = el('div', 'xs-bar'), r = el('div', 'xs-ramp'), t = el('div', 'xs-ticks');
    r.style.background = 'linear-gradient(90deg,' + s.st.map(function (c) { return c[1] + ' ' + ((c[0] - lo) / (hi - lo) * 100).toFixed(1) + '%'; }).join(',') + ')';
    s.ticks.forEach(function (v) { var e = el('span', null, String(s.show ? s.show(v) : v)); e.style.left = (v - lo) / (hi - lo) * 100 + '%'; t.appendChild(e); });
    b.appendChild(el('span', 'xs-name', (field === 'sky' ? 'Air temperature' : field === 'force' ? 'Frontogenesis' : s.name) + ', ' + s.unit)); b.appendChild(r); b.appendChild(t); return b;
  }
  function sectionView(s, field, width, height, caption) {
    LOW = !!s.low;
    if (field === 'force') { s.lifts = lifts(s); height -= 26 * Math.max(1, s.lifts.length); }
    var wrap = el('div', s.low ? 'xs low' : 'xs'), cv = el('canvas', 'xs-canvas'), rd = el('p', 'snd-read', 'Move over the section to read values.');
    cv.setAttribute('role', 'img'); cv.setAttribute('aria-label', 'Vertical cross section of ' + SHADE[field].name.toLowerCase());
    var W = Math.max(340, Math.min(1180, width)), H = Math.round(Math.max(250, Math.min(470, W * 0.62, height || 440))), box = drawSection(cv, s, field, W, H);
    var top = el('div', 'xs-top'); top.appendChild(caption); top.appendChild(shadeBar(field)); wrap.appendChild(top); wrap.appendChild(cv);
    function read(e) {
      LOW = !!s.low;
      var b = cv.getBoundingClientRect(), X_ = (e.clientX - b.left) / b.width * W, Y_ = (e.clientY - b.top) / b.height * H;
      var fx = (X_ - box.L) / box.pw, fy = (Y_ - box.T) / box.ph; if (fx < 0 || fx > 1 || fy < 0 || fy > 1) { return; }
      var i = Math.round(fx * (s.nx - 1)), j = Math.round(fy * (s.ny - 1)), o = j * s.nx + i, p = rowP(j, s.ny), F = s.f;
      if (p > s.ps[i]) { rd.textContent = 'Below ground'; return; }
      if (field === 'sky') {
        rd.textContent = ft(zStd(p)) + ' ft, ' + Math.round(fx * s.km * 0.621371) + ' mi from A: ' + Math.round(F.t[o] * 1.8 + 32) + ' F, humidity ' + Math.round(F.rh[o]) + '%' +
          (cloud(F.rh[o], p) > 0.5 ? ' (cloud)' : '') + ', wind ' + Math.round(F.spd[o]) + ' kt'; return;
      }
      if (field === 'force') {
        rd.textContent = Math.round(p) + ' mb, ' + ft(zStd(p)) + ' ft: lift ' + F.w[o].toFixed(1) + ', frontogenesis ' + F.fg[o].toFixed(1) + (F.qg[o] === F.qg[o] ? ', QG forcing ' + F.qg[o].toFixed(1) : '') +
          ', ' + F.t[o].toFixed(0) + ' C, humidity ' + Math.round(F.rh[o]) + '%' + (unstable(s, o) ? ', unstable moist air' : ''); return;
      }
      rd.textContent = Math.round(p) + ' mb, ' + Math.round(fx * s.km * 0.621371) + ' mi from A: ' + F.t[o].toFixed(1) + ' C, PV ' + F.pv[o].toFixed(1) + ' PVU, ' + rose(-F.u[o], -F.v[o])[1] + ' wind ' + Math.round(F.spd[o]) + ' kt (' +
        Math.round(Math.abs(F.out[o])) + ' kt from the ' + s.from[F.out[o] >= 0 ? 0 : 1] + ' across the line)' + (field === 'fg' ? ', frontogenesis ' + F.fg[o].toFixed(1) : field === 'qg' ? ', QG forcing ' + F.qg[o].toFixed(1) : '') + (field === 'rh' ? ', RH ' + Math.round(F.rh[o]) + '%' : field === 'w' ? ', lift ' + F.w[o].toFixed(1) : '');
    }
    cv.addEventListener('pointermove', read); cv.addEventListener('pointerdown', read);
    wrap.appendChild(rd);
    if (field === 'force') {
      wrap.appendChild(key([['Rising air (omega)', 'background:#4fae78'], ['Frontogenesis', 'background:#c65aa3;height:9px'], ['QG forcing', 'height:0;border-top:2px dashed #ef8650'],
        ['Unstable moist air', 'background:repeating-linear-gradient(135deg,#e2a93a 0 2px,transparent 2px 5px);height:10px'], ['Snow-growth zone', 'height:0;border-top:2px dotted #b7a3ea'], ['Freezing line', 'background:#5f9fe0']]));
      wrap.insertBefore(liftText(s), rd); return wrap;
    }
    if (field === 'sky') {
      wrap.appendChild(key([['Clouds', 'background:#faf9f4;height:9px'], ['Snow', 'background:#6d9bf0;width:6px;height:6px;border-radius:50%'], ['Rain', 'background:#46b866;width:3px;height:10px'],
        ['Mix or sleet', 'background:#cf74c8;width:6px;height:6px;border-radius:50%'], ['Freezing rain', 'background:#f05a5a;width:3px;height:10px'], ['Freezing line, 32 F', 'background:#5f9fe0'], ['Jet stream', 'background:#e8a13c'], ['Top of the weather (tropopause)', 'height:0;border-top:3px dotted #fdfbf4']]));
      return wrap;
    }
    wrap.appendChild(key([['Wind across the line from the ' + s.from[0] + ', kt', 'background:#c79be0'], ['From the ' + s.from[1] + ', kt', 'height:0;border-top:2px dashed #c79be0'],
      [s.theta === 'te' ? 'Equivalent potential temperature, K' : 'Potential temperature, K', 'background:#86c5a4;height:2px'], ['Tropopause (2 PVU)', 'height:0;border-top:3px dotted #fdfbf4']]));
    return wrap;
  }

  root.PWAColumns = { index: index, meta: loadMeta, inside: inside, profile: profile, sounding: soundingView, slice: slice, section: sectionView, shades: SHADE, great: gc,
    _t: { analyze: analyze, parcel: parcel, thetaE: thetaE, wetBulb: wetBulb, journey: journey, lcl: lcl, moistTo: moistTo, dewpoint: dewpoint, sample: sample } };
  if (typeof module !== 'undefined') { module.exports = root.PWAColumns; }
})(typeof window !== 'undefined' ? window : globalThis);
