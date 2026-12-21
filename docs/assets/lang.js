(function () {
  var PAGE_ATTR = "data-lang";

  function readLang() {
    var param = new URLSearchParams(window.location.search).get("lang");
    return param === "ru" ? "ru" : "en";
  }

  function updateLinks(lang) {
    var links = document.querySelectorAll('a[href]');
    for (var i = 0; i < links.length; i++) {
      var href = links[i].getAttribute("href");
      if (!href || /^(?:https?:|mailto:|#)/.test(href)) {
        continue;
      }
      var clean = href.split("?")[0];
      links[i].setAttribute("href", lang === "ru" ? clean + "?lang=ru" : clean);
    }
  }

  function applyLang(lang, updateUrl) {
    var root = document.documentElement;
    root.lang = lang;
    root.setAttribute(PAGE_ATTR, lang);

    var title = root.getAttribute("data-title-" + lang);
    if (title) {
      document.title = title;
    }

    var desc = root.getAttribute("data-desc-" + lang);
    var metaDesc = document.querySelector('meta[name="description"]');
    if (desc && metaDesc) {
      metaDesc.setAttribute("content", desc);
    }

    var toggle = document.getElementById("lang-toggle");
    if (toggle) {
      toggle.setAttribute(
        "aria-label",
        lang === "ru" ? "Switch language to English" : "Переключить язык на русский"
      );
      toggle.setAttribute("title", lang === "ru" ? "Switch to English" : "Переключить на русский");
    }

    updateLinks(lang);

    if (updateUrl) {
      try {
        var url = new URL(window.location.href);
        if (lang === "ru") {
          url.searchParams.set("lang", "ru");
        } else {
          url.searchParams.delete("lang");
        }
        window.history.replaceState(null, "", url.toString());
      } catch (_err) {
        // Ignore history restrictions on local file:// URLs.
      }
    }
  }

  var current = readLang();
  applyLang(current, false);

  var toggle = document.getElementById("lang-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      current = current === "ru" ? "en" : "ru";
      applyLang(current, true);
    });
  }
})();
