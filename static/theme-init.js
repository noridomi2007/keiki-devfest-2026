(function () {
  try {
    var stored = localStorage.getItem('keiki_theme');
    var theme = stored ? JSON.parse(stored) : null;
    if (theme !== 'dark' && theme !== 'light') {
      theme =
        window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light';
    }
    if (theme === 'dark') {
      document.documentElement.classList.add('dark');
      var meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute('content', '#12192B');
    }
    var large = JSON.parse(localStorage.getItem('keiki_large_text') || 'false');
    if (large === true) document.documentElement.classList.add('large-text-mode');
  } catch (_) {}
})();
