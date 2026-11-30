/**
 * Debug event log & live noise-floor telemetry panel (js/debug.js).
 *
 * Active only when URL has ?debug=1 (Items E, F2, F5):
 * - Top "Noise test" line: current noise floor, current mic level, and whether the attention window is open.
 * - Rolling 15-line event log with millisecond timestamps: speak start/end/cancel, watchdog,
 *   recognition start/interim/final/end/error, loudness/filter rejections, state transitions,
 *   and interpret request/response.
 * - Rendered exclusively via document.createElement and textContent (CSP-safe, no innerHTML).
 */

const MAX_VISIBLE_LINES = 15;
const MAX_COPY_EVENTS = 40;
const NOISE_RENDER_INTERVAL_MS = 120;

const bootTime = performance.now();

function detectDebugQuery() {
  try {
    return new URLSearchParams(window.location.search).get("debug") === "1";
  } catch {
    return false;
  }
}

const debugActive = detectDebugQuery();
const logEntries = [];

let panelRoot = null;
let noiseLineEl = null;
let logListEl = null;
let copyBtnEl = null;
let fallbackAreaEl = null;
let copyResetTimerId = null;
let lastNoiseRenderAt = 0;

const noiseSnapshot = {
  floor: 0,
  level: 0,
  gateEnabled: true,
  calibrating: true,
  windowOpen: false,
};

export function isDebugEnabled() {
  return debugActive;
}

function buildPlainTextLog() {
  const header = noiseLineEl ? noiseLineEl.textContent : "";
  const lines = logEntries.slice(-MAX_COPY_EVENTS);
  return header ? `${header}\n${lines.join("\n")}` : lines.join("\n");
}

function showCopyFallback(text) {
  if (!fallbackAreaEl) {
    return;
  }
  fallbackAreaEl.value = text;
  fallbackAreaEl.classList.remove("is-hidden");
  fallbackAreaEl.focus();
  fallbackAreaEl.select();
  try {
    fallbackAreaEl.setSelectionRange(0, text.length);
  } catch {
    // Ignore selection range errors on unsupported platforms
  }
}

async function handleCopyLogClick() {
  const payload = buildPlainTextLog();
  if (!payload) {
    return;
  }

  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(payload);
      if (fallbackAreaEl) {
        fallbackAreaEl.classList.add("is-hidden");
      }
      if (copyBtnEl) {
        copyBtnEl.textContent = "Copied";
        if (copyResetTimerId !== null) {
          window.clearTimeout(copyResetTimerId);
        }
        copyResetTimerId = window.setTimeout(() => {
          copyResetTimerId = null;
          if (copyBtnEl) {
            copyBtnEl.textContent = "Copy log";
          }
        }, 1800);
      }
      return;
    } catch {
      // Fall through to read-only textarea selection fallback
    }
  }

  showCopyFallback(payload);
}

function ensureDomMounted() {
  if (!debugActive) {
    return false;
  }
  if (panelRoot) {
    return true;
  }
  const host = document.getElementById("debug-transcripts");
  if (!host) {
    return false;
  }

  host.replaceChildren();
  host.classList.remove("is-hidden");

  noiseLineEl = document.createElement("p");
  noiseLineEl.className = "debug-noise-line";
  noiseLineEl.textContent =
    "Noise test: floor calibrating | level 0.000 | window closed";

  logListEl = document.createElement("div");
  logListEl.className = "debug-log-list";

  const actionsRow = document.createElement("div");
  actionsRow.className = "debug-actions-row";

  copyBtnEl = document.createElement("button");
  copyBtnEl.type = "button";
  copyBtnEl.id = "debug-copy-btn";
  copyBtnEl.className = "debug-copy-btn";
  copyBtnEl.textContent = "Copy log";
  copyBtnEl.addEventListener("click", () => {
    handleCopyLogClick();
  });
  actionsRow.appendChild(copyBtnEl);

  fallbackAreaEl = document.createElement("textarea");
  fallbackAreaEl.id = "debug-copy-fallback";
  fallbackAreaEl.className = "debug-copy-fallback is-hidden";
  fallbackAreaEl.readOnly = true;
  fallbackAreaEl.rows = 6;
  fallbackAreaEl.setAttribute("aria-label", "Debug log output");

  host.append(noiseLineEl, logListEl, actionsRow, fallbackAreaEl);
  panelRoot = host;
  return true;
}

function renderNoiseLine() {
  if (!ensureDomMounted() || !noiseLineEl) {
    return;
  }
  const floorPart = !noiseSnapshot.gateEnabled
    ? "off"
    : noiseSnapshot.calibrating
      ? `${noiseSnapshot.floor.toFixed(3)} (cal)`
      : noiseSnapshot.floor.toFixed(3);
  const levelPart = noiseSnapshot.level.toFixed(3);
  const winPart = noiseSnapshot.windowOpen ? "open" : "closed";
  noiseLineEl.textContent = `Noise test: floor ${floorPart} | level ${levelPart} | window ${winPart}`;
}

export function initDebugPanel() {
  if (!debugActive) {
    return;
  }
  ensureDomMounted();
  renderNoiseLine();
}

export function setDebugNoiseState(patch = {}, { force = false } = {}) {
  if (!debugActive) {
    return;
  }
  Object.assign(noiseSnapshot, patch);
  const now = performance.now();
  if (force || now - lastNoiseRenderAt >= NOISE_RENDER_INTERVAL_MS) {
    lastNoiseRenderAt = now;
    renderNoiseLine();
  }
}

export function logDebug(message) {
  if (!debugActive) {
    return;
  }
  const elapsedMs = Math.round(performance.now() - bootTime);
  const lineText = `+${elapsedMs}ms  ${String(message)}`;
  logEntries.push(lineText);
  while (logEntries.length > MAX_COPY_EVENTS) {
    logEntries.shift();
  }

  if (!ensureDomMounted() || !logListEl) {
    return;
  }
  logListEl.replaceChildren();
  for (const item of logEntries.slice(-MAX_VISIBLE_LINES)) {
    const p = document.createElement("p");
    p.className = "debug-log-line";
    p.textContent = item;
    logListEl.appendChild(p);
  }
}
