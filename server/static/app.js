document.addEventListener("click", function (ev) {
  var b = ev.target.closest("[data-copy]");
  if (!b) return;
  var t = document.getElementById(b.getAttribute("data-copy"));
  if (!t) return;
  var done = function () { b.textContent = "Скопировано"; };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(t.value).then(done, function () { t.select(); });
  } else {
    t.select();
    if (document.execCommand("copy")) done();
  }
});
