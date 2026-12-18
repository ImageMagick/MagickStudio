/* MagickStudio Help — small enhancements. Pages work fully without JavaScript. */
(function () {
  'use strict';

  var STORAGE_KEY = 'ms-theme';

  function storedTheme() {
    try { return localStorage.getItem(STORAGE_KEY); } catch (e) { return null; }
  }
  function preferredTheme() {
    var s = storedTheme();
    if (s === 'light' || s === 'dark') return s;
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  function applyTheme(theme) {
    document.documentElement.setAttribute('data-bs-theme', theme);
    var btn = document.getElementById('ms-theme-toggle');
    if (btn) {
      var dark = theme === 'dark';
      btn.setAttribute('aria-pressed', dark ? 'true' : 'false');
      btn.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
      btn.setAttribute('title', dark ? 'Light theme' : 'Dark theme');
      btn.querySelector('.icon-sun').classList.toggle('d-none', !dark);
      btn.querySelector('.icon-moon').classList.toggle('d-none', dark);
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    applyTheme(preferredTheme());

    var toggle = document.getElementById('ms-theme-toggle');
    if (toggle) {
      toggle.addEventListener('click', function () {
        var next = document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
        try { localStorage.setItem(STORAGE_KEY, next); } catch (e) { /* storage unavailable */ }
        applyTheme(next);
      });
    }

    /* Reveal controls that only work with JavaScript (e.g. copy buttons). */
    if (navigator.clipboard) {
      document.querySelectorAll('.ms-js-only').forEach(function (el) { el.classList.remove('d-none'); });
    }

    /* ----- Color table: filter + copy ----- */
    var filter = document.getElementById('ms-color-filter');
    var table = document.getElementById('ms-color-table');
    var count = document.getElementById('ms-color-count');
    if (filter && table) {
      var rows = Array.prototype.slice.call(table.tBodies[0].rows);
      var empty = document.getElementById('ms-color-empty');
      var run = function () {
        var q = filter.value.trim().toLowerCase().replace(/\s+/g, '');
        var shown = 0;
        rows.forEach(function (r) {
          var hit = !q || r.getAttribute('data-search').indexOf(q) !== -1;
          r.hidden = !hit;
          if (hit) shown++;
        });
        if (count) count.textContent = shown + ' of ' + rows.length + ' colors';
        if (empty) empty.hidden = shown !== 0;
      };
      filter.addEventListener('input', run);
      run();
    }

    document.addEventListener('click', function (ev) {
      var btn = ev.target.closest('[data-copy]');
      if (!btn) return;
      var text = btn.getAttribute('data-copy');
      var done = function () {
        var old = btn.textContent;
        btn.textContent = 'Copied';
        btn.classList.add('btn-success');
        btn.classList.remove('btn-outline-secondary');
        setTimeout(function () {
          btn.textContent = old;
          btn.classList.remove('btn-success');
          btn.classList.add('btn-outline-secondary');
        }, 1200);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      }
    });
  });
})();
