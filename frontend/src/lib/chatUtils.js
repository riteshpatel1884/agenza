/** Formats seconds as m:ss for the "chat unlocks in ..." message. */
export function formatCountdown(totalSeconds) {
  const s = Math.max(0, totalSeconds || 0);
  const minutes = Math.floor(s / 60);
  const seconds = s % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

/** A fresh id for a new conversation thread. */
export function makeThreadId() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `thread-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}