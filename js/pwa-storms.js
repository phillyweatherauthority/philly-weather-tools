/* Philadelphia snowstorms of a foot or more since 1940: hour-by-hour player, compare two, share a view.
   <div id="pwa-storms"></div> + this script; optional <div id="pwa-any-date"></div> opens any date in Copernicus Weather Replay. Frames are on the storms-data branch: for each storm and layer,
   one file holding 37 pictures back to back (scripts/storms.py), so a whole loop is a single download. */
(function () {
  var BASE = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/storms-data/';
  var STORMS = [['1996', '30.7', 'Jan 7-8, 1996'], ['2010', '28.5', 'Feb 5-6, 2010'], ['2009', '23.2', 'Dec 19-20, 2009'], ['2016', '22.4', 'Jan 22-23, 2016'], ['1983', '21.3', 'Feb 11-12, 1983'],
    ['2003', '18.7', 'Feb 16-17, 2003'], ['2010b', '15.8', 'Feb 9-10, 2010'], ['2011', '15.1', 'Jan 26-27, 2011'], ['1960', '14.6', 'Dec 11-12, 1960'], ['1979', '14.3', 'Feb 18-19, 1979'],
    ['2026', '14.0', 'Feb 22-23, 2026'], ['1978b', '13.6', 'Feb 6-7, 1978'], ['2014', '13.5', 'Jan 21, 2014'], ['1961', '13.2', 'Jan 19-20, 1961'], ['1978', '13.2', 'Jan 19-20, 1978'],
    ['1958', '13.0', 'Feb 15-16, 1958'], ['1966', '12.7', 'Dec 24-25, 1966'], ['2005', '12.6', 'Jan 22-23, 2005'], ['2010c', '12.4', 'Dec 26-27, 2010'], ['1993', '12.0', 'Mar 13-14, 1993'], ['2006', '12.0', 'Feb 11-12, 2006']];
  var TOP = STORMS.slice(0, 5), REPLAY = 'https://weather-replay.climate.copernicus.eu/?lat=39.9&lon=-75.2&zoom=5&proj=mercator&pickLat=39.9&pickLon=-75.2&layers=precip,mslContours,particles&datetime=';
  var LAYERS = [
    ['radar', 'Radar', 'Watch for narrow, dark blue bands that stall. Those bands are where snow piles up fastest, and where they sat decided who got the most.'],
    ['surface', 'Surface', 'The L is the storm. The tighter the lines around it, the stronger the wind. Heavy snow here usually comes when it passes off the Delmarva and Jersey coast, close enough to reach us but far enough to keep the cold air in.'],
    ['h500', '500 mb', 'The engine, about 18,000 feet up. The orange and purple is spin in the upper trough. When it digs under us and closes off into a circle, the storm slows down and deepens.'],
    ['qg', 'QG forcing', 'Where the large-scale pattern forces air to rise (red). Green lines show where the air actually rose. Red over the Mid-Atlantic means the whole atmosphere is working for snow.'],
    ['bands', 'Snow bands', 'Purple is frontogenesis: warm ocean air being squeezed against cold air inland, about a mile or two up. Where purple and tight green lines overlap, expect the heaviest bands.'],
    ['side', 'Side view', 'A slice through the storm from Lake Erie, over Philadelphia, to the ocean. Look for the purple front sloping up over the city with green lift above it, and whether the lift reaches the dotted snow-growth zone, where the big flakes form.'],
    ['jet', 'Jet stream', 'About 34,000 feet up. Air rises fastest on the left side of the zone where the strongest winds end, and on the right side of the zone where they begin. When both sit over the coast at once, they work together.']
  ];
  var CSS = '.pst{--ink:#1e302b;--q:#56645a;--g:#173d35;--o:#ecc784;color:var(--ink);font-family:inherit}' +
    '.pst *{box-sizing:border-box}.pst-row{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}' +
    '.pst button{font:inherit;color:var(--ink);background:none;border:1px solid #9aa79c;border-radius:4px;padding:7px 12px;cursor:pointer;line-height:1.15;text-transform:none;letter-spacing:0;min-height:40px}' +
    '.pst button:hover{border-color:var(--g)}.pst button:focus-visible,.pst input:focus-visible{outline:3px solid var(--o);outline-offset:2px}' +
    '.pst button[aria-pressed=true]{background:var(--g);border-color:var(--g);color:#fdfbf4}' +
    '.pst-storms button{flex:1 1 92px;text-align:left}.pst-storms b{display:block;font-size:1.25em}.pst-storms span{font-size:.86em}' +
    '.pst-view{position:relative;border:1px solid #c6cdbf;border-radius:4px;overflow:hidden;aspect-ratio:9/7.9;background:#fdfbf4}' +
    '.pst-view img{position:absolute;inset:0;width:100%;height:100%;display:block;margin:0;border-radius:0;max-width:none}' +
    '.pst-msg{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center;padding:20px;color:var(--q)}' +
    '.pst-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}@media(min-width:900px){.pst-grid{grid-template-columns:repeat(3,minmax(0,1fr))}}' +
    '.pst-grid p{margin:4px 0 0;font-size:.86em}.pst-ctl{display:flex;align-items:center;gap:12px;margin:12px 0 4px}' +
    '.pst-ctl input{flex:1;min-width:0;accent-color:var(--g);height:32px;margin:0}.pst-time{margin:0 0 10px;font-size:1.02em}.pst-time b{font-weight:700}' +
    '.pst-cap{margin:0 0 14px}.pst-pick{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:8px 12px;margin:0 0 12px}.pst-pick label{display:block;font-size:.9em}.pst select,.pst input[type=date]{display:block;width:100%;font:inherit;font-size:16px;color:var(--ink);background:#fff;border:1px solid #9aa79c;border-radius:4px;min-height:42px;padding:6px 8px;margin:3px 0 0}' +
    '.pst select:focus-visible{outline:3px solid var(--o);outline-offset:2px}.pst-two{grid-template-columns:repeat(2,minmax(0,1fr))!important}.pst-links{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;margin:0 0 12px}.pst-date{display:block;max-width:320px;margin:0 0 10px}@media(max-width:600px){.pst-two{grid-template-columns:minmax(0,1fr)!important}.pst button{padding:7px 9px;font-size:.94em}.pst-storms button{flex:1 1 30%}}';
  var S = { storm: '1996', layer: 'radar', f: 4, all: false, vs: '', play: null }, meta = {}, packs = {}, el = {}, seq = 0;

  function h(t, c, x) { var e = document.createElement(t); if (c) { e.className = c; } if (x != null) { e.textContent = x; } return e; }
  function getMeta(k) { return meta[k] || (meta[k] = fetch(BASE + k + '/storm.json').then(function (r) { if (!r.ok) { throw r.status; } return r.json(); })); }
  function getPack(k, layer) {                                            // -> [object URL per frame]
    var id = k + '/' + layer;
    if (!packs[id]) {
      packs[id] = Promise.all([getMeta(k), fetch(BASE + id + '.bin').then(function (r) { if (!r.ok) { throw r.status; } return r.arrayBuffer(); })]).then(function (a) {
        var at = 0; return a[0].sizes[layer].map(function (n) { var u = URL.createObjectURL(new Blob([a[1].slice(at, at + n)], { type: 'image/webp' })); at += n; return u; });
      });
      packs[id].catch(function () { delete packs[id]; delete meta[k]; });
    }
    return packs[id];
  }
  function press(row, v) { Array.prototype.forEach.call(row.children, function (b) { b.setAttribute('aria-pressed', b.dataset.v === v ? 'true' : 'false'); }); }
  function when(m) { var n = m.hour; return n < 0 ? -n + (n === -1 ? ' hour' : ' hours') + ' before the snow began here' : n === 0 ? 'the snow begins in Philadelphia' : 'hour ' + n + ' of the storm'; }
  function storm(k) { return STORMS.filter(function (s) { return s[0] === k; })[0]; }
  function layerInfo() { return LAYERS.filter(function (l) { return l[0] === S.layer; })[0]; }

  function frame() {                                                      // show frame S.f with what is already loaded
    el.range.value = S.f;
    (el.cells || []).forEach(function (c) { if (c.urls) { c.img.src = c.urls[S.f]; } if (c.p && c.meta) { c.p.textContent = c.meta.times[S.f].label; } });
    var m = el.cells && el.cells[0].meta; if (!m) { return; }
    el.time.textContent = '';
    if (S.all || S.vs) { var w = when(m.times[S.f]); el.time.appendChild(h('b', '', w.charAt(0).toUpperCase() + w.slice(1))); }
    else { el.time.appendChild(h('b', '', m.times[S.f].label)); el.time.appendChild(document.createTextNode(', ' + when(m.times[S.f]))); }
    el.range.setAttribute('aria-valuetext', el.time.textContent);
    var iso = function (c) { return c.meta.times[S.f].t.replace('Z', ':00:00Z'); }, two = S.vs && el.cells[1].meta;
    el.replay.href = REPLAY + iso(el.cells[0]) + (two ? '&cmpMode=split&comparisonDatetime=' + iso(el.cells[1]) : ''); el.replay.hidden = S.all;
  }
  function cell(k, small) {
    var box = h('div'), v = h('div', 'pst-view'), img = h('img'), msg = h('p', 'pst-msg', 'Loading the storm...'); img.alt = ''; img.hidden = true;
    v.appendChild(msg); v.appendChild(img); box.appendChild(v);
    var c = { box: box, img: img, key: k }, my = seq;
    if (small) { var t = h('p'); t.appendChild(h('b', '', storm(k)[2] + ': ' + storm(k)[1] + ' inches')); box.appendChild(t); c.p = h('p'); box.appendChild(c.p); }
    getMeta(k).then(function (m) { c.meta = m; if (my === seq) { frame(); } return getPack(k, S.layer + (small ? '-s' : '')); }).then(function (u) {
      if (my !== seq) { return; }
      c.urls = u; img.alt = layerInfo()[1] + ' map, ' + c.meta.title + ' snowstorm'; msg.hidden = true; msg.style.display = 'none'; img.hidden = false; frame();
      u.forEach(function (x) { var i = new Image(); i.src = x; });
    }).catch(function () { if (my === seq) { msg.textContent = 'This did not load. Check your connection and pick the storm again.'; } });
    return c;
  }
  function draw() {
    seq++; press(el.storms, S.all ? 'all' : S.storm); el.more.value = S.all || TOP.some(function (s) { return s[0] === S.storm; }) ? '' : S.storm;
    el.vs.value = S.all ? '' : S.vs; el.said.textContent = ''; press(el.layers, S.layer); el.stage.textContent = '';
    el.cap.textContent = layerInfo()[2] + (S.layer === 'radar' && (S.all || [S.storm, S.vs].some(function (k) { return k && +k.slice(0, 4) < 1995; })) ? ' The national radar archive starts in 1995, so ' + (S.all ? '1983' : 'an older storm') + ' shows an estimate.' : '');
    if (S.all) { var g = h('div', 'pst-grid'); el.cells = TOP.map(function (s) { var c = cell(s[0], true); g.appendChild(c.box); return c; }); el.stage.appendChild(g); }
    else if (S.vs) { var g2 = h('div', 'pst-grid pst-two'); el.cells = [S.storm, S.vs].map(function (k) { var c = cell(k, true); g2.appendChild(c.box); return c; }); el.stage.appendChild(g2); }
    else { el.cells = [cell(S.storm, false)]; el.stage.appendChild(el.cells[0].box); }
    frame();
  }
  function stop() { if (S.play) { clearInterval(S.play); S.play = null; } el.play.textContent = 'Play'; }
  function play() {
    if (S.play) { stop(); return; }
    if (S.f >= 36) { S.f = 0; }
    el.play.textContent = 'Pause';
    S.play = setInterval(function () { if (!el.cells.every(function (c) { return c.urls; })) { return; } if (S.f >= 36) { stop(); return; } S.f++; frame(); }, 280);
  }
  function pick(k) { S.storm = k; S.all = false; if (S.vs === k) { S.vs = ''; } draw(); }
  function anyDate() {                                                    // any date since 1940, on the Copernicus site
    var box = document.getElementById('pwa-any-date'); if (!box || box.dataset.done) { return; } box.dataset.done = '1'; box.className = 'pst';
    var l = h('label', 'pst-date', 'Date'), d = h('input'), a = h('a', '', 'Open this date in Weather Replay'); d.type = 'date'; d.min = '1940-01-02'; d.max = new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 10); d.value = '1993-03-13';
    function set() { var ok = d.value && d.value >= d.min && d.value <= d.max; if (ok) { a.href = REPLAY + d.value + 'T17:00:00Z'; } else { a.removeAttribute('href'); } a.textContent = ok ? 'Open this date in Weather Replay' : 'Pick a date from 1940 to last week'; }
    a.target = '_blank'; a.rel = 'noopener'; d.oninput = d.onchange = set; l.appendChild(d); box.appendChild(l); box.appendChild(a); set();
  }
  function go() {
    anyDate();
    var root = document.getElementById('pwa-storms'); if (!root || root.dataset.done) { return; } root.dataset.done = '1';
    var st = h('style'); st.textContent = CSS; document.head.appendChild(st); root.className = 'pst'; root.textContent = '';
    el.storms = h('div', 'pst-row pst-storms'); el.storms.setAttribute('role', 'group'); el.storms.setAttribute('aria-label', 'Storm');
    TOP.forEach(function (s) { var b = h('button'); b.type = 'button'; b.dataset.v = s[0]; b.appendChild(h('b', '', s[0])); b.appendChild(h('span', '', s[1] + ' inches')); b.onclick = function () { pick(s[0]); }; el.storms.appendChild(b); });
    var all = h('button'); all.type = 'button'; all.dataset.v = 'all'; all.appendChild(h('b', '', 'Top five')); all.appendChild(h('span', '', 'side by side')); all.onclick = function () { S.all = true; draw(); }; el.storms.appendChild(all);
    var pk = h('div', 'pst-pick');
    function drop(label, first, list) {
      var l = h('label', '', label), x = h('select'), o = h('option', '', first); o.value = ''; x.appendChild(o);
      list.forEach(function (s) { var p = h('option', '', s[2] + ': ' + s[1] + ' in'); p.value = s[0]; x.appendChild(p); });
      l.appendChild(x); pk.appendChild(l); return x;
    }
    el.more = drop('More storms of a foot or more', 'Pick a storm', STORMS.slice(5)); el.more.onchange = function () { if (el.more.value) { pick(el.more.value); } else { draw(); } };
    el.vs = drop('Compare with', 'No second storm', STORMS); el.vs.onchange = function () { S.vs = el.vs.value === S.storm ? '' : el.vs.value; S.all = false; draw(); };
    el.layers = h('div', 'pst-row'); el.layers.setAttribute('role', 'group'); el.layers.setAttribute('aria-label', 'Map');
    LAYERS.forEach(function (l) { var b = h('button', '', l[1]); b.type = 'button'; b.dataset.v = l[0]; b.onclick = function () { S.layer = l[0]; draw(); }; el.layers.appendChild(b); });
    el.stage = h('div'); el.cap = h('p', 'pst-cap'); el.time = h('p', 'pst-time'); el.time.setAttribute('aria-live', 'off');
    var ctl = h('div', 'pst-ctl'); el.play = h('button', '', 'Play'); el.play.type = 'button'; el.play.style.minWidth = '78px'; el.play.onclick = play;
    el.range = h('input'); el.range.type = 'range'; el.range.min = 0; el.range.max = 36; el.range.step = 1; el.range.setAttribute('aria-label', 'Hour of the storm');
    el.range.oninput = function () { stop(); S.f = +el.range.value; frame(); };
    ctl.appendChild(el.play); ctl.appendChild(el.range);
    var links = h('div', 'pst-links'), share = h('button', '', 'Copy link to this view'); share.type = 'button'; el.said = h('span'); el.said.setAttribute('aria-live', 'polite');
    share.onclick = function () {
      var u = location.origin + location.pathname + '#storm=' + (S.all ? 'all' : S.storm) + '&map=' + S.layer + '&frame=' + S.f + (S.vs && !S.all ? '&vs=' + S.vs : '');
      try { history.replaceState(null, '', u); } catch (e) { /* the copy still works */ }
      (navigator.clipboard ? navigator.clipboard.writeText(u) : Promise.reject()).then(function () { el.said.textContent = 'Copied.'; }, function () { el.said.textContent = 'The link is now in your address bar.'; });
    };
    el.replay = h('a', '', 'Open this hour in Weather Replay'); el.replay.target = '_blank'; el.replay.rel = 'noopener'; el.replay.hidden = true;
    links.appendChild(share); links.appendChild(el.said); links.appendChild(el.replay);
    [el.storms, pk, el.layers, el.stage, ctl, el.time, links, el.cap].forEach(function (x) { root.appendChild(x); });
    var q = {}; location.hash.slice(1).split('&').forEach(function (x) { var y = x.split('='); q[y[0]] = y[1]; });
    if (q.storm === 'all') { S.all = true; } else if (storm(q.storm)) { S.storm = q.storm; if (storm(q.vs) && q.vs !== q.storm) { S.vs = q.vs; } }
    if (LAYERS.some(function (l) { return l[0] === q.map; })) { S.layer = q.map; }
    if (+q.frame >= 0 && +q.frame <= 36) { S.f = Math.round(+q.frame); }
    draw();
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', go); } else { go(); }
})();
