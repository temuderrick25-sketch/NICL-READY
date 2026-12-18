/* Product photo carousels: dots and arrows appear when a product has more than one photo */
(function () {
  document.querySelectorAll('[data-carousel]').forEach(function (box) {
    var imgs = box.querySelectorAll('img');
    var dotsBox = box.nextElementSibling;
    if (!dotsBox || !dotsBox.hasAttribute('data-dots')) return;
    if (imgs.length < 2) {                      /* one photo: a single dot keeps every card the same height */
      var one = document.createElement('span'); one.className = 'dot-single'; one.setAttribute('aria-hidden', 'true');
      dotsBox.appendChild(one); return;
    }
    var index = 0, dots = [];
    function show(n) {
      index = (n + imgs.length) % imgs.length;
      imgs.forEach(function (img, k) { img.classList.toggle('on', k === index); });
      dots.forEach(function (d, k) { d.setAttribute('aria-current', k === index ? 'true' : 'false'); });
    }
    imgs.forEach(function (img, k) {
      var d = document.createElement('button');
      d.type = 'button';
      d.setAttribute('aria-label', 'Show photo ' + (k + 1) + ' of ' + imgs.length);
      d.addEventListener('click', function () { show(k); });
      dotsBox.appendChild(d); dots.push(d);
    });
    [['prev', '\u2039', -1, 'Previous photo'], ['next', '\u203A', 1, 'Next photo']].forEach(function (a) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'arrow ' + a[0]; b.textContent = a[1]; b.setAttribute('aria-label', a[3]);
      b.addEventListener('click', function () { show(index + a[2]); });
      box.appendChild(b);
    });
    show(0);
  });
})();
