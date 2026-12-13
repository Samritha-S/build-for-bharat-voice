/**
 * PWA registration, install prompt, update lifecycle, and Background Sync bridge (js/pwa.js).
 */

let deferredInstallPrompt = null;
let waitingWorker = null;
let swRegistration = null;
let listeners = {
  onInstallReady: null,
  onUpdateReady: null,
  onBackgroundSyncMessage: null,
};

export function configurePwaCallbacks(opts = {}) {
  listeners = { ...listeners, ...opts };
  if (deferredInstallPrompt && listeners.onInstallReady) {
    listeners.onInstallReady(true);
  }
  if (waitingWorker && listeners.onUpdateReady) {
    listeners.onUpdateReady(true);
  }
}

export async function initPwa() {
  if (typeof window === "undefined") {
    return;
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    listeners.onInstallReady?.(true);
  });

  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    listeners.onInstallReady?.(false);
  });

  if (!("serviceWorker" in navigator)) {
    return;
  }

  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data?.type === "KHATA_TRIGGER_SYNC") {
      listeners.onBackgroundSyncMessage?.(event.data.reason || "background_sync");
    }
  });

  navigator.serviceWorker.addEventListener("controllerchange", () => {
    // Only reload if the user explicitly activated a waiting SW update
    if (waitingWorker) {
      waitingWorker = null;
      window.location.reload();
    }
  });

  try {
    const reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    swRegistration = reg;
    if (reg.waiting) {
      waitingWorker = reg.waiting;
      listeners.onUpdateReady?.(true);
    }
    reg.addEventListener("updatefound", () => {
      const installing = reg.installing;
      if (!installing) return;
      installing.addEventListener("statechange", () => {
        if (installing.state === "installed" && navigator.serviceWorker.controller) {
          waitingWorker = installing;
          listeners.onUpdateReady?.(true);
        }
      });
    });
  } catch (err) {
    console.warn("Service worker registration skipped:", err?.message || err);
  }
}

export async function promptPwaInstall() {
  if (!deferredInstallPrompt) {
    return false;
  }
  const promptEvt = deferredInstallPrompt;
  deferredInstallPrompt = null;
  listeners.onInstallReady?.(false);
  try {
    await promptEvt.prompt();
    const choice = await promptEvt.userChoice;
    return choice?.outcome === "accepted";
  } catch {
    return false;
  }
}

export function applySwUpdate() {
  if (waitingWorker) {
    waitingWorker.postMessage({ type: "SKIP_WAITING" });
  }
}

export async function requestBackgroundSync(tag = "khata-sync-queue") {
  try {
    if (!swRegistration || !("sync" in swRegistration)) {
      return false;
    }
    await swRegistration.sync.register(tag);
    return true;
  } catch {
    return false;
  }
}

export function cacheLocaleInServiceWorker(localeUrl) {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator) || !localeUrl) {
    return false;
  }
  try {
    const target = navigator.serviceWorker.controller || swRegistration?.active;
    if (target) {
      target.postMessage({ type: "CACHE_LOCALE", url: localeUrl });
      return true;
    }
  } catch {
    // Ignore SW messaging failures
  }
  return false;
}
