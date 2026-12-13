/**
 * Offline-first Synchronisation Engine (js/sync-engine.js).
 *
 * Processes queued offline drafts, mutations, and recorded audio notes when
 * connectivity returns, enforcing idempotency, conflict detection (409),
 * explicit user Parchi confirmation for transcribed audio, and exponential backoff.
 */

import {
  ApiError,
  addShopVocabularyTerm,
  createDelivery,
  createEntry,
  createLostSale,
  createPromise,
  fulfilPromise,
  interpretVoice,
  transcribeVoiceAudio,
} from "./api.js";
import {
  deleteOfflineAudio,
  deleteOfflineDraft,
  getOfflineAudio,
  listSyncItems,
  updateSyncItem,
} from "./offline-db.js";
import { requestBackgroundSync } from "./pwa.js";

const MAX_AUTO_RETRIES = 5;
const DATA_SAVER_DEFER_AUDIO_BYTES = 40 * 1024;

let syncInFlight = null;
let backoffTimerId = null;

export function clearSyncBackoffTimer() {
  if (backoffTimerId !== null) {
    window.clearTimeout(backoffTimerId);
    backoffTimerId = null;
  }
}

function computeBackoffMs(retryCount) {
  const base = Math.min(60_000, 1_500 * Math.pow(2, Math.max(0, retryCount)));
  const jitter = Math.floor(Math.random() * 750);
  return base + jitter;
}

function isNetworkOrTransientError(err) {
  if (!err) return true;
  if (err.status === 0) return true;
  if (err.status >= 500 && err.status < 600) return true;
  return err.code === "server_unreachable" || err.code === "stt_timeout" || err.code === "stt_unavailable";
}

async function processSingleItem(shopId, item, { manual, dataSaverMode }) {
  const cid = item.client_request_id;
  if (
    item.operation_type === "offline_voice_note" &&
    dataSaverMode &&
    !manual &&
    Number(item.audio_size_bytes || 0) > DATA_SAVER_DEFER_AUDIO_BYTES
  ) {
    return { outcome: "deferred" };
  }

  await updateSyncItem(shopId, cid, { status: "synchronising", last_error: "" });

  try {
    if (item.operation_type === "create_entry") {
      await createEntry({
        ...item.payload,
        client_request_id: cid,
      });
      await updateSyncItem(shopId, cid, {
        status: "synced",
        synced_at: new Date().toISOString(),
        last_error: "",
        last_error_code: "",
        conflict_data: null,
      });
      await deleteOfflineDraft(shopId, cid);
      return { outcome: "synced" };
    }

    if (item.operation_type === "create_promise") {
      await createPromise({
        ...item.payload,
        client_request_id: cid,
      });
      await updateSyncItem(shopId, cid, {
        status: "synced",
        synced_at: new Date().toISOString(),
        last_error: "",
        last_error_code: "",
      });
      await deleteOfflineDraft(shopId, cid);
      return { outcome: "synced" };
    }

    if (item.operation_type === "fulfil_promise") {
      const raw = item.payload || {};
      const inner = raw.body && typeof raw.body === "object" ? raw.body : raw;
      const { commitment_id: _cid, body: _b, ...fulfilBody } = inner;
      await fulfilPromise(raw.commitment_id, {
        ...fulfilBody,
        client_request_id: cid,
      });
      await updateSyncItem(shopId, cid, {
        status: "synced",
        synced_at: new Date().toISOString(),
        last_error: "",
        last_error_code: "",
        conflict_data: null,
      });
      await deleteOfflineDraft(shopId, cid);
      return { outcome: "synced" };
    }

    if (item.operation_type === "create_lost_sale") {
      await createLostSale({
        ...item.payload,
        client_request_id: cid,
      });
      await updateSyncItem(shopId, cid, {
        status: "synced",
        synced_at: new Date().toISOString(),
        last_error: "",
        last_error_code: "",
      });
      await deleteOfflineDraft(shopId, cid);
      return { outcome: "synced" };
    }

    if (item.operation_type === "create_delivery") {
      await createDelivery({
        ...item.payload,
        client_request_id: cid,
      });
      await updateSyncItem(shopId, cid, {
        status: "synced",
        synced_at: new Date().toISOString(),
        last_error: "",
        last_error_code: "",
      });
      await deleteOfflineDraft(shopId, cid);
      return { outcome: "synced" };
    }

    if (item.operation_type === "add_vocabulary") {
      await addShopVocabularyTerm(item.payload || {});
      await updateSyncItem(shopId, cid, {
        status: "synced",
        synced_at: new Date().toISOString(),
        last_error: "",
        last_error_code: "",
      });
      return { outcome: "synced" };
    }

    if (item.operation_type === "offline_voice_note") {
      const audioRec = await getOfflineAudio(shopId, item.audio_id);
      if (!audioRec || !audioRec.blob) {
        await updateSyncItem(shopId, cid, {
          status: "sync_failed",
          last_error: "Audio clip unavailable on this device.",
          last_error_code: "empty_audio",
        });
        return { outcome: "failed" };
      }

      const sttRes = await transcribeVoiceAudio({
        blob: audioRec.blob,
        filename: audioRec.filename,
        language: audioRec.language || item.language || "en-IN",
        mode: audioRec.sttMode || "transcribe",
        durationSeconds: audioRec.durationSeconds,
        clientRequestId: cid,
      });
      const transcript = String(sttRes?.transcript || "").trim();
      if (!transcript) {
        await updateSyncItem(shopId, cid, {
          status: "requires_attention",
          transcript: "",
          last_error: "No clear speech recognized in recording.",
          last_error_code: "no_speech",
        });
        return { outcome: "attention" };
      }

      const interpretRes = await interpretVoice({
        text: transcript,
        alternatives: [],
        language: audioRec.language || item.language || "en-IN",
        expecting: "command",
      });

      // Never auto-save transcribed speech financially: hold for shopkeeper Parchi confirmation
      await updateSyncItem(shopId, cid, {
        status: "awaiting_confirmation",
        transcript,
        interpret_result: interpretRes,
        last_error: "",
        last_error_code: "",
      });
      return { outcome: "awaiting_confirmation" };
    }

    if (item.operation_type === "offline_typed_text") {
      const text = String(item.payload?.text || "").trim();
      const interpretRes = await interpretVoice({
        text,
        alternatives: [],
        language: item.language || "en-IN",
        expecting: "command",
      });
      await updateSyncItem(shopId, cid, {
        status: "awaiting_confirmation",
        transcript: text,
        interpret_result: interpretRes,
        last_error: "",
        last_error_code: "",
      });
      return { outcome: "awaiting_confirmation" };
    }

    return { outcome: "skipped" };
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      await updateSyncItem(shopId, cid, {
        status: "waiting_for_connection",
        last_error_code: "session_expired",
      });
      return { outcome: "auth_required" };
    }

    if (err instanceof ApiError && (err.status === 409 || err.code === "sync_conflict")) {
      await updateSyncItem(shopId, cid, {
        status: "requires_attention",
        last_error: err.message,
        last_error_code: "sync_conflict",
        conflict_data: err.details || null,
      });
      return { outcome: "attention" };
    }

    if (err instanceof ApiError && err.status >= 400 && err.status < 500 && !isNetworkOrTransientError(err)) {
      await updateSyncItem(shopId, cid, {
        status: "requires_attention",
        last_error: err.message || err.messageKey,
        last_error_code: err.code || "validation_error",
      });
      return { outcome: "attention" };
    }

    const nextRetryCount = Number(item.retry_count || 0) + 1;
    const exceeded = nextRetryCount >= MAX_AUTO_RETRIES;
    const delayMs = computeBackoffMs(nextRetryCount);
    await updateSyncItem(shopId, cid, {
      status: exceeded ? "sync_failed" : "waiting_for_connection",
      retry_count: nextRetryCount,
      next_retry_at: Date.now() + delayMs,
      last_error: err?.message || "Network unavailable",
      last_error_code: err?.code || "server_unreachable",
    });
    return { outcome: exceeded ? "failed" : "retry", delayMs };
  }
}

export async function completeQueuedConfirmation(shopId, clientRequestId) {
  if (shopId == null || !clientRequestId) return;
  const items = await listSyncItems(shopId).catch(() => []);
  const target = items.find((it) => it.client_request_id === clientRequestId);
  if (!target) return;
  await updateSyncItem(shopId, clientRequestId, {
    status: "synced",
    synced_at: new Date().toISOString(),
    last_error: "",
    last_error_code: "",
  });
  if (target.audio_id) {
    await deleteOfflineAudio(shopId, target.audio_id);
  }
}

export async function runSyncCycle({
  shopId,
  manual = false,
  reason = "auto",
  dataSaverMode = false,
  isOnline = true,
  onProgress,
  onComplete,
  onAuthExpired,
} = {}) {
  if (shopId == null || (!isOnline && !manual)) {
    return { syncedCount: 0, attentionCount: 0, awaitingConfirmCount: 0, failedCount: 0 };
  }
  if (syncInFlight) {
    return syncInFlight;
  }

  clearSyncBackoffTimer();

  syncInFlight = (async () => {
    let syncedCount = 0;
    let attentionCount = 0;
    let awaitingConfirmCount = 0;
    let failedCount = 0;
    let earliestRetryDelay = null;
    let stoppedOnAuth = false;

    try {
      const items = await listSyncItems(shopId);
      const statusMap = new Map(items.map((it) => [it.client_request_id, it.status]));
      const ordered = [...items].sort((a, b) =>
        String(a.created_at).localeCompare(String(b.created_at))
      );

      const now = Date.now();
      for (const item of ordered) {
        const st = item.status;
        const eligible =
          st === "waiting_for_connection" ||
          st === "awaiting_transcription" ||
          (manual && (st === "sync_failed" || st === "synchronising"));

        if (!eligible) continue;
        if (!manual && item.next_retry_at && now < item.next_retry_at) {
          const wait = item.next_retry_at - now;
          earliestRetryDelay = earliestRetryDelay === null ? wait : Math.min(earliestRetryDelay, wait);
          continue;
        }
        if (item.depends_on && statusMap.get(item.depends_on) !== "synced") {
          continue;
        }

        onProgress?.(item);
        const res = await processSingleItem(shopId, item, { manual, dataSaverMode });
        if (res.outcome === "synced") {
          syncedCount += 1;
          statusMap.set(item.client_request_id, "synced");
        } else if (res.outcome === "attention") {
          attentionCount += 1;
        } else if (res.outcome === "awaiting_confirmation") {
          awaitingConfirmCount += 1;
        } else if (res.outcome === "failed") {
          failedCount += 1;
        } else if (res.outcome === "retry") {
          const d = res.delayMs || 4_000;
          earliestRetryDelay = earliestRetryDelay === null ? d : Math.min(earliestRetryDelay, d);
        } else if (res.outcome === "auth_required") {
          stoppedOnAuth = true;
          onAuthExpired?.();
          break;
        }
      }

      if (earliestRetryDelay !== null && !stoppedOnAuth && isOnline) {
        requestBackgroundSync("khata-sync-queue");
        backoffTimerId = window.setTimeout(() => {
          backoffTimerId = null;
          runSyncCycle({
            shopId,
            manual: false,
            reason: "backoff",
            dataSaverMode,
            isOnline: typeof navigator !== "undefined" ? navigator.onLine !== false : true,
            onProgress,
            onComplete,
            onAuthExpired,
          });
        }, earliestRetryDelay);
      }

      const summary = {
        reason,
        syncedCount,
        attentionCount,
        awaitingConfirmCount,
        failedCount,
        stoppedOnAuth,
      };
      onComplete?.(summary);
      return summary;
    } finally {
      syncInFlight = null;
    }
  })();

  return syncInFlight;
}
