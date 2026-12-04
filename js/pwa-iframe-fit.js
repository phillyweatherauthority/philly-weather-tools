/* Sizes embedded chart iframes (github.io tool pages) to their content height.
   The framed page posts {pwaFrameHeight: n}; we match the sender to its iframe. */
(function () {
  window.addEventListener('message', function (e) {
    var h = e.data ? e.data.pwaFrameHeight : 0;
    if (!h || h < 200 || h > 4000) { return; }
    var fs = document.getElementsByTagName('iframe');
    for (var i = 0; i < fs.length; i++) {
      if (fs[i].contentWindow === e.source) { fs[i].style.height = (h + 4) + 'px'; }
    }
  });
})();
