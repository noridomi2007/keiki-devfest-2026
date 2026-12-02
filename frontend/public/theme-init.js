(function () {
  try {
    var theme = JSON.parse(localStorage.getItem('keiki_theme') || '"light"');
    if (theme === 'dark') document.documentElement.classList.add('dark');
    var large = JSON.parse(localStorage.getItem('keiki_large_text') || 'false');
    if (large === true) document.documentElement.classList.add('large-text-mode');
  } catch (_) {}
})();
