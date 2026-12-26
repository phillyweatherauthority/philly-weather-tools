/* Philadelphia's five biggest snowstorms: hour-by-hour player.
   <div id="pwa-storms"></div> + this script. Frames are on the storms-data branch: for each storm and layer,
   one file holding 37 pictures back to back (scripts/storms.py), so a whole loop is a single download. */
(function () {
  var BASE = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/storms-data/';
  var STORMS = [['1996', '30.7'], ['2010', '28.5'], ['2009', '23.2'], ['2016', '22.4'], ['1983', '21.3']];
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
    '.pst-cap{margin:0 0 14px}@media(max-width:600px){.pst button{padding:7px 9px;font-size:.94em}.pst-storms button{flex:1 1 30%}}';
  var S = { storm: '1996', layer: 'radar', f: 4, all: false, play: null }, meta = {}, packs = {}, el = {}, seq = 0;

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
  function layerInfo() { return LAYERS.filter(function (l) { return l[0] === S.layer; })[0]; }

  function frame() {                                                      // show frame S.f with what is already loaded
    el.range.value = S.f;
    (el.cells || []).forEach(function (c) { if (c.urls) { c.img.src = c.urls[S.f]; } if (c.p && c.meta) { c.p.textContent = c.meta.times[S.f].label; } });
    var m = el.cells && el.cells[0].meta; if (!m) { return; }
    el.time.textContent = '';
    if (S.all) { var w = when(m.times[S.f]); el.time.appendChild(h('b', '', w.charAt(0).toUpperCase() + w.slice(1))); }
    else { el.time.appendChild(h('b', '', m.times[S.f].label)); el.time.appendChild(document.createTextNode(', ' + when(m.times[S.f]))); }
    el.range.setAttribute('aria-valuetext', el.time.textContent);
  }
  function cell(k, small) {
    var box = h('div'), v = h('div', 'pst-view'), img = h('img'), msg = h('p', 'pst-msg', 'Loading the storm...'); img.alt = ''; img.hidden = true;
    v.appendChild(msg); v.appendChild(img); box.appendChild(v);
    var c = { box: box, img: img, key: k }, my = seq;
    if (small) { var t = h('p'); t.appendChild(h('b', '', k + ', ' + STORMS.filter(function (s) { return s[0] === k; })[0][1] + ' inches')); box.appendChild(t); c.p = h('p'); box.appendChild(c.p); }
    getMeta(k).then(function (m) { c.meta = m; if (my === seq) { frame(); } return getPack(k, S.layer + (small ? '-s' : '')); }).then(function (u) {
      if (my !== seq) { return; }
      c.urls = u; img.alt = layerInfo()[1] + ' map, ' + c.meta.title + ' snowstorm'; msg.hidden = true; msg.style.display = 'none'; img.hidden = false; frame();
      u.forEach(function (x) { var i = new Image(); i.src = x; });
    }).catch(function () { if (my === seq) { msg.textContent = 'This did not load. Check your connection and pick the storm again.'; } });
    return c;
  }
  function draw() {
    seq++; press(el.storms, S.all ? 'all' : S.storm); press(el.layers, S.layer); el.stage.textContent = '';
    el.cap.textContent = layerInfo()[2] + (S.layer === 'radar' && (S.all || S.storm === '1983') ? ' No national radar archive reaches back to 1983, so that storm shows an estimate.' : '');
    if (S.all) { var g = h('div', 'pst-grid'); el.cells = STORMS.map(function (s) { var c = cell(s[0], true); g.appendChild(c.box); return c; }); el.stage.appendChild(g); }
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
  function go() {
    var root = document.getElementById('pwa-storms'); if (!root || root.dataset.done) { return; } root.dataset.done = '1';
    var st = h('style'); st.textContent = CSS; document.head.appendChild(st); root.className = 'pst'; root.textContent = '';
    el.storms = h('div', 'pst-row pst-storms'); el.storms.setAttribute('role', 'group'); el.storms.setAttribute('aria-label', 'Storm');
    STORMS.forEach(function (s) { var b = h('button'); b.type = 'button'; b.dataset.v = s[0]; b.appendChild(h('b', '', s[0])); b.appendChild(h('span', '', s[1] + ' inches')); b.onclick = function () { S.storm = s[0]; S.all = false; draw(); }; el.storms.appendChild(b); });
    var all = h('button'); all.type = 'button'; all.dataset.v = 'all'; all.appendChild(h('b', '', 'All five')); all.appendChild(h('span', '', 'side by side')); all.onclick = function () { S.all = true; draw(); }; el.storms.appendChild(all);
    el.layers = h('div', 'pst-row'); el.layers.setAttribute('role', 'group'); el.layers.setAttribute('aria-label', 'Map');
    LAYERS.forEach(function (l) { var b = h('button', '', l[1]); b.type = 'button'; b.dataset.v = l[0]; b.onclick = function () { S.layer = l[0]; draw(); }; el.layers.appendChild(b); });
    el.stage = h('div'); el.cap = h('p', 'pst-cap'); el.time = h('p', 'pst-time'); el.time.setAttribute('aria-live', 'off');
    var ctl = h('div', 'pst-ctl'); el.play = h('button', '', 'Play'); el.play.type = 'button'; el.play.style.minWidth = '78px'; el.play.onclick = play;
    el.range = h('input'); el.range.type = 'range'; el.range.min = 0; el.range.max = 36; el.range.step = 1; el.range.setAttribute('aria-label', 'Hour of the storm');
    el.range.oninput = function () { stop(); S.f = +el.range.value; frame(); };
    ctl.appendChild(el.play); ctl.appendChild(el.range);
    [el.storms, el.layers, el.stage, ctl, el.time, el.cap].forEach(function (x) { root.appendChild(x); });
    var q = /storm=(\w+)(?:&map=(\w+))?/.exec(location.hash);
    if (q) { if (q[1] === 'all') { S.all = true; } else if (STORMS.some(function (s) { return s[0] === q[1]; })) { S.storm = q[1]; } if (LAYERS.some(function (l) { return l[0] === q[2]; })) { S.layer = q[2]; } }
    draw();
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', go); } else { go(); }
})();
