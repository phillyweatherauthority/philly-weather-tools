/* Fills the live El Nino numbers and NOAA's latest synopsis on the ENSO pages from
   charts-data/enso/summary.json. The text already on the page stays if the file does not load. */
(function () {
  var URL_ = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/enso/summary.json';
  function day(s) { var p = s.split('-'); return new Date(+p[0], p[1] - 1, +p[2]).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' }); }
  function sg(v) { return (v > 0 ? '+' : v < 0 ? '-' : '') + Math.abs(v).toFixed(1); }
  function run() {
    var els = document.querySelectorAll('[data-enso]');
    if (!els.length) { return; }
    fetch(URL_ + '?t=' + Math.floor(Date.now() / 1800000)).then(function (r) { return r.json(); }).then(function (d) {
      var w = d.weekly || {}, c = d.cpc, v = {};
      if (w.week) {
        v.week = day(w.week); v.n34 = sg(w['3.4']); v.n3 = sg(w['3']); v.n12 = sg(w['1+2']); v.n4 = sg(w['4']);
      }
      if (c && c.synopsis) {
        var m = c.issued.split(' ');                                  // "10 December 2026"
        v.issued = m.length === 3 ? m[1] + ' ' + m[0] + ', ' + m[2] : c.issued; v.status = c.status; v.synopsis = c.synopsis;
      }
      Array.prototype.forEach.call(els, function (e) { var k = e.getAttribute('data-enso'); if (v[k]) { e.textContent = v[k]; } });
    }).catch(function () {});
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', run); } else { run(); }
})();
