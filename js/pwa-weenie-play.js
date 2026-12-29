/* Plays the Weenie Model's winning member. Frames and play.json come from scripts/weenie_play.py (charts-data branch).
   From April through October the winner is the hottest member (mode "heat"), otherwise the snowiest. Page text marked
   data-weenie="heat" (with the hidden attribute) or data-weenie="snow" is swapped to match. */
(function () {
  var box = document.getElementById("pwa-weenie-play");
  if (!box || box.dataset.on) return;
  box.dataset.on = "1";
  var base = box.getAttribute("data-src") || "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/charts-data/weenie/play/";
  var css = document.createElement("style");
  css.textContent = "#pwa-weenie-play{max-width:760px;margin:0 auto 1.5em}" +
    "#pwa-weenie-play .wp-img{display:block;width:100%;height:auto;aspect-ratio:1;border:1px solid #c9d5db;cursor:pointer}" +
    "#pwa-weenie-play .wp-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}" +
    "#pwa-weenie-play button{font:inherit;font-size:16px;line-height:1.2;padding:10px 14px;min-height:44px;border:1px solid #112f40;border-radius:4px;background:#fff;color:#112f40;cursor:pointer}" +
    "#pwa-weenie-play button.wp-main{background:#112f40;color:#fff;min-width:92px}" +
    "#pwa-weenie-play button:focus-visible,#pwa-weenie-play input:focus-visible{outline:3px solid #e8702a;outline-offset:2px}" +
    "#pwa-weenie-play button:disabled{opacity:.5;cursor:default}" +
    "#pwa-weenie-play input{flex:1 1 100%;width:100%;margin:4px 0;accent-color:#e8702a;height:28px}" +
    "#pwa-weenie-play .wp-note{font-size:14px;margin:8px 0 0}";
  document.head.appendChild(css);

  // from summary.json, so the words still match the map if the playback is missing
  fetch(base + "../summary.json?t=" + Math.floor(Date.now() / 600000)).then(function (r) { return r.json(); }).then(function (s) {
    document.querySelectorAll("[data-weenie]").forEach(function (e) { e.hidden = (e.getAttribute("data-weenie") === "heat") !== (s.mode === "heat"); });
  }).catch(function () {});
  fetch(base + "play.json?t=" + Math.floor(Date.now() / 600000)).then(function (r) { if (!r.ok) throw 0; return r.json(); }).then(function (d) {
    var n = d.frames, imgs = [], cur, timer = null, src = function (i) { return base + "f" + ("00" + i).slice(-3) + ".webp?v=" + d.id; };
    var heat = d.mode === "heat";
    var storm = d.storm === null || d.storm === undefined ? null : d.storm;
    box.innerHTML = "<img class='wp-img' alt=''><input type='range' min='0' max='" + (n - 1) + "' step='1' aria-label='Forecast time'><div class='wp-row'>" +
      "<button type='button' class='wp-main'>Play</button><button type='button' class='wp-back' aria-label='Back 6 hours'>&minus; 6 h</button><button type='button' class='wp-fwd' aria-label='Forward 6 hours'>+ 6 h</button>" +
      (storm === null ? "" : "<button type='button' class='wp-storm'>Skip to the " + (heat ? "peak" : "storm") + "</button>") + (d.video ? "<button type='button' class='wp-save'>Save video</button>" : "") +
      "</div><p class='wp-note' aria-live='polite'></p>";
    var q = function (c) { return box.querySelector(c); }, view = q(".wp-img"), bar = q("input"), go = q(".wp-main"), note = q(".wp-note");
    var say = function () { note.textContent = "Updated twice a day. One extreme member, not a forecast."; };
    function show(i) {
      cur = Math.max(0, Math.min(n - 1, i));
      bar.value = cur;
      var t = new Date(d.times[cur]).toLocaleString("en-US", { timeZone: "America/New_York", weekday: "long", month: "long", day: "numeric", hour: "numeric" });
      bar.setAttribute("aria-valuetext", t);
      view.alt = d.member + (heat ? ", the hottest member for Philadelphia: temperature map for " : ", the snowiest member for Philadelphia: storm map for ") + t + ". Not a forecast.";
      var im = load(cur);
      if (im.complete && im.naturalWidth) view.src = im.src;
      else { var want = cur; im.addEventListener("load", function () { if (cur === want) view.src = im.src; }, { once: true }); }
    }
    function load(i) { if (!imgs[i]) { imgs[i] = new Image(); imgs[i].src = src(i); } return imgs[i]; }
    function ahead(from) { for (var i = 0; i < n; i++) load((from + i) % n); }
    function stop() { clearTimeout(timer); timer = null; go.textContent = "Play"; }
    function tick() {
      if (cur >= n - 1) { stop(); return; }
      var nx = load(cur + 1);
      if (nx.complete) show(cur + 1);                       // wait for a slow connection instead of skipping frames
      timer = setTimeout(tick, storm !== null && Math.abs(cur - storm) <= 4 ? 420 : 210);
    }
    function start() { if (cur >= n - 1) show(0); ahead(cur); go.textContent = "Pause"; timer = setTimeout(tick, 250); }
    go.onclick = view.onclick = function () {
      if (timer) { stop(); return; }
      if (!go.dataset.used) { go.dataset.used = "1"; if (!bar.dataset.used) show(0); }
      start();
    };
    bar.oninput = function () { stop(); bar.dataset.used = "1"; show(+bar.value); };
    q(".wp-back").onclick = function () { stop(); bar.dataset.used = "1"; show(cur - 1); };
    q(".wp-fwd").onclick = function () { stop(); bar.dataset.used = "1"; show(cur + 1); };
    if (storm !== null) q(".wp-storm").onclick = function () { stop(); bar.dataset.used = "1"; show(storm - 7); start(); };
    if (d.video) q(".wp-save").onclick = function () {
      var b = this; b.disabled = true; note.textContent = "Getting the video...";
      fetch(base + "weenie.mp4?v=" + d.id).then(function (r) { if (!r.ok) throw 0; return r.blob(); }).then(function (f) {
        var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([f], { type: "video/mp4" })); a.download = "weenie-model-" + d.id.slice(0, 10) + ".mp4";
        document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 60000); say();
      }).catch(function () { note.textContent = "The video did not download. Try again in a minute."; }).then(function () { b.disabled = false; });
    };
    say();
    show(storm === null ? 0 : storm);
  }).catch(function () { box.innerHTML = "<p>The playback is not available right now. The map below still shows the winning run.</p>"; });
})();
