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
  // the /storm/ page is "active" whenever its title is not the idle title and it has been updated lately
  var page = fetch('/wp-json/wp/v2/pages?slug=storm&_fields=title,modified_gmt').then(function (r) { return r.ok ? r.json() : []; })
    .then(function (ps) {
      var t = ps && ps[0] && ps[0].title && ps[0].title.rendered;
      // a storm page nobody has updated in 36 hours is over
      if (t && ps[0].modified_gmt && Date.now() - Date.parse(ps[0].modified_gmt + 'Z') > 36 * 3600000) { return null; }
      return t && !/^Philadelphia Storm Updates$/i.test(t.replace(/&#8217;/g, "'")) ? t : null;
    }).catch(function () { return null; });
  Promise.all([alerts, fc, page]).then(function (r) {
    var a = r[0], p = r[1], live = r[2];
    if (live) {
      var b = box.querySelector('.pwa-storm-b'), go = box.querySelector('.pwa-storm-go');
      go.classList.remove('pwa-storm-go');
      var l = document.createElement('a'); l.href = '/storm/'; l.className = 'pwa-storm-go'; l.textContent = 'Live storm updates';
      b.insertBefore(l, b.firstChild);
    }
    if (live && !a.length) {
      var tmp = document.createElement('div'); tmp.innerHTML = live;
      show(tmp.textContent, 'The snow call, school odds and every update in one place, plus hour-by-hour maps on the Philly Model.');
    } else if (a.length) {
      show(a[0] + ' for Philadelphia', 'See where the snow and ice line sets up, hour by hour, and the snow totals for your town on the Philly Model.');
    } else if (p.length) {
      var w = p[0];
      show('Wintry weather in the forecast: ' + w.name, w.shortForecast + '. Track timing, precip type and snow totals for your town on the Philly Model.');
    }
  });
})();
