/* Controls for the hidden header-effects test page. */
(function () {
  var box = document.getElementById('pwa-fx-test');
  if (!box) { return; }
  var MODES = [['auto', 'Live weather'], ['sunny', 'Sunny'], ['windy', 'Windy'], ['rain', 'Rain'], ['snow', 'Snow'],
    ['fog', 'Fog'], ['night', 'Night (cloudy)'], ['clearnight', 'Night (clear)'], ['calm', 'Calm / cloudy']];
  var status = document.createElement('p');
  status.style.cssText = 'margin:8px 0 0;font-size:.95em';
  var row = document.createElement('div');
  row.style.cssText = 'display:flex;flex-wrap:wrap;gap:8px';
  function btn(m, label) {
    var b = document.createElement('button');
    b.type = 'button'; b.textContent = label;
    b.style.cssText = 'border:1px solid #c9d1db;border-radius:999px;padding:7px 14px;font-size:14px;cursor:pointer;background:#fff;color:#111827';
    b.addEventListener('click', function () {
      if (m === 'auto') { location.href = location.pathname; return; }
      if (window.pwaHeaderFx) { window.pwaHeaderFx.set(m); window.scrollTo({ top: 0, behavior: 'smooth' }); }
    });
    row.appendChild(b);
  }
  MODES.forEach(function (x) { btn(x[0], x[1]); });
  box.appendChild(row); box.appendChild(status);
  document.addEventListener('pwa-header-fx', function (e) {
    var d = e.detail, o = d.obs, txt = 'Showing: ' + d.mode;
    if (o) {
      var t = o.temperature ? Math.round(o.temperature.value * 9 / 5 + 32) + '°F' : '';
      var g = o.windGust ? o.windGust.value : null, w = o.windSpeed ? o.windSpeed.value : null;
      txt += '. Live at PHL: ' + (o.textDescription || 'n/a') + (t ? ', ' + t : '') +
        (w !== null ? ', wind ' + Math.round(w * 0.621) + ' mph' : '') + (g ? ', gusts ' + Math.round(g * 0.621) + ' mph' : '') + '.';
    }
    status.textContent = txt;
  });
})();
