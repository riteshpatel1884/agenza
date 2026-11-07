"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  getDigest,
  saveDigest,
  deleteDigest,
  sendTestDigest,
  resendDigestConfirmation,
} from "../lib/api";

const INPUT_CLS =
  "w-full rounded-lg border border-[var(--border)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)] disabled:opacity-50";
const LABEL_CLS = "mb-1 block text-[12px] font-medium text-[var(--text-primary)]";
const PRIMARY_BTN =
  "rounded-lg bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-[var(--accent-contrast)] transition-colors hover:bg-[var(--accent-hover)] disabled:opacity-50";
const SECONDARY_BTN =
  "rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50";

function MailIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="M22 7l-10 6L2 7" />
    </svg>
  );
}

function browserTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function timeZoneOptions(current) {
  let zones = [];
  try {
    zones = Intl.supportedValuesOf("timeZone");
  } catch {
    // Older browsers: fall back to just the current + UTC.
  }
  return [...new Set([...zones, "UTC", current].filter(Boolean))].sort();
}

const BLANK_FORM = { to_email: "", send_time: "09:00", timezone: "UTC", max_jobs: 10, enabled: true };

function formFromServer(data) {
  return {
    to_email: data.to_email || "",
    send_time: data.send_time || "09:00",
    timezone: data.timezone || browserTimeZone(),
    max_jobs: data.max_jobs || 10,
    enabled: data.enabled !== false,
  };
}

export default function DigestSettings({ getToken }) {
  const [loaded, setLoaded] = useState(false);
  const [server, setServer] = useState(null); // last response from the backend
  const [form, setForm] = useState(BLANK_FORM);
  const [busy, setBusy] = useState(""); // "save" | "test" | "resend" | "remove" | ""
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  // getToken's identity can change between renders; keep the latest in a ref so
  // the load effect below runs exactly once per time this tab is opened.
  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const token = await getTokenRef.current();
        const data = await getDigest(token);
        if (cancelled) return;
        setServer(data);
        setForm(data.configured ? formFromServer(data) : { ...BLANK_FORM, timezone: browserTimeZone() });
      } catch (e) {
        if (!cancelled) setError(e.message || "Could not load your daily email settings.");
      } finally {
        if (!cancelled) setLoaded(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const configured = !!server?.configured;
  const confirmed = !!server?.email_confirmed;
  const zones = useMemo(() => timeZoneOptions(form.timezone), [form.timezone]);
  const jobCounts = useMemo(() => {
    const min = server?.min_jobs ?? 3;
    const max = server?.max_jobs_limit ?? 20;
    const base = [5, 10, 15, 20].filter((n) => n >= min && n <= max);
    return [...new Set([...base, Number(form.max_jobs)])].sort((a, b) => a - b);
  }, [server, form.max_jobs]);

  // Has the user changed anything that isn't saved yet? ("Send test" uses the
  // SAVED settings, so it's disabled until they save.)
  const dirty = useMemo(() => {
    if (!configured) return true;
    return (
      form.to_email.trim().toLowerCase() !== (server.to_email || "") ||
      form.send_time !== server.send_time ||
      form.timezone !== server.timezone ||
      Number(form.max_jobs) !== Number(server.max_jobs) ||
      form.enabled !== server.enabled
    );
  }, [form, server, configured]);

  const update = (patch) => {
    setForm((f) => ({ ...f, ...patch }));
    setNote("");
    setError("");
  };

  async function run(kind, fn) {
    setBusy(kind);
    setError("");
    setNote("");
    try {
      const token = await getTokenRef.current();
      await fn(token);
    } catch (e) {
      setError(e.message || "Something went wrong. Please try again.");
    } finally {
      setBusy("");
    }
  }

  const handleSave = (e) => {
    e.preventDefault();
    run("save", async (token) => {
      const data = await saveDigest(token, { ...form, to_email: form.to_email.trim(), max_jobs: Number(form.max_jobs) });
      setServer(data);
      setForm(formFromServer(data));
      if (data.confirmation_error) {
        setError(`Saved, but the confirmation email could not be sent: ${data.confirmation_error}`);
      } else if (data.confirmation_sent) {
        setNote(`Saved. We emailed a confirmation link to ${data.to_email} - click it to start receiving your daily jobs.`);
      } else if (!data.email_confirmed) {
        setNote(`Saved. Still waiting for you to confirm ${data.to_email}.`);
      } else {
        setNote("Saved.");
      }
    });
  };

  const handleTest = () =>
    run("test", async (token) => {
      const data = await sendTestDigest(token);
      setNote(`Test email sent with ${data.jobs} job${data.jobs === 1 ? "" : "s"} - check your inbox (and spam folder).`);
    });

  const handleResend = () =>
    run("resend", async (token) => {
      await resendDigestConfirmation(token);
      setNote("Confirmation email sent again.");
    });

  const handleRemove = () => {
    if (!window.confirm("Remove your daily email? You will stop receiving it.")) return;
    run("remove", async (token) => {
      const data = await deleteDigest(token);
      setServer(data);
      setForm({ ...BLANK_FORM, timezone: browserTimeZone() });
      setNote("Daily email removed.");
    });
  };

  return (
    <div>
      <p className="mb-3 flex items-start gap-2 text-[13px] text-[var(--text-muted)]">
        <span className="mt-0.5 text-[var(--text-faint)]">
          <MailIcon />
        </span>
        Get your best new job matches by email every day, at the time you choose. It uses the same search and
        ranking as the chat, and never repeats a job it already sent you.
      </p>

      {!loaded && !error && <p className="text-[13px] text-[var(--text-muted)]">Loading…</p>}

      {loaded && server && !server.email_service_ready && (
        <p className="mb-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[12.5px] text-[var(--text-primary)]">
          Email sending is not set up on this server yet, so the daily email cannot be turned on.
        </p>
      )}

      {loaded && server && !server.has_job_preferences && (
        <p className="mb-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[12.5px] text-[var(--text-primary)]">
          Save a role under Job Search (or upload a resume) first - otherwise there is nothing to search for.
        </p>
      )}

      {loaded && server && (
        <form onSubmit={handleSave} className="space-y-3">
          <div>
            <label className={LABEL_CLS}>Send to</label>
            <input
              type="email"
              required
              value={form.to_email}
              onChange={(e) => update({ to_email: e.target.value })}
              placeholder="you@example.com"
              className={INPUT_CLS}
            />
          </div>

          <div className="flex gap-3">
            <div className="w-32">
              <label className={LABEL_CLS}>Time</label>
              <input
                type="time"
                required
                value={form.send_time}
                onChange={(e) => update({ send_time: e.target.value })}
                className={INPUT_CLS}
              />
            </div>
            <div className="flex-1">
              <label className={LABEL_CLS}>Timezone</label>
              <select value={form.timezone} onChange={(e) => update({ timezone: e.target.value })} className={INPUT_CLS}>
                {zones.map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </select>
            </div>
            <div className="w-24">
              <label className={LABEL_CLS}>Jobs</label>
              <select value={form.max_jobs} onChange={(e) => update({ max_jobs: Number(e.target.value) })} className={INPUT_CLS}>
                {jobCounts.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <label className="flex items-center gap-2 text-[13px] text-[var(--text-primary)]">
            <input type="checkbox" checked={form.enabled} onChange={(e) => update({ enabled: e.target.checked })} />
            Send me a job email every day
          </label>

          {configured && (
            <div className="rounded-lg bg-[var(--bg-canvas)] px-3 py-2 text-[12.5px] text-[var(--text-muted)]">
              <div className="flex flex-wrap items-center gap-2">
                {confirmed ? (
                  <span className="font-medium text-emerald-500">Email confirmed</span>
                ) : (
                  <>
                    <span className="font-medium text-amber-500">Waiting for you to confirm this address</span>
                    <button type="button" onClick={handleResend} disabled={!!busy} className="underline disabled:opacity-50">
                      {busy === "resend" ? "Sending…" : "Resend email"}
                    </button>
                  </>
                )}
              </div>
              {server.last_status && (
                <div className="mt-1">
                  Last run: {server.last_status}
                  {server.last_sent_on ? ` (${server.last_sent_on})` : ""}
                </div>
              )}
            </div>
          )}

          {error && <p className="text-[12px] text-[var(--danger)]">{error}</p>}
          {note && <p className="text-[12px] text-[var(--text-muted)]">{note}</p>}

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button type="submit" disabled={!!busy || !dirty || !server.email_service_ready} className={PRIMARY_BTN}>
              {busy === "save" ? "Saving…" : configured ? "Save changes" : "Turn on daily email"}
            </button>
            {configured && (
              <>
                <button
                  type="button"
                  onClick={handleTest}
                  disabled={!!busy || dirty || !confirmed}
                  title={!confirmed ? "Confirm your email address first" : dirty ? "Save your changes first" : ""}
                  className={SECONDARY_BTN}
                >
                  {busy === "test" ? "Sending…" : "Send me a test"}
                </button>
                <button
                  type="button"
                  onClick={handleRemove}
                  disabled={!!busy}
                  className="ml-auto text-[12.5px] text-[var(--danger)] underline disabled:opacity-50"
                >
                  Remove
                </button>
              </>
            )}
          </div>
        </form>
      )}

      {loaded && !server && error && <p className="text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  );
}