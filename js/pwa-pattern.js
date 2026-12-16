/* Pattern-driver charts - phillyweatherauthority.com 10-Day Pattern Outlook page.
   Built several times a day by .github/workflows/pattern-drivers.yml and eamt.yml
   onto the charts-data branch: AIFS-ENS 500 mb anomalies, Pacific jet vs normal,
   EPO/WPO/PNA/NAO plumes, tropical waves, 850 mb cold air, and the EAMT.
   Model guidance (the Philadelphia 15-day ensemble chart) lives on the Models pages;
   the QBO lives on the QBO and Stratosphere pages. */
(function () {
  var box = document.getElementById('pwa-pattern');
  if (!box) { return; }
  var BASE = 'https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/';
  var TABS = [
    { k: 'z500', dir: 'pattern', label: '500 mb pattern', alt: '500 mb height anomalies for days 1-5, 6-10 and 11-15, AIFS ensemble mean' },
    { k: 'indices', dir: 'pattern', label: 'EPO / WPO / PNA / NAO', alt: 'EPO, WPO, PNA and NAO: observed and AIFS ensemble forecasts' },
    { k: 't850', dir: 'pattern', label: 'Cold air', alt: 'Where the cold air goes: 850 mb temperature anomalies over North America' },
    { k: 'jet', dir: 'pattern', label: 'Pacific jet', alt: 'Pacific jet at 250 mb versus normal, AIFS ensemble mean' },
    { k: 'tropics', dir: 'pattern', label: 'Tropics', alt: 'Tropical thunderstorm activity: observed waves and forecast rain anomalies' },
    { k: 'eamt', dir: 'eamt', label: 'Mountain torque', alt: 'East Asian Mountain Torque, observed plus AIFS and GEFS forecasts' }
  ];
  function el(tag, css, txt) { var e = document.createElement(tag); if (css) { e.style.cssText = css; } if (txt) { e.textContent = txt; } return e; }
  var bust = Math.floor(Date.now() / 1800000);
  box.innerHTML = '';
  var tabs = el('div', 'display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px');
  var link = el('a', 'display:block');
  var img = el('img', 'display:block;width:100%;height:auto;border:1px solid #d5dde6;border-radius:6px');
  var note = el('p', 'margin:8px 0 4px;font-size:.9em;color:#444');
  link.target = '_blank'; link.rel = 'noopener';
  link.appendChild(img);
  var btns = {};
  function show(k) {
    var t = null;
    TABS.forEach(function (x) { if (x.k === k) { t = x; } });
    var src = BASE + t.dir + '/' + t.k + '.png?t=' + bust;
    img.src = src; link.href = src; img.alt = t.alt;
    note.textContent = t.alt + '. Updated several times a day; tap the chart to open it full size.';
    TABS.forEach(function (x) {
      var on = x.k === k;
      btns[x.k].style.background = on ? '#111827' : '#fff';
      btns[x.k].style.color = on ? '#fff' : '#111827';
    });
  }
  TABS.forEach(function (t) {
    var b = el('button', 'border:1px solid #c9d1db;border-radius:999px;padding:6px 14px;font-size:14px;cursor:pointer;background:#fff;color:#111827', t.label);
    b.type = 'button';
    b.onclick = function () { show(t.k); };
    btns[t.k] = b;
    tabs.appendChild(b);
  });
  img.onerror = function () { note.textContent = 'This chart is not loading right now. Try again in a few minutes.'; };
  box.appendChild(tabs);
  box.appendChild(link);
  box.appendChild(note);
  show('z500');
})();
