/* Six-week polar vortex text on the Stratosphere page, from charts-data/subs/strat.json.
   Fills <ul data-strat="text"> and <span data-strat="run">. What is already on the page stays if it fails. */
(function () {
  var URL_ = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/subs/strat.json';
  function run() {
    var ul = document.querySelector('[data-strat="text"]'), r = document.querySelector('[data-strat="run"]');
    if (!ul) { return; }
    fetch(URL_ + '?t=' + Math.floor(Date.now() / 1800000)).then(function (x) { return x.json(); }).then(function (d) {
      if (!d.text || !d.text.length) { return; }
      ul.textContent = '';
      d.text.forEach(function (t) {
        var li = document.createElement('li'), b = document.createElement('strong');
        b.textContent = t[0] + ': '; li.appendChild(b); li.appendChild(document.createTextNode(t[1])); ul.appendChild(li);
      });
      if (r && d.run_text) { r.textContent = d.run_text; }
    }).catch(function () {});
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', run); } else { run(); }
})();
