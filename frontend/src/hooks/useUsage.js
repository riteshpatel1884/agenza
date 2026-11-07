"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchUsage } from "../lib/api";

/**
 * The per-user hourly token budget. Mirrors the backend's rolling window (see
 * /usage in app.py): once tokens_used reaches the limit, `allowed` goes false and
 * the user is locked out of chat until secondsLeft counts down to 0 (a rolling
 * 1-hour cooldown, not a fixed clock time).
 *
 * Returns { usage, secondsLeft, chatLocked, refreshUsage }.
 * usage = { limit, tokens_used, allowed, seconds_until_reset, total_tokens_used }
 */
export default function useUsage(getToken) {
  const [usage, setUsage] = useState(null);
  const [secondsLeft, setSecondsLeft] = useState(0);

  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  const refreshUsage = useCallback(async () => {
    try {
      const token = await getTokenRef.current();
      const data = await fetchUsage(token);
      setUsage(data);
      setSecondsLeft(data.seconds_until_reset || 0);
    } catch {
      // Non-fatal - the usage pill just stays stale until the next refresh.
    }
  }, []);

  // Client-side ticking countdown so the "come back in X" message updates every
  // second instead of only when the backend is polled again. Once it hits 0 we
  // re-check with the server to confirm the window actually reset (tokens_used
  // only clears server-side, on the next request).
  useEffect(() => {
    if (!usage || usage.allowed || secondsLeft <= 0) return;
    const interval = setInterval(() => {
      setSecondsLeft((s) => {
        if (s <= 1) {
          refreshUsage();
          return 0;
        }
        return s - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [usage, secondsLeft <= 0, refreshUsage]);

  return { usage, secondsLeft, chatLocked: Boolean(usage && !usage.allowed), refreshUsage };
}