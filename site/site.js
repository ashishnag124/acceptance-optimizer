// acceptance-optimizer site: copy buttons. No dependencies, no network.
// Markup: <div class="cmd"><pre><code>...</code></pre><button class="copy" type="button" hidden>Copy</button></div>
(function () {
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }
  function flash(button, text) {
    button.textContent = text;
    clearTimeout(button._t);
    button._t = setTimeout(function () { button.textContent = "Copy"; }, 1800);
  }
  // Let a wrapped command break only between words: each word becomes one unbreakable piece.
  // The text is unchanged, so what is copied is exactly what is shown.
  var codes = document.querySelectorAll(".cmd:not(.keep) pre code");
  for (var c = 0; c < codes.length; c++) {
    var el = codes[c];
    if (el.children.length) continue;
    var parts = el.textContent.split(/(\s+)/), frag = document.createDocumentFragment();
    for (var k = 0; k < parts.length; k++) {
      if (!parts[k]) continue;
      if (/^\s+$/.test(parts[k])) { frag.appendChild(document.createTextNode(parts[k])); continue; }
      var tok = document.createElement("span");
      tok.className = "tok";
      tok.textContent = parts[k];
      frag.appendChild(tok);
    }
    el.textContent = "";
    el.appendChild(frag);
  }
  var buttons = document.querySelectorAll(".cmd button.copy");
  for (var i = 0; i < buttons.length; i++) {
    (function (b) {
      var code = b.parentNode.querySelector("pre code") || b.parentNode.querySelector("pre");
      if (!code) return;
      b.hidden = false;
      b.setAttribute("aria-label", "Copy: " + code.textContent.split("\n")[0].slice(0, 80));
      var live = document.createElement("span");
      live.className = "sr-status";
      live.setAttribute("role", "status");
      live.style.cssText = "position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)";
      b.parentNode.appendChild(live);
      b.addEventListener("click", function () {
        var text = code.textContent.replace(/\s+$/, "");
        var done = function () { flash(b, "Copied"); live.textContent = "Copied to the clipboard"; };
        var fail = function () {
          if (fallbackCopy(text)) { done(); return; }
          flash(b, "Select it");
          live.textContent = "Copy failed; select the text and copy it";
        };
        if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(text).then(done, fail);
        } else {
          fail();
        }
      });
    })(buttons[i]);
  }
})();
