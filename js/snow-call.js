/* Snow-call map - phillyweatherauthority.com
   Draws the site's first or final snow call from town numbers kept right in the
   page, so the call can be updated by editing one small JSON block:

   <div class="pwa-call">
     <script type="application/json">
     {"call":"first","when":"Tuesday night into Wednesday morning",
      "made":"Made Sunday 4 PM. Final call Monday evening.",
      "bands":[1,3,6,10],"low_label":"Mostly rain",
      "towns":{"Philadelphia":[3,"2-4"],"Atlantic City":[0,"Rain"],"Allentown":8}}
     </script>
   </div>

   "band_labels":["0-1"] renames legend boxes from the left when the cutoffs read badly.
   Town values are inches, or [inches, label]. A label made only of numbers and
   dashes gets an inch mark added. Draws a 1080x1350 image (the social size),
   shown at page width, with a button to save it as a PNG. */
(function () {
  var RAW = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/main/data/';
  var W = 1080, H = 1350, MX = 50, MY = 262, MW = 980, MH = 870;
  var LAT0 = 39.05, LAT1 = 40.85, COS = Math.cos(40 * Math.PI / 180);
  var HALF = (MW / MH) * (LAT1 - LAT0) / COS / 2, LON0 = -75.195 - HALF, LON1 = -75.195 + HALF;
  var NAVY = '#0d1b30', SNOW = '#f0f6fc', ACCENT = '#60b0ff', GOLD = '#ffc454', MUTED = '#96a8be';
  var BANDS = ['#dfe8f1', '#a9cbef', '#5f97e0', '#7d5bd0', '#c94aa3', '#962878'];
  var BAND_TEXT = [NAVY, NAVY, NAVY, '#fff', '#fff', '#fff'];
  var COND = '"Roboto Condensed", "Arial Narrow", Arial, sans-serif', SANS = 'Arial, Helvetica, sans-serif';

  var boxes = document.querySelectorAll('.pwa-call');
  if (!boxes.length) { return; }

  function xy(lat, lon) { return [(lon - LON0) / (LON1 - LON0) * MW, (LAT1 - lat) / (LAT1 - LAT0) * MH]; }
  function rgb(h) { return [parseInt(h.substr(1, 2), 16), parseInt(h.substr(3, 2), 16), parseInt(h.substr(5, 2), 16)]; }
  function label(v, t) {
    if (t === undefined || t === null || t === '') { return v <= 0 ? 'Rain' : (Math.round(v * 10) / 10) + '"'; }
    return /^[0-9.\- ]+$/.test(String(t)) ? t + '"' : String(t);
  }

  function surface(pts, nx, ny) {
    // inverse-distance blend of the town numbers (every spot follows its nearest
    // towns, even near the edges), then a light blur so the bands come out smooth
    var raw = new Float32Array(nx * ny), out = new Float32Array(nx * ny);
    for (var j = 0; j < ny; j++) {
      var la = LAT1 - (j + 0.5) / ny * (LAT1 - LAT0);
      for (var i = 0; i < nx; i++) {
        var lo = LON0 + (i + 0.5) / nx * (LON1 - LON0), sw = 0, sv = 0;
        for (var k = 0; k < pts.length; k++) {
          var dy = la - pts[k][0], dx = (lo - pts[k][1]) * COS, d2 = dx * dx + dy * dy + 0.0009;
          var w = 1 / (d2 * d2);
          sw += w; sv += w * pts[k][2];
        }
        raw[j * nx + i] = sv / sw;
      }
    }
    var R = 6;
    for (var j2 = 0; j2 < ny; j2++) {
      for (var i2 = 0; i2 < nx; i2++) {
        var s = 0, n = 0;
        for (var a = -R; a <= R; a++) {
          for (var b = -R; b <= R; b++) {
            var jj = j2 + a, ii = i2 + b;
            if (jj >= 0 && jj < ny && ii >= 0 && ii < nx && a * a + b * b <= R * R) { s += raw[jj * nx + ii]; n++; }
          }
        }
        out[j2 * nx + i2] = s / n;
      }
    }
    return out;
  }

  function draw(cv, spec, towns, lines) {
    var x = cv.getContext('2d');
    cv.width = W; cv.height = H;
    x.fillStyle = NAVY; x.fillRect(0, 0, W, H);
    var edges = spec.bands || [1, 3, 6, 10], pts = [], labs = {};
    Object.keys(spec.towns).forEach(function (n) {
      if (!towns[n]) { return; }
      var v = spec.towns[n], num = Array.isArray(v) ? Number(v[0]) : Number(v), t = Array.isArray(v) ? v[1] : null;
      pts.push([towns[n].lat, towns[n].lon, num]); labs[n] = label(num, t);
    });
    // bands
    var nx = 196, ny = 174, f = surface(pts, nx, ny);
    var img = x.createImageData(MW, MH), d = img.data, cols = BANDS.map(rgb);
    for (var py = 0; py < MH; py++) {
      var gy = py / MH * ny - 0.5, j0 = Math.max(0, Math.min(ny - 2, Math.floor(gy))), ty = Math.max(0, Math.min(1, gy - j0));
      for (var px = 0; px < MW; px++) {
        var gx = px / MW * nx - 0.5, i0 = Math.max(0, Math.min(nx - 2, Math.floor(gx))), tx = Math.max(0, Math.min(1, gx - i0));
        var v = (f[j0 * nx + i0] * (1 - tx) + f[j0 * nx + i0 + 1] * tx) * (1 - ty) + (f[(j0 + 1) * nx + i0] * (1 - tx) + f[(j0 + 1) * nx + i0 + 1] * tx) * ty;
        var b = 0; for (var e = 0; e < edges.length; e++) { if (v >= edges[e]) { b = e + 1; } }
        var c = cols[b], o = (py * MW + px) * 4;
        d[o] = c[0]; d[o + 1] = c[1]; d[o + 2] = c[2]; d[o + 3] = 255;
      }
    }
    var off = document.createElement('canvas'); off.width = MW; off.height = MH;
    var ox = off.getContext('2d'); ox.putImageData(img, 0, 0);
    [['county', 'rgba(13,27,48,.28)', 1.1], ['state', 'rgba(13,27,48,.85)', 2.5]].forEach(function (s) {
      ox.beginPath();
      lines[s[0]].forEach(function (ln) { ln.forEach(function (q, k) { var a = xy(q[1], q[0]); if (k) { ox.lineTo(a[0], a[1]); } else { ox.moveTo(a[0], a[1]); } }); });
      ox.strokeStyle = s[1]; ox.lineWidth = s[2]; ox.lineJoin = 'round'; ox.stroke();
    });
    x.save(); x.beginPath();
    if (x.roundRect) { x.roundRect(MX, MY, MW, MH, 18); } else { x.rect(MX, MY, MW, MH); }
    x.clip(); x.drawImage(off, MX, MY); x.restore();

    // header with a thin blue outline
    x.textAlign = 'center'; x.textBaseline = 'middle';
    x.font = '700 34px ' + COND; var ht = 'PHILADELPHIA WEATHER AUTHORITY', tw = x.measureText(ht).width;
    x.strokeStyle = ACCENT; x.lineWidth = 2; x.beginPath();
    if (x.roundRect) { x.roundRect((W - tw) / 2 - 20, 36, tw + 40, 52, 10); } else { x.rect((W - tw) / 2 - 20, 36, tw + 40, 52); }
    x.stroke(); x.fillStyle = ACCENT; x.fillText(ht, W / 2, 63);
    x.font = '800 96px ' + COND; x.fillStyle = SNOW;
    x.fillText((spec.call === 'final' ? 'FINAL' : 'FIRST') + ' CALL: SNOW', W / 2, 152);
    x.font = 'bold 34px ' + SANS; x.fillStyle = GOLD; x.fillText(spec.when || '', W / 2, 220);

    // towns, biggest first, skipping labels that would collide
    var taken = [];
    var names = Object.keys(labs).sort(function (a, b) { return (towns[b].major ? 1 : 0) - (towns[a].major ? 1 : 0); });
    x.textAlign = 'left';
    names.forEach(function (n) {
      var t = towns[n]; if (t.anchor === 'x') { return; }
      var a = xy(t.lat, t.lon), X = a[0] + MX, Y = a[1] + MY;
      if (X < MX + 4 || X > MX + MW - 4 || Y < MY + 4 || Y > MY + MH - 4) { return; }
      var big = t.major, s = n + '  ' + labs[n], r = big ? 8 : 5;
      x.font = 'bold ' + (big ? 31 : 25) + 'px ' + SANS;
      var sw = x.measureText(s).width, sh = big ? 36 : 30, spot = null;
      var order = [t.anchor || 'r'].concat(['r', 'l', 'b', 't'].filter(function (q) { return q !== (t.anchor || 'r'); }));
      for (var k = 0; k < order.length && !spot; k++) {
        var p = { r: [X + 12, Y], l: [X - 12 - sw, Y], b: [X - sw / 2, Y + 28], t: [X - sw / 2, Y - 28] }[order[k]];
        if (p[0] < MX + 6 || p[0] + sw > MX + MW - 6) { continue; }
        var bx = [p[0] - 4, p[1] - sh / 2, p[0] + sw + 4, p[1] + sh / 2];
        if (taken.some(function (q) { return !(bx[2] < q[0] || bx[0] > q[2] || bx[3] < q[1] || bx[1] > q[3]); })) { continue; }
        spot = [p[0], p[1], bx];
      }
      x.fillStyle = NAVY; x.beginPath(); x.arc(X, Y, r, 0, 7); x.fill();
      taken.push([X - r - 2, Y - r - 2, X + r + 2, Y + r + 2]);
      if (!spot) { return; }
      taken.push(spot[2]);
      x.lineWidth = 7; x.lineJoin = 'round'; x.strokeStyle = 'rgba(255,255,255,.95)';
      x.strokeText(s, spot[0], spot[1]); x.fillStyle = NAVY; x.fillText(s, spot[0], spot[1]);
    });

    // legend, footer, link
    var ll = [spec.low_label || 'Mostly rain'];
    var bl = spec.band_labels || [];          // optional wording, e.g. ["0-1", "1-3"]
    edges.forEach(function (e, k) { ll.push(bl[k] ? label(e, bl[k]) : k + 1 < edges.length ? e + '-' + edges[k + 1] + '"' : e + '"+'); });
    var gap = 10, bw = (W - 2 * MX - gap * (ll.length - 1)) / ll.length;
    x.textAlign = 'center'; x.font = 'bold ' + (ll.length <= 5 ? 28 : 24) + 'px ' + SANS;
    ll.forEach(function (t, k) {
      var x0 = MX + k * (bw + gap); x.fillStyle = BANDS[k]; x.beginPath();
      if (x.roundRect) { x.roundRect(x0, 1150, bw, 56, 10); } else { x.rect(x0, 1150, bw, 56); }
      x.fill(); x.fillStyle = BAND_TEXT[k]; x.fillText(t, x0 + bw / 2, 1179);
    });
    x.font = '24px ' + SANS; x.fillStyle = MUTED; x.fillText(spec.made || '', W / 2, 1240);
    x.fillStyle = ACCENT; x.beginPath();
    if (x.roundRect) { x.roundRect(MX, 1268, W - 2 * MX, 58, 16); } else { x.rect(MX, 1268, W - 2 * MX, 58); }
    x.fill(); x.font = 'bold 30px ' + SANS; x.fillStyle = NAVY;
    x.fillText('Live storm updates: PhillyWeatherAuthority.com/storm', W / 2, 1298);
  }

  // the page loads Roboto Condensed from Google Fonts; wait for it briefly so the header draws in it
  var fontReady = (document.fonts && document.fonts.load ? Promise.race([
    Promise.all([document.fonts.load('800 96px "Roboto Condensed"'), document.fonts.load('700 34px "Roboto Condensed"')]),
    new Promise(function (r) { setTimeout(r, 2500); })
  ]) : Promise.resolve()).catch(function () {});
  var getJ = function (u) { return fetch(u).then(function (r) { return r.json(); }); };
  Promise.all([getJ(RAW + 'philly_towns.json'), getJ(RAW + 'philly_outlines.json'), fontReady]).then(function (r) {
    var towns = {}; r[0].towns.forEach(function (t) { towns[t.name] = t; });
    boxes.forEach(function (box) {
      var spec;
      try { spec = JSON.parse(box.querySelector('script[type="application/json"]').textContent); } catch (e) { return; }
      var cv = document.createElement('canvas');
      cv.style.cssText = 'display:block;width:100%;max-width:540px;height:auto;margin:0 auto;border-radius:10px';
      cv.setAttribute('role', 'img');
      cv.setAttribute('aria-label', (spec.call === 'final' ? 'Final' : 'First') + ' snow call map for ' + (spec.when || 'the storm') + ': ' +
        Object.keys(spec.towns).map(function (n) { var v = spec.towns[n]; return n + ' ' + label(Array.isArray(v) ? v[0] : v, Array.isArray(v) ? v[1] : null); }).join(', '));
      box.appendChild(cv);
      draw(cv, spec, towns, r[1]);
      var a = document.createElement('a');
      a.textContent = 'Save this map'; a.className = 'pwa-call-save'; a.href = '#';
      a.style.cssText = 'display:inline-block;margin:8px 0 0;font-weight:700';
      a.addEventListener('click', function (ev) {
        ev.preventDefault();
        cv.toBlob(function (b) {
          var u = URL.createObjectURL(b), l = document.createElement('a');
          l.href = u; l.download = 'philly-snow-' + (spec.call || 'first') + '-call.png';
          document.body.appendChild(l); l.click(); l.remove(); setTimeout(function () { URL.revokeObjectURL(u); }, 4000);
        }, 'image/png');
      });
      var p = document.createElement('p'); p.style.textAlign = 'center'; p.appendChild(a); box.appendChild(p);
    });
  });
})();
