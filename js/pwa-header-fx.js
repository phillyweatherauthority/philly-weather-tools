/* Weather-reactive header effects for phillyweatherauthority.com (Tortuga theme).
   Draws a light, see-through animation layer over the header image (#headimg)
   based on the latest NWS observation at Philadelphia International (KPHL):
   sun glare, wind (leaves, or blowing snow in winter), rain, snow, fog, night,
   plus an occasional shimmer across the banner, site name and tagline. Respects prefers-reduced-motion and fails quietly.
   Force a mode with ?fx=sunny|windy|rain|snow|fog|night|clearnight|calm or
   window.pwaHeaderFx.set('snow'). */
(function () {
  var OBS = 'https://api.weather.gov/stations/KPHL/observations/latest';
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var host, img, cvs, ctx, tint, sheen, W = 0, H = 0, dpr = 1;
  var mode = 'calm', parts = [], raf = 0, visible = true, last = 0, info = null, strength = 1;

  function rnd(a, b) { return a + Math.random() * (b - a); }
  function month() { return new Date().getMonth() + 1; }
  function winter() { var m = month(); return m === 12 || m <= 3; }

  function setup() {
    img = document.querySelector('#headimg img');
    if (!img) { return false; }
    host = img.parentNode;
    var cs = getComputedStyle(host);
    if (cs.position === 'static') { host.style.position = 'relative'; }
    host.style.display = host.style.display || 'block';
    host.style.overflow = 'hidden';
    cvs = document.createElement('canvas');
    cvs.setAttribute('aria-hidden', 'true');
    cvs.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;z-index:2';
    tint = document.createElement('div');
    tint.setAttribute('aria-hidden', 'true');
    tint.style.cssText = 'position:absolute;inset:0;pointer-events:none;z-index:1;transition:background 1.2s ease,opacity 1.2s ease;opacity:0';
    sheen = document.createElement('div');
    sheen.setAttribute('aria-hidden', 'true');
    sheen.style.cssText = 'position:absolute;top:0;bottom:0;left:-40%;width:35%;pointer-events:none;z-index:3;opacity:0;' +
      'background:linear-gradient(100deg,rgba(255,255,255,0) 0%,rgba(255,255,255,.28) 45%,rgba(255,255,255,.45) 50%,rgba(255,255,255,.28) 55%,rgba(255,255,255,0) 100%);' +
      'mix-blend-mode:screen;transform:skewX(-12deg)';
    host.appendChild(tint); host.appendChild(cvs); host.appendChild(sheen);
    ctx = cvs.getContext('2d');
    resize();
    window.addEventListener('resize', resize);
    if ('IntersectionObserver' in window) {
      new IntersectionObserver(function (e) { visible = e[0].isIntersecting; if (visible) { loop(); } }).observe(host);
    }
    return true;
  }

  function resize() {
    var r = img.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = Math.max(1, Math.round(r.width)); H = Math.max(1, Math.round(r.height));
    cvs.width = W * dpr; cvs.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    seed();
  }

  /* ---------- particles ---------- */
  var LEAF_FALL = ['#c2410c', '#d97706', '#b45309', '#a16207', '#9a3412', '#ca8a04'];
  var LEAF_WINTER = ['#78350f', '#92400e', '#7c5a3a', '#6b4f2a', '#8a6a45'];
  var LEAF_GREEN = ['#4d7c0f', '#65a30d', '#3f6212', '#84cc16'];
  function leafColors() { var m = month(); return (m === 12 || m <= 3) ? LEAF_WINTER : (m >= 5 && m <= 8) ? LEAF_GREEN : LEAF_FALL; }
  function make(kind, fresh) {
    var p = { kind: kind };
    if (kind === 'leaf') {
      p.x = fresh ? rnd(-W * 0.3, W) : rnd(-80, -20); p.y = rnd(-10, H);
      p.s = rnd(6, 11); p.vx = rnd(2.2, 4.2) * strength; p.vy = rnd(-0.3, 0.6);
      p.a = rnd(0, 6.28); p.va = rnd(-0.12, 0.12); p.w = rnd(0, 6.28); var lc = leafColors(); p.c = lc[(Math.random() * lc.length) | 0];
    } else if (kind === 'gust') {
      p.x = fresh ? rnd(-W, W) : rnd(-W * 0.6, -50); p.y = rnd(0, H); p.l = rnd(60, 160); p.vx = rnd(7, 12) * strength; p.o = rnd(0.12, 0.3);
    } else if (kind === 'rain') {
      p.x = rnd(-40, W + 40); p.y = fresh ? rnd(-H, H) : rnd(-60, -10); p.l = rnd(10, 22); p.vy = rnd(9, 14); p.vx = -2.2; p.o = rnd(0.25, 0.5);
    } else if (kind === 'snow' || kind === 'blow') {
      p.x = kind === 'blow' && !fresh ? rnd(-60, -5) : rnd(-20, W + 20); p.y = fresh ? rnd(-H, H) : rnd(-20, -4);
      p.r = rnd(1, 3.2); p.vy = kind === 'blow' ? rnd(0.4, 1.4) : rnd(0.5, 1.6) * Math.max(0.7, strength);
      p.vx = kind === 'blow' ? rnd(5, 9) * strength : rnd(-0.4, 0.4); p.w = rnd(0, 6.28); p.o = rnd(0.55, 0.95);
    } else if (kind === 'star') {
      p.x = rnd(0, W); p.y = rnd(0, H * 0.35); p.r = rnd(0.5, 1.4); p.w = rnd(0, 6.28); p.vw = rnd(0.01, 0.04);
    } else if (kind === 'flare') {
      p.t = rnd(0, 1); p.r = rnd(6, 22); p.o = rnd(0.04, 0.09); p.c = ['255,240,200', '255,220,170', '200,230,255'][(Math.random() * 3) | 0];
    }
    return p;
  }
  function seed() {
    parts = [];
    var area = W * H / 100000, n, i;
    if (mode === 'windy') {
      var k = 'leaf';
      n = Math.round(16 * area * strength);
      for (i = 0; i < n; i++) { parts.push(make(k, true)); }
      for (i = 0; i < Math.round(8 * area); i++) { parts.push(make('gust', true)); }
    } else if (mode === 'rain') {
      n = Math.round(120 * area * strength); for (i = 0; i < n; i++) { parts.push(make('rain', true)); }
    } else if (mode === 'snow') {
      n = Math.round(110 * area * strength); for (i = 0; i < n; i++) { parts.push(make('snow', true)); }
    } else if (mode === 'clearnight') {
      n = Math.round(40 * area); for (i = 0; i < n; i++) { parts.push(make('star', true)); }
    } else if (mode === 'sunny') {
      for (i = 0; i < 5; i++) { parts.push(make('flare', true)); }
    }
  }

  function draw(t) {
    ctx.clearRect(0, 0, W, H);
    var i, p;
    if (mode === 'sunny') {
      // slow-drifting sun glare from the upper right, with a faint lens-flare streak
      var sx = W * (0.78 + 0.05 * Math.sin(t / 9000)), sy = H * (0.12 + 0.03 * Math.cos(t / 11000));
      var pulse = 0.85 + 0.15 * Math.sin(t / 2500);
      var g = ctx.createRadialGradient(sx, sy, 0, sx, sy, Math.max(W, H) * 0.55);
      g.addColorStop(0, 'rgba(255,247,220,' + (0.55 * pulse) + ')');
      g.addColorStop(0.08, 'rgba(255,236,190,' + (0.32 * pulse) + ')');
      g.addColorStop(0.35, 'rgba(255,220,160,0.08)');
      g.addColorStop(1, 'rgba(255,220,160,0)');
      ctx.globalCompositeOperation = 'screen';
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
      var cx = W / 2, cy = H / 2;
      for (i = 0; i < parts.length; i++) {
        p = parts[i];
        var fx = sx + (cx - sx) * (0.6 + p.t * 1.2), fy = sy + (cy - sy) * (0.6 + p.t * 1.2);
        ctx.beginPath(); ctx.arc(fx, fy, p.r, 0, 6.283);
        ctx.fillStyle = 'rgba(' + p.c + ',' + (p.o * pulse) + ')'; ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
      return;
    }
    for (i = 0; i < parts.length; i++) {
      p = parts[i];
      if (p.kind === 'leaf') {
        p.w += 0.03; p.x += p.vx + Math.sin(p.w) * 0.6; p.y += p.vy + Math.sin(p.w * 1.3) * 0.7; p.a += p.va;
        ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.a); ctx.scale(1, 0.55 + 0.45 * Math.abs(Math.sin(p.w * 2)));
        ctx.fillStyle = p.c; ctx.globalAlpha = 0.9;
        ctx.beginPath(); ctx.moveTo(-p.s, 0); ctx.quadraticCurveTo(0, -p.s * 0.75, p.s, 0); ctx.quadraticCurveTo(0, p.s * 0.75, -p.s, 0); ctx.fill();
        ctx.strokeStyle = 'rgba(60,30,10,.45)'; ctx.lineWidth = 0.8; ctx.beginPath(); ctx.moveTo(-p.s, 0); ctx.lineTo(p.s * 1.25, 0); ctx.stroke();
        ctx.restore();
        if (p.x > W + 30 || p.y > H + 30 || p.y < -40) { parts[i] = make('leaf', false); }
      } else if (p.kind === 'gust') {
        p.x += p.vx;
        var gg = ctx.createLinearGradient(p.x, 0, p.x + p.l, 0);
        gg.addColorStop(0, 'rgba(255,255,255,0)'); gg.addColorStop(0.5, 'rgba(255,255,255,' + p.o + ')'); gg.addColorStop(1, 'rgba(255,255,255,0)');
        ctx.strokeStyle = gg; ctx.lineWidth = 1.2; ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x + p.l, p.y + 2); ctx.stroke();
        if (p.x > W + 20) { parts[i] = make('gust', false); }
      } else if (p.kind === 'rain') {
        p.x += p.vx; p.y += p.vy;
        ctx.strokeStyle = 'rgba(90,110,140,' + p.o + ')'; ctx.lineWidth = 1.1;
        ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x + p.vx * 1.6, p.y + p.l); ctx.stroke();
        if (p.y > H + 10) { parts[i] = make('rain', false); }
      } else if (p.kind === 'snow' || p.kind === 'blow') {
        p.w += 0.02; p.x += p.vx + Math.sin(p.w) * 0.35; p.y += p.vy;
        ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, 6.283); ctx.fillStyle = 'rgba(255,255,255,' + p.o + ')'; ctx.fill();
        ctx.strokeStyle = 'rgba(70,90,120,' + (p.o * 0.45) + ')'; ctx.lineWidth = 0.7; ctx.stroke();
        if (p.y > H + 6 || p.x > W + 20) { parts[i] = make(p.kind, false); }
      } else if (p.kind === 'star') {
        p.w += p.vw; ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, 6.283);
        ctx.fillStyle = 'rgba(255,255,240,' + (0.35 + 0.45 * Math.abs(Math.sin(p.w))) + ')'; ctx.fill();
      }
    }
  }

  function loop(t) {
    cancelAnimationFrame(raf);
    if (!visible || reduce || !parts.length && mode !== 'sunny') { ctx && ctx.clearRect(0, 0, W, H); return; }
    raf = requestAnimationFrame(function step(ts) {
      if (ts - last > 30) { last = ts; draw(ts); }   // ~30 fps is plenty and easy on phones
      raf = requestAnimationFrame(step);
      if (!visible) { cancelAnimationFrame(raf); }
    });
  }

  /* ---------- tint and shimmer ---------- */
  var TINT = {
    night: 'linear-gradient(180deg,rgba(10,20,50,.55),rgba(10,20,50,.35))',
    clearnight: 'linear-gradient(180deg,rgba(8,16,45,.6),rgba(10,20,50,.35))',
    fog: 'linear-gradient(180deg,rgba(225,230,235,.55),rgba(225,230,235,.35))',
    rain: 'linear-gradient(180deg,rgba(60,72,90,.42),rgba(60,72,90,.22))',
    snow: 'linear-gradient(180deg,rgba(120,135,155,.38),rgba(170,182,198,.18))',
    windy: 'none', sunny: 'linear-gradient(180deg,rgba(255,230,170,.10),rgba(255,230,170,0))', calm: 'none'
  };
  function applyTint() {
    var t = TINT[mode] || 'none';
    tint.style.background = t; tint.style.opacity = t === 'none' ? '0' : '1';
  }
  /* Shine that sweeps across the site name and tagline (runs in every mode). */
  var shineEls = [], shineReady = false;
  function setupShine() {
    if (shineReady) { return; }
    shineReady = true;
    var st = document.createElement('style');
    st.textContent = '.pwa-shine{background-image:linear-gradient(105deg,var(--pwa-base) 0%,var(--pwa-base) 41%,#8fcfff 45%,#ffe9a0 50%,#8fcfff 55%,var(--pwa-base) 59%,var(--pwa-base) 100%);' +
      'background-size:300% 100%;background-repeat:no-repeat;background-position:100% 0;-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}';
    document.head.appendChild(st);
    ['.site-title a', '.site-description'].forEach(function (sel) {
      var el = document.querySelector(sel);
      if (el) { shineEls.push(el); }
    });
  }
  function shineText() {
    if (reduce) { return; }
    setupShine();
    shineEls.forEach(function (el, i) {
      setTimeout(function () {
        el.style.setProperty('--pwa-base', getComputedStyle(el).color);
        el.classList.add('pwa-shine');
        if (!el.animate) { el.classList.remove('pwa-shine'); return; }
        var a = el.animate([{ backgroundPosition: '100% 0' }, { backgroundPosition: '0% 0' }], { duration: 1600, easing: 'ease-in-out' });
        a.onfinish = a.oncancel = function () { el.classList.remove('pwa-shine'); };
      }, i * 350);
    });
  }
  function shimmer() {
    shineText();
    if (reduce || !sheen || mode === 'night' || mode === 'clearnight' || mode === 'fog') { return; }
    sheen.style.transition = 'none'; sheen.style.left = '-40%'; sheen.style.opacity = '1';
    void sheen.offsetWidth;
    sheen.style.transition = 'left 1.6s ease-in-out, opacity .4s ease 1.3s';
    sheen.style.left = '110%'; sheen.style.opacity = '0';
  }

  /* ---------- live weather ---------- */
  function fromObs(o) {
    var icon = String(o.icon || ''), desc = String(o.textDescription || '').toLowerCase();
    var night = icon.indexOf('/night/') !== -1;
    var gust = (o.windGust && o.windGust.value) || 0, wind = (o.windSpeed && o.windSpeed.value) || 0; // km/h
    var mph = Math.max(gust, wind) * 0.621;
    var cond = (icon.split('/').pop() || '').split('?')[0].split(',')[0];
    strength = 1;
    if (/snow|blizzard|sleet|fzra/.test(cond) || /snow|sleet|flurr/.test(desc)) { strength = /heavy|blizzard/.test(desc + cond) ? 1.6 : /light/.test(desc) ? 0.7 : 1; return 'snow'; }
    if (/rain|tsra|showers/.test(cond) || /rain|drizzle|thunder/.test(desc)) { strength = /heavy/.test(desc) ? 1.5 : /light|drizzle/.test(desc) ? 0.6 : 1; return 'rain'; }
    if (/fog|haze|smoke|dust/.test(cond) || /fog|mist|haze|smoke/.test(desc)) { return 'fog'; }
    if (mph >= 25 || /^wind_/.test(cond) || /wind|breezy/.test(desc)) { strength = Math.min(1.8, Math.max(0.8, mph / 30)); return night ? 'night' : 'windy'; }
    if (night) { return /skc|few|sct/.test(cond) ? 'clearnight' : 'night'; }
    if (/skc|few|sct/.test(cond)) { return 'sunny'; }
    return 'calm';
  }

  function set(m, s) {
    mode = m; if (s) { strength = s; }
    applyTint(); seed(); loop();
    if (m !== 'calm') { setTimeout(shimmer, 400); } else { setTimeout(shineText, 400); }
    document.dispatchEvent(new CustomEvent('pwa-header-fx', { detail: { mode: mode, strength: strength, obs: info } }));
  }

  function start() {
    if (window.pwaHeaderFx || !setup()) { return; }
    var q = (location.search.match(/[?&]fx=([a-z]+)/) || [])[1];
    window.pwaHeaderFx = { set: set, mode: function () { return mode; }, obs: function () { return info; } };
    if (q) { set(q); } else {
      fetch(OBS, { headers: { Accept: 'application/geo+json' } }).then(function (r) { return r.json(); }).then(function (j) {
        info = j.properties || {}; set(fromObs(info));
      }).catch(function () { set('calm'); });
    }
    setInterval(shimmer, 20000);
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', start); } else { start(); }
})();
