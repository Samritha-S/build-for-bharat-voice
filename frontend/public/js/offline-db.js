/**
 * IndexedDB offline persistence layer for Voice Khata (js/offline-db.js).
 *
 * Stores:
 * - offline_drafts
 * - offline_audio
 * - sync_queue
 * - sync_metadata
 * - cached_reference_data
 *
 * Strict isolation: every business record is partitioned by authenticated `shop_id`
 * and optionally encrypted with Web Crypto AES-GCM when the shop configures a Local PIN Lock.
 */

import {
  decryptBlob,
  decryptJson,
  deriveVerifierAndKey,
  encryptBlob,
  encryptJson,
  getUnlockedShopKey,
  isWebCryptoSupported,
  randomBytes,
  setUnlockedShopKey,
} from "./local-crypto.js";

const DB_NAME = "khata_offline_db";
const DB_VERSION = 1;
const AUDIO_RETENTION_MS = 7 * 24 * 60 * 60 * 1000;

export const STORE_NAMES = {
  DRAFTS: "offline_drafts",
  AUDIO: "offline_audio",
  QUEUE: "sync_queue",
  METADATA: "sync_metadata",
  REFERENCE: "cached_reference_data",
};

let dbPromise = null;

function isIndexedDbAvailable() {
  return typeof window !== "undefined" && "indexedDB" in window;
}

function openDb() {
  if (!isIndexedDbAvailable()) {
    return Promise.reject(new Error("indexeddb_unavailable"));
  }
  if (dbPromise) {
    return dbPromise;
  }
  dbPromise = new Promise((resolve, reject) => {
    const req = window.indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = (event) => {
      const db = event.target.result;
      if (!db.objectStoreNames.contains(STORE_NAMES.DRAFTS)) {
        const s = db.createObjectStore(STORE_NAMES.DRAFTS, { keyPath: "id" });
        s.createIndex("shop_id", "shop_id", { unique: false });
        s.createIndex("status", "status", { unique: false });
        s.createIndex("created_at", "created_at", { unique: false });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.AUDIO)) {
        const s = db.createObjectStore(STORE_NAMES.AUDIO, { keyPath: "id" });
        s.createIndex("shop_id", "shop_id", { unique: false });
        s.createIndex("status", "status", { unique: false });
        s.createIndex("created_at", "created_at", { unique: false });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.QUEUE)) {
        const s = db.createObjectStore(STORE_NAMES.QUEUE, {
          keyPath: "client_request_id",
        });
        s.createIndex("shop_id", "shop_id", { unique: false });
        s.createIndex("status", "status", { unique: false });
        s.createIndex("next_retry_at", "next_retry_at", { unique: false });
        s.createIndex("created_at", "created_at", { unique: false });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.METADATA)) {
        db.createObjectStore(STORE_NAMES.METADATA, { keyPath: "key" });
      }
      if (!db.objectStoreNames.contains(STORE_NAMES.REFERENCE)) {
        const s = db.createObjectStore(STORE_NAMES.REFERENCE, {
          keyPath: "key",
        });
        s.createIndex("shop_id", "shop_id", { unique: false });
      }
    };
    req.onsuccess = () => {
      const db = req.result;
      db.onversionchange = () => {
        db.close();
        dbPromise = null;
      };
      resolve(db);
    };
    req.onerror = () => {
      dbPromise = null;
      reject(req.error || new Error("indexeddb_open_failed"));
    };
  });
  return dbPromise;
}

function txRequest(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function withStore(storeName, mode, fn) {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeName, mode);
    const store = tx.objectStore(storeName);
    let resultVal;
    Promise.resolve(fn(store))
      .then((res) => {
        resultVal = res;
      })
      .catch((err) => {
        try {
          tx.abort();
        } catch {
          // ignore abort error
        }
        reject(err);
      });
    tx.oncomplete = () => resolve(resultVal);
    tx.onerror = () => reject(tx.error || new Error("tx_error"));
    tx.onabort = () => reject(tx.error || new Error("tx_aborted"));
  });
}

function mapQuotaError(err) {
  if (
    err &&
    (err.name === "QuotaExceededError" ||
      err.code === 22 ||
      err.code === 1014)
  ) {
    return { ok: false, code: "storage_quota_exceeded" };
  }
  return { ok: false, code: err?.message || "storage_error" };
}

export async function getStorageEstimate() {
  let persisted = false;
  let usageBytes = 0;
  let quotaBytes = 0;
  try {
    if (navigator.storage?.persisted) {
      persisted = await navigator.storage.persisted();
    }
    if (navigator.storage?.estimate) {
      const est = await navigator.storage.estimate();
      usageBytes = Number(est?.usage || 0);
      quotaBytes = Number(est?.quota || 0);
    }
  } catch {
    // Ignore unsupported StorageManager API
  }
  return { persisted, usageBytes, quotaBytes };
}

export async function initOfflineStorage() {
  if (!isIndexedDbAvailable()) {
    return { ready: false, persisted: false, usageBytes: 0, quotaBytes: 0 };
  }
  try {
    await openDb();
    if (navigator.storage?.persist) {
      const already = await navigator.storage.persisted?.().catch(() => false);
      if (!already) {
        await navigator.storage.persist().catch(() => false);
      }
    }
    const est = await getStorageEstimate();
    return { ready: true, ...est };
  } catch {
    return { ready: false, persisted: false, usageBytes: 0, quotaBytes: 0 };
  }
}

async function getMeta(key) {
  if (!isIndexedDbAvailable()) return null;
  const row = await withStore(STORE_NAMES.METADATA, "readonly", (s) =>
    txRequest(s.get(key))
  );
  return row ? row.value : null;
}

async function setMeta(key, value) {
  if (!isIndexedDbAvailable()) return { ok: false, code: "indexeddb_unavailable" };
  try {
    await withStore(STORE_NAMES.METADATA, "readwrite", (s) =>
      txRequest(
        s.put({
          key,
          value,
          updated_at: new Date().toISOString(),
        })
      )
    );
    return { ok: true };
  } catch (err) {
    return mapQuotaError(err);
  }
}

async function deleteMeta(key) {
  if (!isIndexedDbAvailable()) return;
  await withStore(STORE_NAMES.METADATA, "readwrite", (s) =>
    txRequest(s.delete(key))
  ).catch(() => {});
}

// ---- Cached UI Locale Dictionaries (public translations only) ----

export async function saveCachedLocaleDictionary(langCode, dictionary) {
  if (!langCode || !dictionary || typeof dictionary !== "object") {
    return { ok: false, code: "invalid_locale_dictionary" };
  }
  return setMeta(`locale:${langCode}`, dictionary);
}

export async function loadCachedLocaleDictionary(langCode) {
  if (!langCode) return null;
  const cached = await getMeta(`locale:${langCode}`);
  return cached && typeof cached === "object" ? cached : null;
}

export async function listCachedLocaleCodes() {
  if (!isIndexedDbAvailable()) return [];
  try {
    const keys = await withStore(STORE_NAMES.METADATA, "readonly", (s) =>
      txRequest(s.getAllKeys())
    );
    return (keys || [])
      .filter((k) => typeof k === "string" && k.startsWith("locale:"))
      .map((k) => k.slice("locale:".length));
  } catch {
    return [];
  }
}

// ---- Account Context (never in localStorage) ----

export async function saveLocalAccountContext(user, shop, security = null) {
  if (!user || !shop) return;
  await setMeta("account_context", {
    user: {
      id: user.id,
      username: user.username,
      role: user.role,
    },
    shop: {
      id: shop.id,
      name: shop.name,
    },
    security: security || null,
    saved_at: new Date().toISOString(),
  });
}

export async function loadLocalAccountContext() {
  try {
    return await getMeta("account_context");
  } catch {
    return null;
  }
}

export async function clearLocalAccountContext() {
  await deleteMeta("account_context");
}

// ---- Local PIN Lock + Web Crypto Key Management ----

export async function getLocalLockStatus(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) {
    return { enabled: false, unlocked: true, webCryptoSupported: isWebCryptoSupported() };
  }
  const meta = await getMeta(`lock:${shopId}`).catch(() => null);
  const enabled = Boolean(meta && meta.enabled && meta.verifierB64 && meta.saltB64);
  const unlocked = !enabled || Boolean(getUnlockedShopKey(shopId));
  return {
    enabled,
    unlocked,
    webCryptoSupported: isWebCryptoSupported(),
  };
}

async function maybeEncryptPayload(shopId, obj) {
  const key = getUnlockedShopKey(shopId);
  if (!key) {
    return { encrypted: false, payload: obj };
  }
  const env = await encryptJson(key, obj);
  return { encrypted: true, payload: env };
}

async function maybeDecryptPayload(shopId, record) {
  if (!record) return null;
  if (!record.encrypted) {
    return record.payload;
  }
  const key = getUnlockedShopKey(shopId);
  if (!key) {
    throw new Error("local_lock_locked");
  }
  return decryptJson(key, record.payload);
}

// ---- Cached Reference Data (shop_id isolated) ----

export async function saveReferenceSlice(shopId, sliceName, data) {
  if (shopId == null || !isIndexedDbAvailable()) return { ok: false };
  const lockStatus = await getLocalLockStatus(shopId);
  if (lockStatus.enabled && !lockStatus.unlocked) {
    return { ok: false, code: "local_lock_locked" };
  }
  try {
    const encoded = await maybeEncryptPayload(shopId, data);
    await withStore(STORE_NAMES.REFERENCE, "readwrite", (s) =>
      txRequest(
        s.put({
          key: `${shopId}:${sliceName}`,
          shop_id: Number(shopId),
          slice: sliceName,
          encrypted: encoded.encrypted,
          payload: encoded.payload,
          updated_at: new Date().toISOString(),
        })
      )
    );
    await setMeta(`last_cached_at:${shopId}`, new Date().toISOString());
    return { ok: true };
  } catch (err) {
    return mapQuotaError(err);
  }
}

export async function loadReferenceSlice(shopId, sliceName) {
  if (shopId == null || !isIndexedDbAvailable()) return null;
  try {
    const rec = await withStore(STORE_NAMES.REFERENCE, "readonly", (s) =>
      txRequest(s.get(`${shopId}:${sliceName}`))
    );
    if (!rec || Number(rec.shop_id) !== Number(shopId)) return null;
    return await maybeDecryptPayload(shopId, rec);
  } catch (err) {
    if (err?.message === "local_lock_locked") {
      throw err;
    }
    return null;
  }
}

export async function loadAllReferenceSlices(shopId) {
  const sliceNames = [
    "customers",
    "todaySummary",
    "overviewData",
    "promisesData",
    "lostSalesData",
    "deliveriesData",
    "shopVocabulary",
    "languageExpansionList",
  ];
  const out = {};
  for (const name of sliceNames) {
    const val = await loadReferenceSlice(shopId, name);
    if (val !== null) {
      out[name] = val;
    }
  }
  out.lastSyncedAt = await getMeta(`last_cached_at:${shopId}`).catch(() => null);
  return out;
}

// ---- Offline Drafts ----

export async function putOfflineDraft(shopId, draft) {
  if (shopId == null || !isIndexedDbAvailable()) return { ok: false };
  const lockStatus = await getLocalLockStatus(shopId);
  if (lockStatus.enabled && !lockStatus.unlocked) {
    return { ok: false, code: "local_lock_locked" };
  }
  try {
    const encoded = await maybeEncryptPayload(shopId, draft.data || {});
    await withStore(STORE_NAMES.DRAFTS, "readwrite", (s) =>
      txRequest(
        s.put({
          id: draft.id,
          shop_id: Number(shopId),
          module: draft.module,
          status: draft.status || "saved_on_device",
          created_at: draft.created_at || new Date().toISOString(),
          encrypted: encoded.encrypted,
          payload: encoded.payload,
        })
      )
    );
    return { ok: true };
  } catch (err) {
    return mapQuotaError(err);
  }
}

export async function listOfflineDrafts(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) return [];
  const rows = await withStore(STORE_NAMES.DRAFTS, "readonly", (s) =>
    txRequest(s.index("shop_id").getAll(Number(shopId)))
  );
  const out = [];
  for (const r of rows || []) {
    if (Number(r.shop_id) !== Number(shopId)) continue;
    const data = await maybeDecryptPayload(shopId, r);
    out.push({
      id: r.id,
      shop_id: r.shop_id,
      module: r.module,
      status: r.status,
      created_at: r.created_at,
      data,
    });
  }
  return out;
}

export async function deleteOfflineDraft(shopId, draftId) {
  if (shopId == null || !isIndexedDbAvailable()) return;
  await withStore(STORE_NAMES.DRAFTS, "readwrite", async (s) => {
    const existing = await txRequest(s.get(draftId));
    if (existing && Number(existing.shop_id) === Number(shopId)) {
      await txRequest(s.delete(draftId));
    }
  }).catch(() => {});
}

// ---- Offline Audio Blobs ----

export async function putOfflineAudio(shopId, audioRec) {
  if (shopId == null || !isIndexedDbAvailable()) {
    return { ok: false, code: "indexeddb_unavailable" };
  }
  const lockStatus = await getLocalLockStatus(shopId);
  if (lockStatus.enabled && !lockStatus.unlocked) {
    return { ok: false, code: "local_lock_locked" };
  }
  try {
    const key = getUnlockedShopKey(shopId);
    const meta = {
      id: audioRec.id,
      shop_id: Number(shopId),
      filename: audioRec.filename || "voice-note.webm",
      mimeType: audioRec.mimeType || audioRec.blob?.type || "audio/webm",
      sizeBytes: Number(audioRec.sizeBytes || audioRec.blob?.size || 0),
      durationSeconds: Number(audioRec.durationSeconds || 0),
      language: audioRec.language || "en-IN",
      sttMode: audioRec.sttMode || "transcribe",
      status: audioRec.status || "awaiting_transcription",
      created_at: audioRec.created_at || new Date().toISOString(),
    };
    let storedBlob = audioRec.blob;
    let encrypted = false;
    if (key && audioRec.blob) {
      storedBlob = await encryptBlob(key, audioRec.blob);
      encrypted = true;
    }
    await withStore(STORE_NAMES.AUDIO, "readwrite", (s) =>
      txRequest(
        s.put({
          ...meta,
          encrypted,
          blob_data: storedBlob,
        })
      )
    );
    return { ok: true, id: meta.id, sizeBytes: meta.sizeBytes };
  } catch (err) {
    return mapQuotaError(err);
  }
}

export async function getOfflineAudio(shopId, audioId) {
  if (shopId == null || !isIndexedDbAvailable() || !audioId) return null;
  const rec = await withStore(STORE_NAMES.AUDIO, "readonly", (s) =>
    txRequest(s.get(audioId))
  );
  if (!rec || Number(rec.shop_id) !== Number(shopId)) return null;
  let blob = null;
  if (rec.encrypted) {
    const key = getUnlockedShopKey(shopId);
    if (!key) throw new Error("local_lock_locked");
    blob = await decryptBlob(key, rec.blob_data);
  } else {
    blob = rec.blob_data;
  }
  return {
    id: rec.id,
    shop_id: rec.shop_id,
    filename: rec.filename,
    mimeType: rec.mimeType,
    sizeBytes: rec.sizeBytes,
    durationSeconds: rec.durationSeconds,
    language: rec.language,
    sttMode: rec.sttMode,
    status: rec.status,
    created_at: rec.created_at,
    blob,
  };
}

export async function listOfflineAudio(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) return [];
  const rows = await withStore(STORE_NAMES.AUDIO, "readonly", (s) =>
    txRequest(s.index("shop_id").getAll(Number(shopId)))
  );
  return (rows || [])
    .filter((r) => Number(r.shop_id) === Number(shopId))
    .map((r) => ({
      id: r.id,
      shop_id: r.shop_id,
      filename: r.filename,
      mimeType: r.mimeType,
      sizeBytes: r.sizeBytes,
      durationSeconds: r.durationSeconds,
      language: r.language,
      sttMode: r.sttMode,
      status: r.status,
      created_at: r.created_at,
    }));
}

export async function deleteOfflineAudio(shopId, audioId) {
  if (shopId == null || !isIndexedDbAvailable() || !audioId) return;
  await withStore(STORE_NAMES.AUDIO, "readwrite", async (s) => {
    const existing = await txRequest(s.get(audioId));
    if (existing && Number(existing.shop_id) === Number(shopId)) {
      await txRequest(s.delete(audioId));
    }
  }).catch(() => {});
}

export async function purgeExpiredAudio(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) return;
  const now = Date.now();
  const rows = await listOfflineAudio(shopId).catch(() => []);
  for (const r of rows) {
    const age = now - new Date(r.created_at).getTime();
    if (age > AUDIO_RETENTION_MS && r.status === "processed") {
      await deleteOfflineAudio(shopId, r.id);
    }
  }
}

// ---- Sync Queue ----

export async function enqueueSyncItem(shopId, item) {
  if (shopId == null || !isIndexedDbAvailable()) {
    return { ok: false, code: "indexeddb_unavailable" };
  }
  const lockStatus = await getLocalLockStatus(shopId);
  if (lockStatus.enabled && !lockStatus.unlocked) {
    return { ok: false, code: "local_lock_locked" };
  }
  try {
    const sensitiveBody = {
      payload: item.payload || null,
      conflict_data: item.conflict_data || null,
      interpret_result: item.interpret_result || null,
      transcript: item.transcript || null,
      summary: item.summary || "",
    };
    const encoded = await maybeEncryptPayload(shopId, sensitiveBody);
    const record = {
      client_request_id: item.client_request_id,
      shop_id: Number(shopId),
      operation_type: item.operation_type,
      module: item.module || "khata",
      audio_id: item.audio_id || null,
      audio_size_bytes: Number(item.audio_size_bytes || 0),
      language: item.language || "en-IN",
      status: item.status || "waiting_for_connection",
      retry_count: Number(item.retry_count || 0),
      next_retry_at: item.next_retry_at || 0,
      last_error: item.last_error || "",
      last_error_code: item.last_error_code || "",
      depends_on: item.depends_on || null,
      created_at: item.created_at || new Date().toISOString(),
      synced_at: item.synced_at || null,
      encrypted: encoded.encrypted,
      payload: encoded.payload,
    };
    await withStore(STORE_NAMES.QUEUE, "readwrite", (s) => txRequest(s.put(record)));
    return { ok: true, item: { ...record, ...sensitiveBody } };
  } catch (err) {
    return mapQuotaError(err);
  }
}

export async function updateSyncItem(shopId, clientRequestId, patch) {
  const existing = await getSyncItem(shopId, clientRequestId);
  if (!existing) return { ok: false, code: "not_found" };
  return enqueueSyncItem(shopId, { ...existing, ...patch });
}

export async function getSyncItem(shopId, clientRequestId) {
  if (shopId == null || !isIndexedDbAvailable() || !clientRequestId) return null;
  const rec = await withStore(STORE_NAMES.QUEUE, "readonly", (s) =>
    txRequest(s.get(clientRequestId))
  );
  if (!rec || Number(rec.shop_id) !== Number(shopId)) return null;
  const body = await maybeDecryptPayload(shopId, rec);
  return {
    client_request_id: rec.client_request_id,
    shop_id: rec.shop_id,
    operation_type: rec.operation_type,
    module: rec.module,
    audio_id: rec.audio_id,
    audio_size_bytes: rec.audio_size_bytes,
    language: rec.language,
    status: rec.status,
    retry_count: rec.retry_count,
    next_retry_at: rec.next_retry_at,
    last_error: rec.last_error,
    last_error_code: rec.last_error_code,
    depends_on: rec.depends_on,
    created_at: rec.created_at,
    synced_at: rec.synced_at,
    payload: body?.payload || null,
    conflict_data: body?.conflict_data || null,
    interpret_result: body?.interpret_result || null,
    transcript: body?.transcript || null,
    summary: body?.summary || "",
  };
}

export async function listSyncItems(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) return [];
  const rows = await withStore(STORE_NAMES.QUEUE, "readonly", (s) =>
    txRequest(s.index("shop_id").getAll(Number(shopId)))
  );
  const out = [];
  for (const rec of rows || []) {
    if (Number(rec.shop_id) !== Number(shopId)) continue;
    const body = await maybeDecryptPayload(shopId, rec);
    out.push({
      client_request_id: rec.client_request_id,
      shop_id: rec.shop_id,
      operation_type: rec.operation_type,
      module: rec.module,
      audio_id: rec.audio_id,
      audio_size_bytes: rec.audio_size_bytes,
      language: rec.language,
      status: rec.status,
      retry_count: rec.retry_count,
      next_retry_at: rec.next_retry_at,
      last_error: rec.last_error,
      last_error_code: rec.last_error_code,
      depends_on: rec.depends_on,
      created_at: rec.created_at,
      synced_at: rec.synced_at,
      payload: body?.payload || null,
      conflict_data: body?.conflict_data || null,
      interpret_result: body?.interpret_result || null,
      transcript: body?.transcript || null,
      summary: body?.summary || "",
    });
  }
  out.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  return out;
}

export async function deleteSyncItem(shopId, clientRequestId) {
  if (shopId == null || !isIndexedDbAvailable() || !clientRequestId) return;
  const item = await getSyncItem(shopId, clientRequestId).catch(() => null);
  if (item?.audio_id) {
    await deleteOfflineAudio(shopId, item.audio_id);
  }
  await withStore(STORE_NAMES.QUEUE, "readwrite", async (s) => {
    const existing = await txRequest(s.get(clientRequestId));
    if (existing && Number(existing.shop_id) === Number(shopId)) {
      await txRequest(s.delete(clientRequestId));
    }
  }).catch(() => {});
}

export async function countPendingSyncItems(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) return 0;
  try {
    const rows = await withStore(STORE_NAMES.QUEUE, "readonly", (s) =>
      txRequest(s.index("shop_id").getAll(Number(shopId)))
    );
    return (rows || []).filter(
      (r) => Number(r.shop_id) === Number(shopId) && r.status !== "synced"
    ).length;
  } catch {
    return 0;
  }
}

// ---- PIN Lock Enable / Unlock / Remove & Re-encryption ----

async function reencryptShopStores(shopId, targetKey) {
  // Read all plaintext/currently-unlocked records first while previous key (if any) is active
  const slices = {};
  const refRows = await withStore(STORE_NAMES.REFERENCE, "readonly", (s) =>
    txRequest(s.index("shop_id").getAll(Number(shopId)))
  );
  for (const r of refRows || []) {
    if (Number(r.shop_id) === Number(shopId)) {
      slices[r.slice] = await maybeDecryptPayload(shopId, r);
    }
  }
  const drafts = await listOfflineDrafts(shopId);
  const queueItems = await listSyncItems(shopId);
  const audioMetas = await listOfflineAudio(shopId);
  const audioRecords = [];
  for (const am of audioMetas) {
    const full = await getOfflineAudio(shopId, am.id);
    if (full) audioRecords.push(full);
  }

  // Switch active memory key to targetKey (or null if removing encryption)
  setUnlockedShopKey(shopId, targetKey);

  for (const [sliceName, val] of Object.entries(slices)) {
    await saveReferenceSlice(shopId, sliceName, val);
  }
  for (const d of drafts) {
    await putOfflineDraft(shopId, d);
  }
  for (const a of audioRecords) {
    await putOfflineAudio(shopId, a);
  }
  for (const q of queueItems) {
    await enqueueSyncItem(shopId, q);
  }
}

export async function configureLocalLockPin(shopId, pin) {
  const clean = String(pin || "").trim();
  if (!/^\d{4,8}$/.test(clean)) {
    return { ok: false, code: "invalid_pin" };
  }
  if (!isWebCryptoSupported()) {
    return { ok: false, code: "web_crypto_unavailable" };
  }
  const saltB64 = randomBytes(16);
  const { verifierB64, aesKey } = await deriveVerifierAndKey(clean, saltB64);
  await setMeta(`lock:${shopId}`, {
    enabled: true,
    saltB64,
    verifierB64,
    updated_at: new Date().toISOString(),
  });
  await reencryptShopStores(shopId, aesKey);
  return { ok: true };
}

export async function verifyLocalLockPin(shopId, pin) {
  const meta = await getMeta(`lock:${shopId}`);
  if (!meta || !meta.enabled) {
    return { ok: true };
  }
  const { verifierB64, aesKey } = await deriveVerifierAndKey(
    String(pin || "").trim(),
    meta.saltB64
  );
  if (verifierB64 !== meta.verifierB64) {
    return { ok: false, code: "invalid_pin" };
  }
  setUnlockedShopKey(shopId, aesKey);
  return { ok: true };
}

export async function removeLocalLockPin(shopId) {
  const status = await getLocalLockStatus(shopId);
  if (status.enabled && !status.unlocked) {
    return { ok: false, code: "local_lock_locked" };
  }
  await reencryptShopStores(shopId, null);
  await deleteMeta(`lock:${shopId}`);
  return { ok: true };
}

export async function wipeShopLocalData(shopId) {
  if (shopId == null || !isIndexedDbAvailable()) return;
  const stores = [
    STORE_NAMES.DRAFTS,
    STORE_NAMES.AUDIO,
    STORE_NAMES.QUEUE,
    STORE_NAMES.REFERENCE,
  ];
  for (const name of stores) {
    await withStore(name, "readwrite", async (s) => {
      const idx = s.index("shop_id");
      const rows = await txRequest(idx.getAll(Number(shopId)));
      for (const r of rows || []) {
        const keyVal = r[s.keyPath];
        if (keyVal !== undefined) {
          await txRequest(s.delete(keyVal));
        }
      }
    }).catch(() => {});
  }
  await deleteMeta(`lock:${shopId}`);
  await deleteMeta(`last_cached_at:${shopId}`);
  setUnlockedShopKey(shopId, null);
}
