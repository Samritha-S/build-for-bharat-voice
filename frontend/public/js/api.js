/**
 * Single HTTP client for Voice Khata (api.js).
 *
 * - The ONLY module that calls `fetch`.
 * - Centralizes API_BASE_URL (same-origin by default) and enforces HTTPS against mixed content.
 * - Keeps CSRF token strictly in memory (never in localStorage/sessionStorage).
 * - Enforces a 20-second timeout on every request and handles 401 session expiry uniformly.
 */

const REQUEST_TIMEOUT_MS = 20_000;

// Central API base URL: empty string means same-origin reverse proxy (recommended).
export const API_BASE_URL = "";

let csrfToken = "";
let unauthorizedHandler = null;

export function setCsrfToken(token) {
  csrfToken = typeof token === "string" ? token : "";
}

export function hasCsrfToken() {
  return Boolean(csrfToken);
}

export function onUnauthorized(handler) {
  unauthorizedHandler = typeof handler === "function" ? handler : null;
}

const ERROR_CODE_TO_KEY = {
  invalid_amount: "invalid_amount",
  invalid_name: "invalid_name",
  invalid_language: "validation_error",
  invalid_text: "validation_error",
  invalid_type: "validation_error",
  invalid_shop_name: "validation_error",
  invalid_username: "validation_error",
  validation_error: "validation_error",
  customer_not_found: "customer_not_found",
  invalid_credentials: "auth_invalid_credentials",
  username_taken: "auth_username_taken",
  weak_password: "auth_weak_password",
  rate_limited: "auth_rate_limited",
  owner_only: "err_owner_only",
  owner_step_up_required: "err_step_up_required",
  insufficient_permissions: "err_insufficient_permissions",
  step_up_failed: "err_step_up_failed",
  invalid_pin: "err_invalid_pin",
  history_immutable: "err_history_immutable",
  consent_required: "err_consent_required",
  inconsistent_voice_samples: "err_inconsistent_voice_samples",
  stt_not_configured: "err_stt_not_configured",
  stt_auth_failed: "err_stt_auth_failed",
  stt_rate_limited: "err_stt_rate_limited",
  stt_timeout: "err_stt_timeout",
  stt_unavailable: "err_stt_unavailable",
  stt_parse_error: "err_stt_parse_failed",
  invalid_stt_mode: "err_invalid_stt_mode",
  empty_audio: "err_empty_audio",
  audio_too_long: "err_audio_too_long",
  audio_too_large: "err_audio_too_large",
  invalid_audio_type: "err_invalid_audio_type",
  tts_not_configured: "err_tts_not_configured",
  tts_language_unsupported: "err_tts_language_unsupported",
  tts_auth_failed: "err_tts_unavailable",
  tts_rate_limited: "err_tts_unavailable",
  tts_timeout: "err_tts_unavailable",
  tts_unavailable: "err_tts_unavailable",
  sync_conflict: "err_sync_conflict",
  invalid_vocabulary_term: "err_invalid_vocabulary_term",
  vocabulary_not_found: "err_vocabulary_not_found",
  session_expired: "auth_session_expired",
  unauthorized: "auth_session_expired",
  database_unavailable: "auth_register_failed",
};

export class ApiError extends Error {
  constructor(messageKey, status = 0, code = "server_unreachable", rawMessage = "", details = null) {
    super(rawMessage || messageKey);
    this.name = "ApiError";
    this.messageKey = messageKey;
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function resolveApiUrl(path) {
  if (!API_BASE_URL) {
    return path;
  }
  if (
    window.location.protocol === "https:" &&
    API_BASE_URL.toLowerCase().startsWith("http://")
  ) {
    throw new ApiError(
      "server_unreachable",
      0,
      "insecure_transport",
      "Refusing insecure HTTP API call from HTTPS context."
    );
  }
  return `${API_BASE_URL.replace(/\/+$/, "")}${path}`;
}

async function requestJson(path, options = {}) {
  const controller = new AbortController();
  const timerId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  const method = (options.method || "GET").toUpperCase();
  const isMutating = method !== "GET" && method !== "HEAD" && method !== "OPTIONS";

  const headers = {
    Accept: "application/json",
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(isMutating && csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
    ...(options.headers || {}),
  };

  try {
    const response = await window.fetch(resolveApiUrl(path), {
      ...options,
      method,
      headers,
      credentials: API_BASE_URL ? "include" : "same-origin",
      signal: controller.signal,
    });

    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }

    if (!response.ok) {
      const code = data?.error?.code || `http_${response.status}`;
      const rawMsg = data?.error?.message || "";
      if (response.status === 401 && !options.skipUnauthorizedHook && unauthorizedHandler) {
        csrfToken = "";
        unauthorizedHandler();
      }
      const messageKey = ERROR_CODE_TO_KEY[code] || "server_unreachable";
      throw new ApiError(messageKey, response.status, code, rawMsg, data?.error?.details || null);
    }

    return data;
  } catch (err) {
    if (err instanceof ApiError) {
      throw err;
    }
    throw new ApiError("server_unreachable", 0, "server_unreachable", err?.message || "");
  } finally {
    window.clearTimeout(timerId);
  }
}

export async function fetchLocaleJson(path) {
  return requestJson(path, {
    method: "GET",
    cache: "default",
    skipUnauthorizedHook: true,
  });
}

export async function fetchMe() {
  const data = await requestJson("/api/auth/me", {
    method: "GET",
    skipUnauthorizedHook: true,
  });
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

export async function loginUser({ username, password }) {
  const data = await requestJson("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
    skipUnauthorizedHook: true,
  });
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

export async function registerUser({ shop_name, username, password }) {
  const data = await requestJson("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({ shop_name, username, password }),
    skipUnauthorizedHook: true,
  });
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

export async function enterDemoUser() {
  const data = await requestJson("/api/auth/demo", {
    method: "POST",
    skipUnauthorizedHook: true,
  });
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

export async function logoutUser() {
  try {
    return await requestJson("/api/auth/logout", {
      method: "POST",
      skipUnauthorizedHook: true,
    });
  } finally {
    setCsrfToken("");
  }
}

export async function interpretVoice({
  text,
  alternatives = [],
  language = "en-IN",
  languages_to_try = null,
  expecting = "command",
  pending = null,
  gate = null,
}) {
  return requestJson("/api/voice/interpret", {
    method: "POST",
    body: JSON.stringify({
      text,
      alternatives,
      language,
      ...(languages_to_try ? { languages_to_try } : {}),
      expecting,
      pending,
      ...(gate ? { gate } : {}),
    }),
  });
}

export async function createEntry({
  customer_id = null,
  customer_name = null,
  type,
  amount,
  language = "en-IN",
  spoken_text = null,
  item_note = null,
  client_request_id = null,
  source = "manual",
  voice_attribution = "voice_id_unavailable",
  expected_customer_balance = null,
  force_resolve_conflict = false,
}) {
  return requestJson("/api/entries", {
    method: "POST",
    body: JSON.stringify({
      customer_id,
      customer_name,
      type,
      amount,
      language,
      spoken_text,
      item_note,
      client_request_id,
      source,
      voice_attribution,
      ...(expected_customer_balance !== null ? { expected_customer_balance } : {}),
      ...(force_resolve_conflict ? { force_resolve_conflict: true } : {}),
    }),
  });
}

export async function voidEntry(entryId, reason = null) {
  return requestJson(`/api/entries/${encodeURIComponent(entryId)}/void`, {
    method: "POST",
    body: JSON.stringify(reason ? { reason } : {}),
  });
}

export async function correctEntry(entryId, payload) {
  return requestJson(`/api/entries/${encodeURIComponent(entryId)}/correct`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchCustomers() {
  return requestJson("/api/customers", { method: "GET" });
}

export async function fetchCustomerDetail(customerId) {
  return requestJson(`/api/customers/${encodeURIComponent(customerId)}`, {
    method: "GET",
  });
}

export async function fetchTodaySummary() {
  return requestJson("/api/summary/today", { method: "GET" });
}

export async function seedDemoKhata(reset = false) {
  const query = reset ? "?reset=true" : "";
  return requestJson(`/api/demo/seed${query}`, { method: "POST" });
}

export async function fetchOverview() {
  return requestJson("/api/overview", { method: "GET" });
}

export async function fetchPromises({ status = "all", party_name = "" } = {}) {
  const params = new URLSearchParams();
  if (status && status !== "all") params.set("status", status);
  if (party_name) params.set("party_name", party_name);
  const qs = params.toString() ? `?${params.toString()}` : "";
  return requestJson(`/api/promises${qs}`, { method: "GET" });
}

export async function fetchPromiseDetail(id) {
  return requestJson(`/api/promises/${encodeURIComponent(id)}`, { method: "GET" });
}

export async function createPromise(payload) {
  return requestJson("/api/promises", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fulfilPromise(id, payload) {
  return requestJson(`/api/promises/${encodeURIComponent(id)}/fulfil`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchLostSales({ period = "30d", start_date = "", end_date = "" } = {}) {
  const params = new URLSearchParams();
  if (period) params.set("period", period);
  if (start_date) params.set("start_date", start_date);
  if (end_date) params.set("end_date", end_date);
  const qs = params.toString() ? `?${params.toString()}` : "";
  return requestJson(`/api/lost-sales${qs}`, { method: "GET" });
}

export async function createLostSale(payload) {
  return requestJson("/api/lost-sales", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateLostSaleReason(id, reason, notes = null) {
  return requestJson(`/api/lost-sales/${encodeURIComponent(id)}/reason`, {
    method: "PATCH",
    body: JSON.stringify({ reason, notes }),
  });
}

export async function fetchDeliveries() {
  return requestJson("/api/deliveries", { method: "GET" });
}

export async function fetchDeliveryDetail(id) {
  return requestJson(`/api/deliveries/${encodeURIComponent(id)}`, { method: "GET" });
}

export async function createDelivery(payload) {
  return requestJson("/api/deliveries", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function createCommitmentsFromDelivery(deliveryId, payload = {}) {
  return requestJson(`/api/deliveries/${encodeURIComponent(deliveryId)}/commitments`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchSuppliers() {
  return requestJson("/api/suppliers", { method: "GET" });
}

export async function approveDeliveryDiscrepancy(deliveryId, notes = null) {
  return requestJson(`/api/deliveries/${encodeURIComponent(deliveryId)}/approve`, {
    method: "POST",
    body: JSON.stringify(notes ? { notes } : {}),
  });
}

export async function fetchInventory({ lowStockOnly = false } = {}) {
  const qs = lowStockOnly ? "?low_stock_only=true" : "";
  return requestJson(`/api/inventory${qs}`, { method: "GET" });
}

export async function createInventoryItem(payload) {
  return requestJson("/api/inventory/items", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function createStockMovement(payload) {
  return requestJson("/api/inventory/movements", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchSecurityStatus() {
  return requestJson("/api/security/status", { method: "GET" });
}

export async function lockOwnerSession() {
  return requestJson("/api/security/lock", { method: "POST" });
}

export async function verifyOwnerStepUp(payload) {
  const data = await requestJson("/api/security/step-up", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

export async function createPasskeyChallenge(purpose) {
  return requestJson("/api/security/passkeys/challenge", {
    method: "POST",
    body: JSON.stringify({ purpose }),
  });
}

export async function registerOwnerPasskey(payload) {
  return requestJson("/api/security/passkeys/register", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteOwnerPasskey(passkeyId) {
  return requestJson(`/api/security/passkeys/${encodeURIComponent(passkeyId)}`, {
    method: "DELETE",
  });
}

export async function updateSecuritySettings(payload) {
  return requestJson("/api/security/settings", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function fetchStaffAccounts() {
  return requestJson("/api/security/staff", { method: "GET" });
}

export async function createStaffAccount(payload) {
  return requestJson("/api/security/staff", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateStaffAccount(userId, payload) {
  return requestJson(`/api/security/staff/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function fetchPendingApprovals() {
  return requestJson("/api/security/approvals", { method: "GET" });
}

export async function decidePendingApproval(module, recordId, decision, reason = null) {
  return requestJson(
    `/api/security/approvals/${encodeURIComponent(module)}/${encodeURIComponent(recordId)}`,
    {
      method: "POST",
      body: JSON.stringify({ decision, ...(reason ? { reason } : {}) }),
    }
  );
}

export async function enrolVoiceId(samples, consentAccepted, consentVersion = "khata-voice-id-v1") {
  return requestJson("/api/security/voice-id/enrol", {
    method: "POST",
    body: JSON.stringify({
      samples,
      consent_accepted: Boolean(consentAccepted),
      consent_version: consentVersion,
    }),
  });
}

export async function deleteVoiceId() {
  return requestJson("/api/security/voice-id", { method: "DELETE" });
}

export async function matchVoiceId(samplePayload) {
  return requestJson("/api/security/voice-id/match", {
    method: "POST",
    body: JSON.stringify(samplePayload || {}),
  });
}

export async function fetchAuditEvents(module = "all", limit = 50) {
  const params = new URLSearchParams();
  if (module && module !== "all") params.set("module", module);
  if (limit) params.set("limit", String(limit));
  const qs = params.toString() ? `?${params.toString()}` : "";
  return requestJson(`/api/audit/events${qs}`, { method: "GET" });
}

export async function createAuditCheckpoint() {
  return requestJson("/api/audit/checkpoints", { method: "POST" });
}

export async function verifyAuditChain() {
  return requestJson("/api/audit/verify", { method: "GET" });
}

export async function fetchSecurityNotifications(limit = 30) {
  return requestJson(`/api/audit/notifications?limit=${encodeURIComponent(limit)}`, {
    method: "GET",
  });
}

export async function markSecurityNotificationRead(notificationId) {
  return requestJson(`/api/audit/notifications/${encodeURIComponent(notificationId)}/read`, {
    method: "POST",
  });
}

export async function fetchVoiceProviders() {
  return requestJson("/api/voice/providers", { method: "GET" });
}

export async function fetchShopVocabulary() {
  return requestJson("/api/voice/vocabulary", { method: "GET" });
}

export async function addShopVocabularyTerm({ term, category = "product", language = "en-IN" }) {
  return requestJson("/api/voice/vocabulary", {
    method: "POST",
    body: JSON.stringify({ term, category, language }),
  });
}

export async function deleteShopVocabularyTerm(termId) {
  return requestJson(`/api/voice/vocabulary/${encodeURIComponent(termId)}`, {
    method: "DELETE",
  });
}

export async function transcribeVoiceAudio({
  blob,
  filename = "recording.webm",
  language = "en-IN",
  mode = "transcribe",
  durationSeconds = null,
  clientRequestId = null,
  audioDiagnostics = null,
}) {
  const controller = new AbortController();
  const timerId = window.setTimeout(() => controller.abort(), 25_000);
  const form = new FormData();
  form.append("file", blob, filename);
  form.append("language", language || "en-IN");
  if (mode) form.append("mode", mode);
  if (durationSeconds != null) form.append("duration_seconds", String(durationSeconds));
  if (clientRequestId) form.append("client_request_id", clientRequestId);
  if (audioDiagnostics && typeof audioDiagnostics === "object") {
    const safeDiag = {};
    for (const k of [
      "avgRms",
      "peakAmplitude",
      "silenceRatio",
      "clippingRatio",
      "snrEstimateDb",
      "sampleRate",
    ]) {
      if (typeof audioDiagnostics[k] === "number" && Number.isFinite(audioDiagnostics[k])) {
        safeDiag[k] = audioDiagnostics[k];
      }
    }
    if (Object.keys(safeDiag).length > 0) {
      form.append("audio_diagnostics", JSON.stringify(safeDiag));
    }
  }

  try {
    const response = await window.fetch(resolveApiUrl("/api/voice/transcribe"), {
      method: "POST",
      headers: {
        Accept: "application/json",
        ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      },
      body: form,
      credentials: API_BASE_URL ? "include" : "same-origin",
      signal: controller.signal,
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const code = data?.error?.code || `http_${response.status}`;
      const rawMsg = data?.error?.message || "";
      if (response.status === 401 && unauthorizedHandler) {
        csrfToken = "";
        unauthorizedHandler();
      }
      const messageKey = ERROR_CODE_TO_KEY[code] || "err_stt_unavailable";
      throw new ApiError(messageKey, response.status, code, rawMsg, data?.error?.details || null);
    }
    return data;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err?.name === "AbortError") {
      throw new ApiError("err_stt_timeout", 504, "stt_timeout", "Request timed out");
    }
    throw new ApiError("err_stt_unavailable", 0, "stt_unavailable", err?.message || "");
  } finally {
    window.clearTimeout(timerId);
  }
}

export async function fetchLanguageCatalogue() {
  const res = await requestJson("/api/languages", {
    method: "GET",
    skipUnauthorizedHook: true,
  });
  return Array.isArray(res?.languages) ? res.languages : [];
}

export async function fetchVoiceSpeechBlob({
  text,
  language = "en-IN",
  context = "confirmation",
  provider = null,
}) {
  const controller = new AbortController();
  const timerId = window.setTimeout(() => controller.abort(), 20_000);
  try {
    const payload = { text, language, context };
    if (provider) {
      payload.provider = provider;
    }
    const response = await window.fetch(resolveApiUrl("/api/voice/speak"), {
      method: "POST",
      headers: {
        Accept: "audio/mpeg, audio/wav, audio/*",
        "Content-Type": "application/json",
        ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      },
      body: JSON.stringify(payload),
      credentials: API_BASE_URL ? "include" : "same-origin",
      signal: controller.signal,
    });
    if (!response.ok) {
      let data = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }
      const code = data?.error?.code || `http_${response.status}`;
      if (response.status === 401 && unauthorizedHandler) {
        csrfToken = "";
        unauthorizedHandler();
      }
      const messageKey = ERROR_CODE_TO_KEY[code] || "err_tts_unavailable";
      throw new ApiError(messageKey, response.status, code, data?.error?.message || "");
    }
    return {
      blob: await response.blob(),
      meta: {
        provider: response.headers.get("X-Voice-Provider") || provider || "sarvam",
        model: response.headers.get("X-Voice-Model") || "",
        speaker: response.headers.get("X-Voice-Speaker") || "",
        mediaType: response.headers.get("Content-Type") || "audio/mpeg",
      },
    };
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw new ApiError("err_tts_unavailable", 0, "tts_unavailable", err?.message || "");
  } finally {
    window.clearTimeout(timerId);
  }
}
