// Neuromast docs site: let each figure follow the site palette, not only the OS.
// Without JavaScript the <source media="(prefers-color-scheme: dark)"> fallback applies.
(function () {
  function sync() {
    var scheme = document.body && document.body.getAttribute("data-md-color-scheme");
    var dark = scheme === "slate";
    document.querySelectorAll("picture source[data-nm-dark]").forEach(function (source) {
      var media = dark ? "all" : "not all";
      if (source.getAttribute("media") !== media) source.setAttribute("media", media);
    });
  }
  function watch() {
    sync();
    new MutationObserver(sync).observe(document.body, {
      attributes: true,
      attributeFilter: ["data-md-color-scheme"],
    });
  }
  if (typeof window.document$ !== "undefined" && window.document$.subscribe) {
    window.document$.subscribe(sync);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", watch);
  } else {
    watch();
  }
})();
