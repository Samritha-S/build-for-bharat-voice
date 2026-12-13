/**
 * Client-side Web Crypto helper for protecting sensitive cached shop records
 * and offline audio blobs under an optional shop PIN (js/local-crypto.js).
 *
 * Security note: Browser IndexedDB + Web Crypto protects casual shared-device access
 * behind an explicit PIN, but is never claimed equivalent to a server-side HSM/DB.
 */

const unlockedKeysByShop = new Map();
const PBKDF2_ITERATIONS = 120_000;

export function isWebCryptoSupported() {
  return Boolean(
    typeof window !== "undefined" &&
      window.crypto &&
      window.crypto.subtle &&
      typeof window.TextEncoder !== "undefined"
  );
}

function bytesToBase64(bytes) {
  let bin = "";
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  for (let i = 0; i < arr.length; i += 1) {
    bin += String.fromCharCode(arr[i]);
  }
  return window.btoa(bin);
}

function base64ToBytes(b64) {
  const bin = window.atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

export function randomBytes(len = 16) {
  const buf = new Uint8Array(len);
  window.crypto.getRandomValues(buf);
  return bytesToBase64(buf);
}

async function importPinMaterial(pin) {
  const enc = new window.TextEncoder().encode(String(pin));
  return window.crypto.subtle.importKey("raw", enc, "PBKDF2", false, [
    "deriveBits",
    "deriveKey",
  ]);
}

export async function deriveVerifierAndKey(pin, saltB64) {
  if (!isWebCryptoSupported()) {
    throw new Error("web_crypto_unavailable");
  }
  const saltBytes = base64ToBytes(saltB64);
  const baseKey = await importPinMaterial(pin);

  // Derive 512 bits: first 256 bits = verifier hash, second 256 bits = AES-GCM raw key
  const bits = await window.crypto.subtle.deriveBits(
    {
      name: "PBKDF2",
      salt: saltBytes,
      iterations: PBKDF2_ITERATIONS,
      hash: "SHA-256",
    },
    baseKey,
    512
  );
  const all = new Uint8Array(bits);
  const verifierBytes = all.slice(0, 32);
  const aesRaw = all.slice(32, 64);

  const aesKey = await window.crypto.subtle.importKey(
    "raw",
    aesRaw,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"]
  );

  return {
    verifierB64: bytesToBase64(verifierBytes),
    aesKey,
  };
}

export function setUnlockedShopKey(shopId, aesKey) {
  if (shopId == null) return;
  if (aesKey) {
    unlockedKeysByShop.set(String(shopId), aesKey);
  } else {
    unlockedKeysByShop.delete(String(shopId));
  }
}

export function getUnlockedShopKey(shopId) {
  if (shopId == null) return null;
  return unlockedKeysByShop.get(String(shopId)) || null;
}

export function clearAllUnlockedShopKeys() {
  unlockedKeysByShop.clear();
}

export async function encryptBytes(aesKey, plainBytes) {
  const iv = new Uint8Array(12);
  window.crypto.getRandomValues(iv);
  const cipherBuf = await window.crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    aesKey,
    plainBytes
  );
  return {
    encrypted: true,
    v: 1,
    iv: bytesToBase64(iv),
    ct: bytesToBase64(new Uint8Array(cipherBuf)),
  };
}

export async function decryptBytes(aesKey, envelope) {
  if (!envelope || !envelope.encrypted || !envelope.iv || !envelope.ct) {
    return null;
  }
  const iv = base64ToBytes(envelope.iv);
  const ct = base64ToBytes(envelope.ct);
  const plainBuf = await window.crypto.subtle.decrypt(
    { name: "AES-GCM", iv },
    aesKey,
    ct
  );
  return new Uint8Array(plainBuf);
}

export async function encryptJson(aesKey, obj) {
  const plainBytes = new window.TextEncoder().encode(JSON.stringify(obj));
  return encryptBytes(aesKey, plainBytes);
}

export async function decryptJson(aesKey, envelope) {
  const bytes = await decryptBytes(aesKey, envelope);
  if (!bytes) return null;
  const text = new window.TextDecoder().decode(bytes);
  return JSON.parse(text);
}

export async function encryptBlob(aesKey, blob) {
  const buf = await blob.arrayBuffer();
  const env = await encryptBytes(aesKey, new Uint8Array(buf));
  return {
    ...env,
    mimeType: blob.type || "audio/webm",
  };
}

export async function decryptBlob(aesKey, envelope) {
  const bytes = await decryptBytes(aesKey, envelope);
  if (!bytes) return null;
  return new Blob([bytes], { type: envelope.mimeType || "audio/webm" });
}
