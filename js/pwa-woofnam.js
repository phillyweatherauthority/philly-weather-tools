/* WOOF-NAM charts - phillyweatherauthority.com.
   Built twice a day (00Z and 12Z runs) by .github/workflows/woofnam.yml onto the
   charts-data branch. Tabs: Philadelphia 84-hour chart, Mid-Atlantic radar/precip-type
   frames every 3 hours (slider + play), 84-hour snowfall and total precipitation.
   Model: WOOF-NAM by Recast (CC BY 4.0). */
(function () {
  var box = document.getElementById('pwa-woofnam');
  if (!box) { return; }
  var BASE = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/woofnam/';
  var bust = Math.floor(Date.now() / 1800000);
  var TABS = [
    { k: 'philly', label: 'Philly 84-hour', alt: 'WOOF-NAM 84-hour Philadelphia forecast: temperature aloft, temperature and dew point, and precipitation by type with running snow and rain totals' },
    { k: 'radar', label: 'Radar and precip type', alt: 'WOOF-NAM simulated radar colored by precipitation type over the Mid-Atlantic, every 3 hours' },
    { k: 'snow', label: 'Snowfall', alt: 'WOOF-NAM 84-hour snowfall over the Mid-Atlantic, 10:1 ratio' },
    { k: 'qpf', label: 'Total precipitation', alt: 'WOOF-NAM 84-hour total liquid precipitation over the Mid-Atlantic' }
  ];
  function el(tag, css, txt) { var e = document.createElement(tag); if (css) { e.style.cssText = css; } if (txt) { e.textContent = txt; } return e; }
  box.innerHTML = '';
  var tabs = el('div', 'display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px');
  var link = el('a', 'display:block');
  var img = el('img', 'display:block;width:100%;height:auto;border:1px solid #d5dde6;border-radius:6px');
  var ctl = el('div', 'display:none;align-items:center;gap:10px;margin:8px 0 0');
  var play = el('button', 'border:1px solid #c9d1db;border-radius:999px;padding:6px 14px;font-size:14px;cursor:pointer;background:#fff;color:#111827', 'Play');
  var slider = el('input', 'flex:1;min-width:0');
  var note = el('p', 'margin:8px 0 4px;font-size:.9em;color:#444');
  link.target = '_blank'; link.rel = 'noopener';
  link.appendChild(img);
  play.type = 'button';
  slider.type = 'range'; slider.min = 0; slider.step = 1; slider.value = 0;
  slider.setAttribute('aria-label', 'Forecast hour');
  ctl.appendChild(play); ctl.appendChild(slider);
  var frames = [], cache = {}, timer = null, cur = 'philly', btns = {};

  function src(name) { return BASE + name + '?t=' + bust; }
  function setFrame(n) {
    if (!frames.length) { return; }
    n = ((n % frames.length) + frames.length) % frames.length;
    slider.value = n;
    var s = src(frames[n]);
    img.src = s; link.href = s;
  }
  function stop() { if (timer) { clearInterval(timer); timer = null; } play.textContent = 'Play'; }
  play.onclick = function () {
    if (timer) { stop(); return; }
    play.textContent = 'Pause';
    timer = setInterval(function () { setFrame(+slider.value + 1); }, 700);
  };
  slider.oninput = function () { stop(); setFrame(+slider.value); };

  function show(k) {
    stop(); cur = k;
    var t = null;
    TABS.forEach(function (x) { if (x.k === k) { t = x; } });
    img.alt = t.alt;
    TABS.forEach(function (x) {
      var on = x.k === k;
      btns[x.k].style.background = on ? '#111827' : '#fff';
      btns[x.k].style.color = on ? '#fff' : '#111827';
    });
    if (k === 'radar') {
      ctl.style.display = frames.length ? 'flex' : 'none';
      note.textContent = 'Drag the slider or press Play to step through the next 84 hours. Updated twice a day.';
      if (frames.length) {
        setFrame(+slider.value);
        frames.forEach(function (f) { if (!cache[f]) { cache[f] = new Image(); cache[f].src = src(f); } });
      } else { note.textContent = 'The radar frames are not loading right now. Try again in a few minutes.'; }
      return;
    }
    ctl.style.display = 'none';
    var s = src(k + '.png');
    img.src = s; link.href = s;
    note.textContent = t.alt + '. Updated twice a day; tap the chart to open it full size.';
  }
  TABS.forEach(function (t) {
    var b = el('button', 'border:1px solid #c9d1db;border-radius:999px;padding:6px 14px;font-size:14px;cursor:pointer;background:#fff;color:#111827', t.label);
    b.type = 'button';
    b.onclick = function () { show(t.k); };
    btns[t.k] = b;
    tabs.appendChild(b);
  });
  img.onerror = function () { note.textContent = 'This chart is not loading right now. Try again in a few minutes.'; };
  box.appendChild(tabs);
  box.appendChild(link);
  box.appendChild(ctl);
  box.appendChild(note);
  var credit = el('p', 'margin:2px 0 0;font-size:.8em;color:#666',
    'Model: WOOF-NAM by Recast (CC BY 4.0), a GPU port of the retired NOAA NAM. Not an official NOAA/NWS forecast. Like the old NAM, it can run wet and warm aloft in winter storms.');
  box.appendChild(credit);
  show('philly');
  fetch(BASE + 'summary.json?t=' + bust).then(function (r) { return r.json(); }).then(function (s) {
    frames = (s.frames || []).slice();
    slider.max = Math.max(0, frames.length - 1);
    if (cur === 'radar') { show('radar'); }
  }).catch(function () {});
})();
