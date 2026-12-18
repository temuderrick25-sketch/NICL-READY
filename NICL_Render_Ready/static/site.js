/* NICL site scripts: light/dark toggle and the hero background slideshow */
(function () {
  var root = document.documentElement;

  /* ---------- light / dark toggle ---------- */
  var btn = document.getElementById('theme-toggle');
  function current() { return root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light'; }
  function label() {
    if (!btn) return;
    var next = current() === 'dark' ? 'light' : 'dark';
    var text = 'Switch to ' + next + ' mode';
    btn.setAttribute('aria-label', text);
    btn.setAttribute('title', text);
  }
  function apply(t, save) {
    root.setAttribute('data-theme', t);
    if (save) { try { localStorage.setItem('nicl-theme', t); } catch (e) {} }
    label();
  }
  if (btn) btn.addEventListener('click', function () { apply(current() === 'dark' ? 'light' : 'dark', true); });
  label();
  /* follow the device setting live, until the visitor picks a theme themselves */
  if (window.matchMedia) {
    var mq = matchMedia('(prefers-color-scheme: dark)');
    var follow = function (e) {
      var saved = null;
      try { saved = localStorage.getItem('nicl-theme'); } catch (x) {}
      if (!saved) apply(e.matches ? 'dark' : 'light', false);
    };
    if (mq.addEventListener) mq.addEventListener('change', follow);
  }

  /* ---------- hero slideshow ---------- */
  var slides = document.querySelectorAll('.hero-slides .slide');
  var pause = document.getElementById('hero-pause');
  if (slides.length < 2) { if (pause) pause.hidden = true; return; }
  var reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) { if (pause) pause.hidden = true; return; }   /* reduced motion: keep the first photo only */
  var i = 0, timer = null, paused = false;
  function show(n) {
    slides[i].classList.remove('on');
    i = n % slides.length;
    var s = slides[i];
    s.classList.remove('on'); void s.offsetWidth;            /* restart the slow zoom */
    s.classList.add('on');
  }
  function start() { if (!timer && !paused) timer = setInterval(function () { show(i + 1); }, 7000); }
  function stop() { clearInterval(timer); timer = null; }
  if (pause) pause.addEventListener('click', function () {
    paused = !paused;
    pause.classList.toggle('paused', paused);
    var t = paused ? 'Play background slideshow' : 'Pause background slideshow';
    pause.setAttribute('aria-label', t); pause.setAttribute('title', t);
    paused ? stop() : start();
  });
  document.addEventListener('visibilitychange', function () { document.hidden ? stop() : start(); });
  start();
})();
