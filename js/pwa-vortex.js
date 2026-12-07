/* Polar vortex charts - phillyweatherauthority.com stratosphere page.
   Built daily by .github/workflows/vortex.yml onto the charts-data branch. */
(function () {
  var box = document.getElementById('pwa-vortex');
  if (!box) { return; }
  var RAW = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/vortex/';
  function fmt(d) { return new Date(d + 'T12:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }); }
  function strength(p) {
    if (p >= 90) { return 'much stronger than normal'; }
    if (p >= 70) { return 'stronger than normal'; }
    if (p > 30) { return 'near normal'; }
    if (p > 10) { return 'weaker than normal'; }
    return 'much weaker than normal';
  }
  function img(src, alt) {
    var a = document.createElement('a'); a.href = src; a.target = '_blank'; a.rel = 'noopener'; a.style.display = 'block';
    var i = new Image(); i.src = src; i.alt = alt;
    i.style.cssText = 'display:block;width:100%;height:auto;border:1px solid #d5dde6;border-radius:6px;margin:0 0 10px';
    a.appendChild(i); return a;
  }
  fetch(RAW + 'summary.json?t=' + Math.floor(Date.now() / 1800000)).then(function (r) { return r.json(); }).then(function (s) {
    var v = '?r=' + encodeURIComponent(s.generated_utc);
    box.innerHTML = '';
    var ul = document.createElement('ul');
    ul.style.cssText = 'margin:0 0 12px;font-size:1em';
    var risk = s.members_reversing === 0 ? 'None of the ' + s.members + ' AIFS ensemble members reverse the winds to easterly in the next 15 days, so a major sudden stratospheric warming is not in sight.'
      : s.members_reversing + ' of ' + s.members + ' AIFS ensemble members reverse the winds to easterly within 15 days, the signature of a major sudden stratospheric warming.';
    ul.innerHTML = '<li><strong>Now (' + fmt(s.now_date) + '):</strong> ' + s.now + ' m/s at 60\u00b0N, 10 mb, ' + strength(s.percentile) +
      ' (average for the date ' + s.normal + ' m/s; stronger than ' + s.percentile + '% of 1980-2010 years).</li>' +
      (s.reversed ? '<li><strong>Recently:</strong> the winds reversed to easterly ' + (s.reversed.first === s.reversed.last ? 'on ' + fmt(s.reversed.first) : 'between ' + fmt(s.reversed.first) + ' and ' + fmt(s.reversed.last)) +
        ' (low of ' + s.reversed.low + ' m/s), a major sudden stratospheric warming. Its effects on the weather below can last for weeks.</li>' : '') +
      '<li><strong>Forecast:</strong> the ensemble mean is ' + s.mean_day15 + ' m/s by day 15. ' + risk + '</li>';
    box.appendChild(ul);
    box.appendChild(img(RAW + 'vortex_u60.png' + v, 'Polar vortex strength: zonal-mean wind at 60 degrees north, 10 mb, observed and AIFS ensemble forecast'));
    box.appendChild(img(RAW + 'vortex_maps.png' + v, '10 mb height maps over the North Pole, now and forecast days 5, 10 and 15'));
    var p = document.createElement('p');
    p.style.cssText = 'font-size:.82em;opacity:.8;margin:0';
    p.textContent = 'Tap a chart to open it full size. Updated several times a day from NOAA GFS analyses and the ECMWF AIFS ensemble run of ' + fmt(s.init) +
      ' 00Z. Contains modified ECMWF data (CC BY 4.0); 1980-2010 climatology from the NCEP/NCAR Reanalysis (NOAA PSL).';
    box.appendChild(p);
  }).catch(function () {
    box.innerHTML = '<p>The polar vortex charts could not load right now. Try again later.</p>';
  });
})();
