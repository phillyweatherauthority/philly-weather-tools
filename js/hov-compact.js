/* Compact, phone-friendly layout for the AAM latitude Hovmöller pages
   (aam_hovmoller.html, aam_tendency_hovmoller.html).
   pwaCompact(id, traces, layout, mode) returns [traces, layout, config] for Plotly.newPlot:
   - one shared date axis (labels only under the bottom panel, flat, larger)
   - no Plotly colorbar (the page legend already shows the scale)
   - unlabeled, thinner, half-as-many contours over the shading
   - bigger tick fonts, tighter margins, watermark as a small corner label
   It also tells the parent page how tall it is so the iframe fits exactly. */
(function () {
  function narrowFor(id) {
    var el = document.getElementById(id);
    return (el ? el.clientWidth : window.innerWidth) < 560;
  }

  window.pwaCompact = function (id, traces, layout, mode) {
    var narrow = narrowFor(id);
    traces.forEach(function (t) {
      if (t.type === 'heatmap') { t.showscale = false; }
      // short series default to lines+markers in Plotly, which drew stray dots on the forecast band
      if (t.type === 'scatter' && !t.mode) { t.mode = 'lines'; }
      if (t.type === 'contour' && t.contours && t.contours.coloring === 'none') {
        if (mode === 'both') {
          t.contours.showlabels = false;
          t.contours.size = (t.contours.size || 0.5) * 2;
          t.line = Object.assign({}, t.line, { width: 0.7, color: 'rgba(17,24,39,0.55)' });
        } else {
          t.contours.labelfont = Object.assign({}, t.contours.labelfont, { size: 11 });
        }
      }
    });

    var x = {
      type: 'date', tickformat: '%b %-d', tickangle: 0, nticks: narrow ? 5 : 9,
      tickfont: { size: 12 }, showgrid: true, gridcolor: 'rgba(180,180,180,0.18)', zeroline: false
    };
    layout.xaxis = Object.assign({}, x, { matches: 'x2', showticklabels: false });
    layout.xaxis2 = Object.assign({}, x);

    layout.yaxis = Object.assign({}, layout.yaxis, { title: null, domain: [0.33, 1], tickfont: { size: 12 } });
    layout.yaxis2 = Object.assign({}, layout.yaxis2, {
      title: { text: layout.yaxis2 && layout.yaxis2.title ? (layout.yaxis2.title.text || layout.yaxis2.title) : '', font: { size: 11 }, standoff: 2 },
      domain: [0, 0.27], tickfont: { size: 11 }, nticks: 4
    });

    var keep = (layout.annotations || []).filter(function (a) { return a.xref !== 'paper' || a.y < 0.5; });
    keep.forEach(function (a) {
      if (a.xref === 'paper') {
        a.y = 0.27; a.font = { size: 11, color: '#4b5563' }; a.bgcolor = 'rgba(255,255,255,0.8)';
      } else {
        a.font = Object.assign({}, a.font, { size: 11 });
      }
    });
    keep.push({
      text: '© PhillyWeatherAuthority', xref: 'paper', yref: 'paper', x: 1, y: 0.27,
      xanchor: 'right', yanchor: 'top', showarrow: false, font: { size: 10, color: '#9ca3af' }
    });
    layout.annotations = keep;
    layout.margin = { l: 40, r: 8, t: 12, b: 26 };
    layout.font = { family: 'system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif', color: '#111827' };
    setTimeout(report, 50);
    return [traces, layout, { responsive: true, displayModeBar: false }];
  };

  function report() {
    if (window.parent === window) { return; }
    // measure the content, not the document: the document is at least as tall as the iframe,
    // which would make the frame grow every time it is resized
    var w = document.querySelector('.wrap');
    var h = Math.ceil((w ? w.getBoundingClientRect().bottom + window.scrollY : document.body.scrollHeight) + 8);
    window.parent.postMessage({ pwaFrameHeight: h }, '*');
  }
  window.addEventListener('load', report);
  window.addEventListener('resize', function () { setTimeout(report, 150); });
})();
