/**
 * Standalone non-module Service Worker bootstrap (js/sw-register.js).
 *
 * Ensures Service Worker registration and update checks still execute even if
 * a previously cached ES module graph fails to parse before app.js/pwa.js runs.
 */
(function bootstrapKhataServiceWorker() {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) {
    return;
  }

  var HEAL_KEY = "khata_sw_healed_v18";
  var initialController = navigator.serviceWorker.controller;

  function triggerOneShotReload() {
    try {
      if (window.sessionStorage.getItem(HEAL_KEY) === "1") {
        return;
      }
      window.sessionStorage.setItem(HEAL_KEY, "1");
    } catch {
      // Ignore storage access errors in strict privacy mode
    }
    window.location.reload();
  }

  navigator.serviceWorker.addEventListener("controllerchange", function () {
    if (initialController) {
      triggerOneShotReload();
    }
  });

  try {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/", updateViaCache: "none" })
      .then(function (reg) {
        if (reg && typeof reg.update === "function") {
          reg.update().catch(function () {});
        }
      })
      .catch(function () {});
  } catch {
    // Ignore registration errors on insecure/unsupported origins
  }
})();
