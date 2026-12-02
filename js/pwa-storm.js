/* Winter storm spotlight - phillyweatherauthority.com homepage.
   Hidden normally. Appears when the NWS has a winter alert for Philadelphia
   or snow, sleet or freezing rain appears in the next 3 days of the forecast,
   and points visitors to the Philly Model and the Snow Day Predictor. */
(function () {
  var box = document.getElementById('pwa-storm');
  if (!box) { return; }
  var WINTER = /winter|snow|blizzard|ice storm|freezing rain|freezing drizzle|sleet/i;
  var PRECIP = /snow|sleet|freezing rain|freezing drizzle|wintry|ice pellets|flurr/i;
  function get(u) {
    return Promise.race([
      fetch(u, { headers: { Accept: 'application/geo+json' } }).then(function (r) { if (!r.ok) { throw new Error(r.status); } return r.json(); }),
      new Promise(function (res, rej) { setTimeout(function () { rej(new Error('timeout')); }, 8000); })
    ]);
  }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function show(head, sub) {
    box.querySelector('.pwa-storm-h').innerHTML = esc(head);
    box.querySelector('.pwa-storm-s').innerHTML = esc(sub);
    box.hidden = false;
  }
  var alerts = get('https://api.weather.gov/alerts/active?zone=PAZ071').then(function (d) {
    return (d.features || []).map(function (f) { return f.properties.event; }).filter(function (e) { return WINTER.test(e); });
  }).catch(function () { return []; });
  var fc = get('https://api.weather.gov/gridpoints/PHI/50,79/forecast').then(function (d) {
    return (d.properties.periods || []).slice(0, 6).filter(function (p) { return PRECIP.test(p.shortForecast + ' ' + p.detailedForecast); });
  }).catch(function () { return []; });
  Promise.all([alerts, fc]).then(function (r) {
    var a = r[0], p = r[1];
    if (a.length) {
      show(a[0] + ' for Philadelphia', 'See where the snow and ice line sets up, hour by hour, and the snow totals for your town on the Philly Model.');
    } else if (p.length) {
      var w = p[0];
      show('Wintry weather in the forecast: ' + w.name, w.shortForecast + '. Track timing, precip type and snow totals for your town on the Philly Model.');
    }
  });
})();
