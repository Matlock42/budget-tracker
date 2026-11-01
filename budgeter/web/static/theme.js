(function () {
  var r = document.documentElement;
  try {
    var t = localStorage.getItem('bt-theme'), d = localStorage.getItem('bt-density');
    if (t === 'light' || t === 'dark') r.setAttribute('data-theme', t);
    if (d === 'compact' || d === 'comfortable') r.setAttribute('data-density', d);
  } catch (e) { /* storage unavailable: keep the defaults */ }
})();
