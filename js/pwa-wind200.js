/* 200 mb wind anomaly maps - phillyweatherauthority.com AAM/GWO page.
   Built by .github/workflows/wind200.yml onto the charts-data branch:
   past 5 days (GFS) and AIFS ensemble days 1-5 and 6-10, switched with tabs. */
(function () {
  var box = document.getElementById('pwa-wind200');
  if (!box) { return; }
  var RAW = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/wind200/';
  var ORDER = ['obs', 'd1_5', 'd6_10'];
  function el(tag, css, txt) { var e = document.createElement(tag); if (css) { e.style.cssText = css; } if (txt) { e.textContent = txt; } return e; }
  function line(m) {
    if (!m) { return ''; }
    var dir = m.net > 0 ? 'adding to' : 'taking away from';
    return m.label + ' (' + m.span + '): net ' + (m.net > 0 ? '+' : '') + m.net + ' m/s at 200 mb, ' + dir + ' global AAM.';
  }
  fetch(RAW + 'summary.json?t=' + Math.floor(Date.now() / 1800000)).then(function (r) { return r.json(); }).then(function (s) {
    box.innerHTML = '';
    var tabs = el('div', 'display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px');
    var link = el('a', 'display:block');
    var img = el('img', 'display:block;width:100%;height:auto;border:1px solid #d5dde6;border-radius:6px');
    var note = el('p', 'margin:8px 0 4px;font-size:.95em');
    link.target = '_blank'; link.rel = 'noopener';
    link.appendChild(img);
    var btns = {};
    function show(k) {
      var m = s.maps[k];
      var src = RAW + k + '.png?r=' + encodeURIComponent(s.generated_utc);
      img.src = src; link.href = src;
      img.alt = '200 mb wind anomaly map, ' + m.label + ', ' + m.span;
      note.textContent = line(m);
      ORDER.forEach(function (o) {
        if (!btns[o]) { return; }
        var on = o === k;
        btns[o].style.background = on ? '#111827' : '#fff';
        btns[o].style.color = on ? '#fff' : '#111827';
      });
    }
    ORDER.forEach(function (k) {
      if (!s.maps[k]) { return; }
      var b = el('button', 'border:1px solid #c9d1db;border-radius:999px;padding:6px 14px;font-size:14px;cursor:pointer', s.maps[k].label);
      b.type = 'button';
      b.addEventListener('click', function () { show(k); });
      btns[k] = b; tabs.appendChild(b);
    });
    box.appendChild(tabs);
    box.appendChild(link);
    box.appendChild(note);
    box.appendChild(el('p', 'font-size:.82em;opacity:.8;margin:0',
      'Tap the map to open it full size. Updated daily: observed from NOAA GFS analyses through ' + s.obs_end +
      ', forecasts from the ECMWF AIFS ensemble run of ' + s.init + ' 00Z. Contains modified ECMWF data (CC BY 4.0); climatology from ERA5 (Copernicus).'));
    show('obs');
  }).catch(function () {
    box.innerHTML = '<p>The 200 mb wind maps could not load right now. Try again later.</p>';
  });
})();
