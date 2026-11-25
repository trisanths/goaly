/* Runs before the first paint (loaded without defer in <head>), so the page never flashes the
   wrong theme. A file rather than an inline script, so the page runs under script-src 'self'. */
(function () {
  var t = null;
  try { t = localStorage.getItem("sop.theme"); } catch (e) { /* storage off */ }
  if (t !== "light" && t !== "dark") t = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.className = t;
})();
