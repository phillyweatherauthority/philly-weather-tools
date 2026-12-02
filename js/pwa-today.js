/* Today in Philadelphia - homepage block for phillyweatherauthority.com.
   Shows the last good data instantly (saved in this browser), then refreshes
   from the NWS. Falls back to the GitHub data mirror if the NWS is slow. */
(function () {
  var root = document.getElementById('pwa-today');
  if (!root) { return; }
  var NWS = 'https://api.weather.gov';
  var FC = NWS + '/gridpoints/PHI/50,79/forecast';
  var OBS = NWS + '/stations/KPHL/observations/latest';
  var RAW = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/main/data/mirror/';
  var EV = RAW + 'philly_events.json';
  var FC_MIRROR = RAW + 'nws_forecast_philadelphia.json';
  var now = root.querySelector('.pwa-today-now');
  var per = root.querySelector('.pwa-today-periods');
  var evb = root.querySelector('.pwa-today-events');
  var TZ = { timeZone: 'America/New_York' };
  var state = { ps: null, events: null, posts: [] };

  function store(k, v) { try { localStorage.setItem('pwa-today-' + k, JSON.stringify({ t: Date.now(), v: v })); } catch (e) {} }
  function load(k, maxAgeMs) {
    try {
      var o = JSON.parse(localStorage.getItem('pwa-today-' + k));
      if (o && Date.now() - o.t < maxAgeMs) { return o.v; }
    } catch (e) {}
    return null;
  }
  function timeout(p, ms) {
    return new Promise(function (res, rej) {
      var t = setTimeout(function () { rej(new Error('timeout')); }, ms);
      p.then(function (v) { clearTimeout(t); res(v); }, function (e) { clearTimeout(t); rej(e); });
    });
  }
  function getJSON(u, ms) {
    return timeout(fetch(u, { headers: { Accept: 'application/geo+json' } }).then(function (r) {
      if (!r.ok) { throw new Error(r.status); }
      return r.json();
    }), ms || 6000);
  }
  function getMirrorJSON(u) {
    // mirror files start with "# ..." header lines before the JSON body
    return timeout(fetch(u).then(function (r) { return r.text(); }).then(function (t) {
      return JSON.parse(t.split('\n').filter(function (l) { return l.charAt(0) !== '#'; }).join('\n'));
    }), 8000);
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function f(c) { return c == null ? null : Math.round(c * 9 / 5 + 32); }
  function mph(k) { return k == null ? null : Math.round(k * 0.621371); }
  function day(d) { return d.toLocaleDateString('en-US', Object.assign({ weekday: 'short', month: 'short', day: 'numeric' }, TZ)); }
  function tm(d) { return d.toLocaleTimeString('en-US', Object.assign({ hour: 'numeric', minute: '2-digit' }, TZ)); }
  function pop(p) {
    var v = p.probabilityOfPrecipitation && p.probabilityOfPrecipitation.value;
    return v ? ', ' + v + '% chance of precip' : '';
  }

  /* ---- right now ---- */
  function drawObs(o) {
    var t = f(o.temperature.value);
    if (t == null) { return false; }
    var fl = o.heatIndex.value != null ? f(o.heatIndex.value) : (o.windChill.value != null ? f(o.windChill.value) : null);
    var w = mph(o.windSpeed.value), g = mph(o.windGust.value);
    var bits = [esc(o.textDescription || '')];
    if (fl != null && fl !== t) { bits.push('feels like ' + fl + '&deg;'); }
    if (w != null) { bits.push(w === 0 ? 'calm' : 'wind ' + w + ' mph' + (g ? ' gusting ' + g : '')); }
    now.querySelector('.pwa-today-big').innerHTML = t + '&deg;';
    now.querySelector('.pwa-today-sub').innerHTML = bits.filter(Boolean).join(', ') +
      '<br><span class="pwa-today-asof">as of ' + tm(new Date(o.timestamp)) + '</span>';
    return true;
  }
  var cachedObs = load('obs', 3 * 3600e3);
  if (cachedObs) { drawObs(cachedObs); }
  getJSON(OBS, 8000).then(function (d) {
    var o = d.properties;
    if (drawObs(o)) {
      store('obs', { temperature: o.temperature, heatIndex: o.heatIndex, windChill: o.windChill, windSpeed: o.windSpeed, windGust: o.windGust, textDescription: o.textDescription, timestamp: o.timestamp });
    } else if (!cachedObs) { throw new Error('no temp'); }
  }).catch(function () {
    if (!cachedObs) { now.querySelector('.pwa-today-sub').textContent = 'Current conditions are not available right now.'; }
  });

  /* ---- forecast ---- */
  function current(ps) {
    var t = Date.now();
    return (ps || []).filter(function (p) { return new Date(p.endTime).getTime() > t; });
  }
  function drawFc(ps) {
    ps = current(ps);
    if (!ps.length) { return false; }
    state.ps = ps;
    per.innerHTML = ps.slice(0, 3).map(function (p) {
      return '<p class="pwa-today-p"><b>' + esc(p.name) + ':</b> ' + esc(p.shortForecast) + ', ' +
        (p.isDaytime ? 'high ' : 'low ') + p.temperature + '&deg;' + esc(pop(p)) + '.</p>';
    }).join('');
    drawEvents();
    return true;
  }
  var cachedFc = load('fc', 12 * 3600e3);
  if (cachedFc) { drawFc(cachedFc); }
  function slim(ps) {
    return ps.slice(0, 14).map(function (p) {
      return { name: p.name, startTime: p.startTime, endTime: p.endTime, isDaytime: p.isDaytime, temperature: p.temperature, shortForecast: p.shortForecast, probabilityOfPrecipitation: p.probabilityOfPrecipitation };
    });
  }
  getJSON(FC, 6000).then(function (d) {
    var ps = slim(d.properties.periods);
    if (drawFc(ps)) { store('fc', ps); }
  }).catch(function () {
    return getMirrorJSON(FC_MIRROR).then(function (d) {
      var ps = slim(d.properties.periods);
      if (drawFc(ps)) { store('fc', ps); } else { throw new Error('stale'); }
    });
  }).catch(function () {
    if (!state.ps) { per.innerHTML = '<p class="pwa-today-sub">The NWS forecast is not available right now.</p>'; }
  });

  /* ---- games and events ---- */
  function drawEvents() {
    if (!state.events) { return; }
    var cut = Date.now() + 14 * 864e5, html = [];
    state.events.forEach(function (e) {
      var s = new Date(e.start_utc);
      if (s.getTime() > cut || s.getTime() < Date.now() - 3 * 3600e3) { return; }
      var p = null;
      (state.ps || []).forEach(function (x) {
        if (!p && new Date(x.startTime) <= s && s < new Date(x.endTime)) { p = x; }
      });
      var wx = p ? ' ' + p.temperature + '&deg;, ' + esc(p.shortForecast) + esc(pop(p)) + '.' :
        (state.ps ? ' Forecast shows here once it is within 7 days.' : '');
      var link = '';
      state.posts.forEach(function (q) {
        if (!link && e.team && q.slug.indexOf(e.team.toLowerCase().split('-')[0]) > -1 &&
            new Date(q.date).getTime() > Date.now() - 5 * 864e5) {
          link = ' <a href="' + esc(q.link) + '">Full game-day forecast</a>';
        }
      });
      html.push('<p class="pwa-today-p"><b>' + esc(e.title) + '</b> - ' + day(s) + (e.time_tbd ? '' : ' ' + tm(s)) +
        ', ' + esc(e.venue) + '.' + wx + link + '</p>');
    });
    if (!html.length) {
      var m = new Date().getMonth();
      html.push('<p class="pwa-today-sub">No outdoor home games or big events in the next two weeks.</p>');
      html.push('<p class="pwa-today-p">' + (m >= 10 || m <= 2 ? '<a href="/snow-day-predictor/">Snow day odds</a> - ' : '') +
        '<a href="/commute-brief/">Commute brief</a></p>');
    }
    evb.innerHTML = html.slice(0, 4).join('');
  }
  var cachedEv = load('ev', 24 * 3600e3);
  if (cachedEv) { state.events = cachedEv; drawEvents(); }
  timeout(fetch(EV).then(function (r) { return r.json(); }), 8000).then(function (d) {
    state.events = d.events || [];
    store('ev', state.events);
    drawEvents();
  }).catch(function () {
    if (!state.events) { state.events = []; drawEvents(); }
  });
  fetch('/wp-json/wp/v2/posts?per_page=10&search=weather%20forecast&_fields=link,slug,date')
    .then(function (r) { return r.ok ? r.json() : []; })
    .then(function (posts) { state.posts = posts || []; drawEvents(); })
    .catch(function () {});
})();
