/* Week-by-week Philadelphia outlook text on the Long Range page, from charts-data/subs/summary.json.
   Fills <ul data-subs="weeks"> and <span data-subs="run">. What is already on the page stays if it fails. */
(function () {
  var URL_ = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/subs/summary.json';
  function run() {
    var ul = document.querySelector('[data-subs="weeks"]'), r = document.querySelector('[data-subs="run"]');
    if (!ul) { return; }
    fetch(URL_ + '?t=' + Math.floor(Date.now() / 1800000)).then(function (x) { return x.json(); }).then(function (d) {
      if (!d.weeks || !d.weeks.length) { return; }
      ul.textContent = '';
      d.weeks.forEach(function (w) {
        var li = document.createElement('li'), b = document.createElement('strong');
        b.textContent = w.dates + ': '; li.appendChild(b); li.appendChild(document.createTextNode(w.text)); ul.appendChild(li);
      });
      if (r && d.run_text) { r.textContent = d.run_text; }
    }).catch(function () {});
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', run); } else { run(); }
})();
