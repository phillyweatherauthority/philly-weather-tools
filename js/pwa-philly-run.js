/* The Philly Run: hour-by-hour player, status line and storm scorecard. Files come from wrf/publish.py and wrf/check.py (run-data branch). */
(function () {
  var box = document.getElementById("pwa-philly-run");
  if (!box || box.dataset.on) return;
  box.dataset.on = "1";
  var base = box.getAttribute("data-src") || "https://raw.githubusercontent.com/phillyweatherauthority/philly-weather-tools/run-data/";
  var score = document.getElementById("pwa-philly-run-score");
  var css = document.createElement("style");
  css.textContent = "#pwa-philly-run{max-width:760px;margin:0 auto 1.5em}" +
    "#pwa-philly-run .pr-status{margin:0 0 .8em}" +
    "#pwa-philly-run .pr-img{display:block;width:100%;height:auto;aspect-ratio:1;border:1px solid #c9d5db;cursor:pointer}" +
    "#pwa-philly-run .pr-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}" +
    "#pwa-philly-run .pr-views{margin:0 0 10px}" +
    "#pwa-philly-run button{font:inherit;font-size:16px;line-height:1.2;padding:10px 14px;min-height:44px;border:1px solid #112f40;border-radius:4px;background:#fff;color:#112f40;cursor:pointer}" +
    "#pwa-philly-run button.pr-main,#pwa-philly-run button[aria-pressed=true]{background:#112f40;color:#fff}" +
    "#pwa-philly-run button.pr-main{min-width:92px}" +
    "#pwa-philly-run button:focus-visible,#pwa-philly-run input:focus-visible{outline:3px solid #e8702a;outline-offset:2px}" +
    "#pwa-philly-run button:disabled{opacity:.5;cursor:default}" +
    "#pwa-philly-run input{width:100%;margin:12px 0 0;accent-color:#e8702a;height:28px}" +
    "#pwa-philly-run .pr-note{font-size:14px;margin:8px 0 0}" +
    "#pwa-philly-run-score table{width:100%;table-layout:auto;border-collapse:collapse;font-size:15px;margin:.4em 0 1.6em}" +
    "#pwa-philly-run-score th,#pwa-philly-run-score td{padding:7px 6px;border:0;border-bottom:1px solid #c9d5db;text-align:right;background:none!important;word-break:normal;overflow-wrap:normal;hyphens:none}" +
    "@media(max-width:480px){#pwa-philly-run-score table{font-size:13.5px}#pwa-philly-run-score th,#pwa-philly-run-score td{padding:7px 3px}}" +
    "#pwa-philly-run-score th:first-child,#pwa-philly-run-score td:first-child{text-align:left}" +
    "#pwa-philly-run-score tr.pr-miss td{font-weight:700;border-bottom:0}" +
    "#pwa-philly-run-score thead,#pwa-philly-run-score tr{background:none!important}" +
    "#pwa-philly-run-score h3{margin:1em 0 .2em}";
  document.head.appendChild(css);

  var bust = Math.floor(Date.now() / 600000);
  function json(f, need) {
    return fetch(base + f + "?t=" + bust).then(function (r) { if (!r.ok) throw 0; return r.json(); }).catch(function (e) { if (need) throw e; return null; });
  }
  function day(x, o) { o.timeZone = "America/New_York"; return new Date(x).toLocaleString("en-US", o); }
  var LONG = { weekday: "long", month: "long", day: "numeric", hour: "numeric" };
  function start(run) { return Date.UTC(+run.slice(0, 4), +run.slice(4, 6) - 1, +run.slice(6, 8), +run.slice(8, 10)); }
  function daysOf(s) {
    var a = new Date(s.days[0] + "T12:00Z"), b = new Date(s.days[1] + "T12:00Z"), u = { timeZone: "UTC", month: "long", day: "numeric" };
    return a.toLocaleDateString("en-US", u) + (a.getUTCMonth() === b.getUTCMonth() ? "-" + b.getUTCDate() : " - " + b.toLocaleDateString("en-US", u)) + ", " + b.getUTCFullYear();
  }

  function status(d, st) {
    var now = Date.now(), live = Date.parse(d.end) > now, first = Date.parse(d.times[0]);
    var ready = st && st.ready ? Date.parse(st.ready) : 0, working = ready && now < ready + 10800000, going = working && !d.of;
    var t = live ? "Current run: " + day(start(d.run), LONG) + " through " + day(d.end, LONG) + "." + (d.of && !working ? " This run stopped early, after " + d.frames + " of " + d.of + " hours." : d.of ? " The model is still working: " + d.frames + " of " + d.of + " hours are in, and more will be added here." : "") :
      "This is a replay of the last run, " + day(first, { month: "long", day: "numeric" }) + " to " + day(d.end, { month: "long", day: "numeric", year: "numeric" }) + ". It is not a forecast for this week.";
    if (going) t = "Snow is possible, so a new run is being worked out now. Its first 24 hours should be here around " + day(ready + 1800000, { weekday: "long", hour: "numeric" }) + ". " + t;
    else if (st && !st.snow && !live) t = "The model is resting. The GFS has less than a quarter inch of snow near Philadelphia for the next two days (checked " + day(st.checked, { weekday: "long", hour: "numeric" }) + "). " + t;
    return { text: t, live: live };
  }

  Promise.all([json("play/play.json", true), json("status.json")]).then(function (a) {
    var d = a[0], s = status(d, a[1]), n = d.frames, view = "r", imgs = { r: [], k: [], s: [] }, cur = 0, timer = null, storm = d.storm;
    box.innerHTML = "<p class='pr-status'></p><div class='pr-row pr-views' role='group' aria-label='Map'><button type='button' data-v='r' aria-pressed='true'>Radar</button>" + (d.kuchera ? "<button type='button' data-v='k' aria-pressed='false'>Snow: Kuchera</button>" : "") + "<button type='button' data-v='s' aria-pressed='false'>Snow: 10 to 1</button></div>" +
      "<img class='pr-img' alt=''><input type='range' min='0' max='" + (n - 1) + "' step='1' aria-label='Forecast hour'><div class='pr-row'>" +
      "<button type='button' class='pr-main'>Play</button><button type='button' class='pr-back' aria-label='Back 1 hour'>&minus; 1 h</button><button type='button' class='pr-fwd' aria-label='Forward 1 hour'>+ 1 h</button>" +
      (d.video ? "<button type='button' class='pr-save'>Save video</button>" : "") + "</div><p class='pr-note' aria-live='polite'></p>";
    var q = function (c) { return box.querySelector(c); }, pic = q(".pr-img"), bar = q("input"), go = q(".pr-main"), note = q(".pr-note"), used = false;
    q(".pr-status").textContent = s.text;
    function say() { note.textContent = "Experimental. One run of one model, not our forecast."; }
    function load(v, i) { if (!imgs[v][i]) { imgs[v][i] = new Image(); imgs[v][i].src = base + "play/" + v + ("00" + i).slice(-3) + ".webp?v=" + d.id; } return imgs[v][i]; }
    function show(i) {
      cur = Math.max(0, Math.min(n - 1, i));
      bar.value = cur;
      var t = day(d.times[cur], LONG), im = load(view, cur), want = view + cur;
      bar.setAttribute("aria-valuetext", t);
      pic.alt = "The Philly Run, " + (view === "r" ? "radar the model expects" : view === "k" ? "snow so far with the Kuchera ratio" : "snow so far at 10 to 1") + ", " + t + ". Experimental" + (s.live ? "." : ", from a past storm.");
      if (im.complete && im.naturalWidth) pic.src = im.src;
      else im.addEventListener("load", function () { if (view + cur === want) pic.src = im.src; }, { once: true });
    }
    function stop() { clearTimeout(timer); timer = null; go.textContent = "Play"; }
    function tick() {
      if (cur >= n - 1) { stop(); return; }
      if (load(view, cur + 1).complete) show(cur + 1);      // wait for a slow connection instead of skipping hours
      timer = setTimeout(tick, 260);
    }
    function play() { if (cur >= n - 1) show(0); for (var i = 0; i < n; i++) load(view, (cur + i) % n); go.textContent = "Pause"; timer = setTimeout(tick, 250); }
    go.onclick = pic.onclick = function () { if (timer) { stop(); return; } if (!used) { used = true; show(0); } play(); };
    function hand(i) { stop(); used = true; show(i); }
    bar.oninput = function () { hand(+bar.value); };
    q(".pr-back").onclick = function () { hand(cur - 1); };
    q(".pr-fwd").onclick = function () { hand(cur + 1); };
    Array.prototype.forEach.call(box.querySelectorAll("[data-v]"), function (b) {
      b.onclick = function () {
        view = b.dataset.v;
        Array.prototype.forEach.call(box.querySelectorAll("[data-v]"), function (x) { x.setAttribute("aria-pressed", x === b); });
        if (timer) for (var i = 0; i < n; i++) load(view, (cur + i) % n);
        show(cur);
      };
    });
    if (d.video) q(".pr-save").onclick = function () {
      var b = this; b.disabled = true; note.textContent = "Getting the video...";
      fetch(base + "play/philly-run.mp4?v=" + d.id).then(function (r) { if (!r.ok) throw 0; return r.blob(); }).then(function (f) {
        var l = document.createElement("a"); l.href = URL.createObjectURL(new Blob([f], { type: "video/mp4" })); l.download = "philly-run-" + d.run + ".mp4";
        document.body.appendChild(l); l.click(); l.remove(); setTimeout(function () { URL.revokeObjectURL(l.href); }, 60000); say();
      }).catch(function () { note.textContent = "The video did not download. Try again in a minute."; }).then(function () { b.disabled = false; });
    };
    say();
    show(storm === null ? 0 : storm);
  }).catch(function () { box.innerHTML = "<p>The Philly Run is not loading right now. Try again in a few minutes.</p>"; });

  if (score) json("storms.json").then(function (list) {
    if (!list || !list.length) { score.innerHTML = "<p>No storms scored yet.</p>"; return; }
    var M = ["Philly Run", "GFS", "HRRR"], h = "";
    if (list.length > 1) {
      h += "<h3>All " + list.length + " storms</h3><table><thead><tr><th scope='col'>Average miss</th>" + M.map(function (m) { return "<th scope='col'>" + m + "</th>"; }).join("") + "</tr></thead><tbody><tr><td>Inches</td>" +
        M.map(function (m) { return "<td>" + (list.reduce(function (t, s) { return t + s.miss[m]; }, 0) / list.length).toFixed(1) + "</td>"; }).join("") + "</tr></tbody></table>";
    }
    list.forEach(function (s) {
      h += "<h3>" + daysOf(s) + "</h3><table><thead><tr><th scope='col'>Inches</th><th scope='col'>Fell</th>" + M.map(function (m) { return "<th scope='col'>" + m + "</th>"; }).join("") + "</tr></thead><tbody>" +
        s.rows.map(function (r) { return "<tr><td>" + r.place + "</td><td><strong>" + r.fell.toFixed(1) + "</strong></td>" + M.map(function (m) { return "<td>" + r[m].toFixed(1) + "</td>"; }).join("") + "</tr>"; }).join("") +
        "<tr class='pr-miss'><td>Average miss</td><td></td>" + M.map(function (m) { return "<td>" + s.miss[m].toFixed(1) + "</td>"; }).join("") + "</tr></tbody></table>";
    });
    score.innerHTML = h;
  });
})();
