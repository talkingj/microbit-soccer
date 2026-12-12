// Code language switch, phone menu and copy buttons. The pages work without it.
(function () {
  var KEY = 'rcja-lang';
  var LANGS = ['blocks', 'js', 'py'];
  var root = document.documentElement;

  function store(v) { try { localStorage.setItem(KEY, v); } catch (e) {} }
  function stored() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }

  function setLang(lang, save) {
    if (LANGS.indexOf(lang) < 0) lang = 'blocks';
    LANGS.forEach(function (l) { root.classList.toggle('lang-' + l, l === lang); });
    document.querySelectorAll('.switch button').forEach(function (b) {
      b.setAttribute('aria-pressed', b.dataset.lang === lang ? 'true' : 'false');
    });
    if (save) store(lang);
  }

  var q = (location.search.match(/[?&]lang=(blocks|js|py)\b/) || [])[1];
  setLang(q || stored() || 'blocks', !!q);
  document.querySelectorAll('.switch').forEach(function (s) {
    s.hidden = false;
    s.addEventListener('click', function (ev) {
      var b = ev.target.closest('button');
      if (b) setLang(b.dataset.lang, true);
    });
  });

  var menu = document.querySelector('.menu');
  if (menu) menu.addEventListener('click', function () {
    var open = root.classList.toggle('nav-open');
    menu.setAttribute('aria-expanded', open ? 'true' : 'false');
  });

  if (navigator.clipboard) document.querySelectorAll('.code').forEach(function (c) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'copy';
    b.textContent = 'Copy';
    b.addEventListener('click', function () {
      navigator.clipboard.writeText(c.querySelector('pre').textContent).then(function () {
        b.textContent = 'Copied';
        setTimeout(function () { b.textContent = 'Copy'; }, 1500);
      });
    });
    c.appendChild(b);
  });
})();
