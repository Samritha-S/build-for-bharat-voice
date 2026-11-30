/**
 * Single HTTP client for Voice Khata (api.js).
 *
 * - The ONLY module that calls `fetch`.
 * - Enforces a 10-second timeout on every request.
 * - Maps network failures and backend error codes to locale message keys.
 */

const REQUEST_TIMEOUT_MS = 10_000;

const ERROR_CODE_TO_KEY = {
  invalid_amount: "invalid_amount",
  invalid_name: "invalid_name",
  invalid_language: "validation_error",
  invalid_text: "validation_error",
  invalid_type: "validation_error",
  validation_error: "validation_error",
  customer_not_found: "customer_not_found",
};

export class ApiError extends Error {
  constructor(messageKey, status = 0, code = "server_unreachable", rawMessage = "") {
    super(rawMessage || messageKey);
    this.name = "ApiError";
    this.messageKey = messageKey;
    this.status = status;
    this.code = code;
  }
}

async function requestJson(path, options = {}) {
  const controller = new AbortController();
  const timerId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  const headers = {
    Accept: "application/json",
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };

  try {
    const response = await window.fetch(path, {
      ...options,
      headers,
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
      const messageKey = ERROR_CODE_TO_KEY[code] || "server_unreachable";
      throw new ApiError(messageKey, response.status, code, rawMsg);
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
  return requestJson(path, { method: "GET" });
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
  client_request_id = null,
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
      client_request_id,
    }),
  });
}

export async function voidEntry(entryId) {
  return requestJson(`/api/entries/${encodeURIComponent(entryId)}/void`, {
    method: "POST",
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
