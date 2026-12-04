/* GWO forecast chart - phillyweatherauthority.com
   Loads the daily chart built by .github/workflows/gwo-forecast.yml (charts-data
   branch) with a one-line read-out of where the GWO is and where the ensembles
   take it. Inserted by script so the site's image cache never serves an old day. */
(function () {
  var box = document.getElementById('pwa-gwo');
  if (!box) { return; }
  var RAW = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/gwo/';
  function esc(s) { return String(s).replace(/[<>"]/g, function (c) { return { '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function fmt(d) { return new Date(d + 'T12:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }); }
  function line(lbl, p) {
    if (!p) { return ''; }
    return '<li><strong>' + esc(lbl) + ' (' + fmt(p.date) + '):</strong> ' + esc(p.stage) +
      '. AAM ' + (p.M > 0 ? '+' : '') + p.M + 'σ, tendency ' + (p.dMdt > 0 ? '+' : '') + p.dMdt + 'σ.</li>';
  }
  fetch(RAW + 'gwo_summary.json?t=' + Math.floor(Date.now() / 1800000)).then(function (r) { return r.json(); }).then(function (s) {
    var img = new Image();
    img.alt = 'Global Wind Oscillation phase-space forecast from the ECMWF AIFS ensemble and the GEFS mean, initialized ' + s.init;
    img.src = RAW + 'gwo_forecast.png?r=' + encodeURIComponent(s.generated_utc);
    img.style.cssText = 'display:block;width:100%;max-width:760px;height:auto;margin:0 auto;border:1px solid #d5dde6;border-radius:6px';
    box.innerHTML = '';
    box.appendChild(img);
    var ul = document.createElement('ul');
    ul.style.cssText = 'margin:10px 0 4px;font-size:.95em';
    ul.innerHTML = line('Observed now', s.observed_latest) + line('AIFS ensemble mean, day 15', s.aifs_mean_day15) + line('GEFS mean, day 15', s.gefs_mean_end);
    box.appendChild(ul);
    var p = document.createElement('p');
    p.style.cssText = 'font-size:.82em;opacity:.8;margin:0';
    p.textContent = 'Updated daily from the ' + s.init + ' 00Z runs (' + s.aifs_members + ' AIFS-ENS members). Contains modified ECMWF data (CC BY 4.0); NOAA GEFS, GFS and ERA5 (Copernicus).';
    box.appendChild(p);
  }).catch(function () {
    box.innerHTML = '<p>The GWO forecast chart could not load right now. Try again later.</p>';
  });
})();
