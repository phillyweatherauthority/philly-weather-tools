/* Live chart embed for phillyweatherauthority.com.
   Usage: <div class="pwa-chart" data-chart="pattern/jet" data-alt="..."></div>
   Charts are rebuilt several times a day on the charts-data branch. */
(function () {
  var BASE = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/';
  var bust = Math.floor(Date.now() / 1800000);
  // The PWA Blend can include Google WeatherNext data, whose terms exclude these countries.
  // Goes by the device's time zone, so nothing about the visitor is looked up or sent.
  var EXCLUDED = /^(Japan|ROK|Cuba|Iran|Asia\/(Tokyo|Seoul|Pyongyang|Tehran|Jakarta|Pontianak|Makassar|Ujung_Pandang|Jayapura)|America\/Havana|Europe\/Simferopol)$/;
  function excluded() {
    try { return EXCLUDED.test(Intl.DateTimeFormat().resolvedOptions().timeZone || ''); } catch (e) { return false; }
  }
  function run() {
    var boxes = document.querySelectorAll('.pwa-chart[data-chart]');
    Array.prototype.forEach.call(boxes, function (box) {
      if (box.getAttribute('data-done')) { return; }
      box.setAttribute('data-done', '1');
      if (/^blend\//.test(box.getAttribute('data-chart')) && excluded()) {
        box.textContent = 'This chart is not available in your country.';
        return;
      }
      var src = BASE + box.getAttribute('data-chart') + '.png?t=' + bust;
      var a = document.createElement('a');
      a.href = src; a.target = '_blank'; a.rel = 'noopener'; a.style.display = 'block';
      var img = document.createElement('img');
      img.src = src; img.alt = box.getAttribute('data-alt') || 'Live weather chart';
      img.loading = 'lazy';
      img.style.cssText = 'display:block;width:100%;height:auto;border:1px solid #d5dde6;border-radius:6px';
      var note = document.createElement('p');
      note.style.cssText = 'margin:6px 0 0;font-size:.85em;color:#555';
      note.textContent = (box.getAttribute('data-note') || 'Updated several times a day.') + ' Tap the chart to open it full size.';
      img.onerror = function () { note.textContent = 'This chart is not loading right now. Try again in a few minutes.'; };
      a.appendChild(img);
      box.innerHTML = '';
      box.appendChild(a);
      box.appendChild(note);
    });
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', run); } else { run(); }
})();
