(function () {
  var COUNT = "https://librecounter.org/count?url=";

  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a[href*='releases/download/']");
    if (!a) return;
    var file = (a.getAttribute("href") || "").split("/").pop() || "file";
    var kind = /\.epub$/i.test(file) ? "epub" : "pdf";
    var page = "https://recoveredpages.github.io/downloads/" + kind + "/" + file;
    var img = new Image();
    img.src = COUNT + encodeURIComponent(page);
  }, true);
})();

/* Form confirmations: inline messages that screen readers announce. */
(function () {
  function statusFor(form) {
    var next = form.nextElementSibling;
    if (next && next.classList.contains("form-status")) return next;
    var el = document.createElement("p");
    el.className = "form-status";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    form.parentNode.insertBefore(el, form.nextSibling);
    return el;
  }

  function setStatus(el, text, isError) {
    el.classList.toggle("is-error", !!isError);
    // Clear first so the same message is announced again on a repeat submit.
    el.textContent = "";
    window.setTimeout(function () { el.textContent = text; }, 50);
  }

  // Email updates (Buttondown): the form still posts to its popup window as before.
  Array.prototype.forEach.call(document.querySelectorAll('form.updates-email[action*="buttondown.com"]'), function (form) {
    form.addEventListener("submit", function () {
      setStatus(statusFor(form), "Check your email to confirm your subscription.", false);
    });
  });

  // Feedback (Formspree): send with fetch and show the result inline.
  Array.prototype.forEach.call(document.querySelectorAll('form.feedback-form[action*="formspree.io"]'), function (form) {
    if (!window.fetch || !window.FormData) return; // fall back to a normal submit
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var status = statusFor(form);
      var button = form.querySelector('[type="submit"]');
      if (button) button.disabled = true;
      fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { "Accept": "application/json" }
      }).then(function (res) {
        if (res.ok) {
          form.reset();
          setStatus(status, "Thank you. Your feedback has been sent.", false);
          return;
        }
        return res.json().catch(function () { return null; }).then(function (data) {
          var detail = "";
          if (data && data.errors && data.errors.length) {
            detail = " " + data.errors.map(function (e) { return (e.field ? e.field + ": " : "") + e.message; }).join(", ");
          }
          setStatus(status, "Sorry, your feedback could not be sent." + detail + " Please check the form and try again.", true);
        });
      }).catch(function () {
        setStatus(status, "Sorry, your feedback could not be sent. Please check your connection and try again.", true);
      }).then(function () {
        if (button) button.disabled = false;
      });
    });
  });
})();

/* "Back to the library": return to the filtered view and scroll position the reader left. */
(function () {
  var LIB_KEY = "rp-library-state";
  var links = document.querySelectorAll("a.back-link");
  if (!links.length) return;

  function savedState() {
    try {
      var raw = sessionStorage.getItem(LIB_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  }

  function cameFromLibrary() {
    if (!document.referrer) return false;
    try {
      var ref = new URL(document.referrer);
      if (ref.origin !== window.location.origin) return false;
      var here = window.location.pathname.replace(/books\/[^\/]*$/, "");
      return ref.pathname === here || ref.pathname === here + "index.html";
    } catch (e) { return false; }
  }

  function libraryHref(state) {
    var search = state && state.search ? state.search : "";
    return "../index.html" + search;
  }

  var state = savedState();
  if (state) {
    Array.prototype.forEach.call(links, function (a) { a.setAttribute("href", libraryHref(state)); });
  }

  Array.prototype.forEach.call(links, function (a) {
    a.addEventListener("click", function (ev) {
      if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || ev.button !== 0) return;
      var st = savedState();
      if (!st) return; // no remembered state: the plain link goes to index.html
      ev.preventDefault();
      if (cameFromLibrary() && window.history.length > 1) {
        window.history.back();
        return;
      }
      try { sessionStorage.setItem("rp-library-restore", String(st.y || 0)); } catch (e) {}
      window.location.href = libraryHref(st);
    });
  });
})();

/* Light/dark theme toggle. The initial theme is set by the inline script in <head>. */
(function () {
  var root = document.documentElement;
  var buttons = document.querySelectorAll(".theme-toggle");
  if (!buttons.length) return;

  function current() {
    return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function sync() {
    var dark = current() === "dark";
    var label = dark ? "Switch to light mode" : "Switch to dark mode";
    Array.prototype.forEach.call(buttons, function (btn) {
      btn.setAttribute("aria-label", label);
      btn.setAttribute("title", label);
    });
  }

  function apply(theme, persist) {
    root.setAttribute("data-theme", theme);
    if (persist) {
      try { localStorage.setItem("rp-theme", theme); } catch (e) {}
    }
    sync();
  }

  Array.prototype.forEach.call(buttons, function (btn) {
    btn.addEventListener("click", function () {
      apply(current() === "dark" ? "light" : "dark", true);
    });
  });

  // Follow the system setting while the visitor has not chosen a theme.
  var mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
  if (mq) {
    var onChange = function (e) {
      var stored = null;
      try { stored = localStorage.getItem("rp-theme"); } catch (err) {}
      if (stored !== "dark" && stored !== "light") apply(e.matches ? "dark" : "light", false);
    };
    if (mq.addEventListener) mq.addEventListener("change", onChange);
    else if (mq.addListener) mq.addListener(onChange);
  }

  // Keep tabs in sync.
  window.addEventListener("storage", function (e) {
    if (e.key === "rp-theme" && (e.newValue === "dark" || e.newValue === "light")) apply(e.newValue, false);
  });

  sync();
})();

/* Share button on book pages: native share sheet where available, otherwise copy the canonical link. */
(function () {
  var buttons = document.querySelectorAll("button[data-share]");
  if (!buttons.length) return;

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "0";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    var ok = false;
    try {
      ta.select();
      ta.setSelectionRange(0, text.length);
      ok = document.execCommand("copy");
    } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext !== false) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  Array.prototype.forEach.call(buttons, function (btn) {
    var label = btn.querySelector(".share-label");
    var status = btn.parentNode.querySelector(".share-status");
    var timer = null;
    btn.hidden = false;

    function feedback(text, isError) {
      if (label) label.textContent = isError ? "Share" : text;
      btn.classList.toggle("is-copied", !isError);
      if (status) {
        status.classList.toggle("is-error", !!isError);
        status.textContent = "";
        window.setTimeout(function () { status.textContent = text; }, 50);
      }
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        if (label) label.textContent = "Share";
        btn.classList.remove("is-copied");
        if (status) status.textContent = "";
      }, isError ? 6000 : 2000);
    }

    function copyLink(url) {
      copyText(url).then(function (ok) {
        if (ok) feedback("Link copied", false);
        else feedback("Could not copy the link: " + url, true);
      });
    }

    btn.addEventListener("click", function () {
      var title = btn.getAttribute("data-share-title") || document.title;
      var author = btn.getAttribute("data-share-author") || "";
      var url = btn.getAttribute("data-share-url") || window.location.href;
      var text = "\u201c" + title + "\u201d by " + author + " \u2014 free edition on Recovered Pages";
      if (typeof navigator.share === "function") {
        var p;
        try { p = navigator.share({ title: title, text: text, url: url }); } catch (e) { p = Promise.reject(e); }
        Promise.resolve(p).then(null, function (err) {
          if (err && err.name === "AbortError") return; // visitor closed the share sheet
          copyLink(url);
        });
        return;
      }
      copyLink(url);
    });
  });
})();


/* Copy citation / BibTeX on book pages. Buttons appear only when scripting is on;
   without it the citation and BibTeX text can still be selected and copied by hand. */
(function () {
  var buttons = document.querySelectorAll("button[data-copy-target]");
  if (!buttons.length) return;

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "0";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    var ok = false;
    try {
      ta.select();
      ta.setSelectionRange(0, text.length);
      ok = document.execCommand("copy");
    } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext !== false) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  Array.prototype.forEach.call(buttons, function (btn) {
    var target = document.getElementById(btn.getAttribute("data-copy-target"));
    if (!target) return;
    var original = btn.textContent;
    var name = btn.getAttribute("data-copy-name") || "text";
    var box = btn.closest ? btn.closest(".cite-box") : null;
    var status = box ? box.querySelector(".cite-status") : null;
    var timer = null;
    btn.hidden = false;

    function feedback(ok) {
      btn.textContent = ok ? "Copied!" : original;
      btn.classList.toggle("is-copied", ok);
      if (status) {
        status.textContent = "";
        window.setTimeout(function () {
          status.textContent = ok ? name.charAt(0).toUpperCase() + name.slice(1) + " copied" : "Could not copy. Select the text and copy it by hand.";
        }, 50);
      }
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        btn.textContent = original;
        btn.classList.remove("is-copied");
        if (status) status.textContent = "";
      }, ok ? 2000 : 6000);
    }

    btn.addEventListener("click", function () {
      var text = (target.textContent || "").replace(/\s+$/, "");
      copyText(text).then(feedback, function () { feedback(false); });
    });
  });
})();
