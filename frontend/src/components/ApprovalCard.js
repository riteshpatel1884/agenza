"use client";

import { useState } from "react";

const FIELD_CLS =
  "w-full rounded-lg border border-[var(--border)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)] disabled:opacity-60";

function MailIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="M22 7l-10 6L2 7" />
    </svg>
  );
}

/**
 * Shown when the agent wants to email the user something and the run is PAUSED
 * waiting for a decision (human-in-the-loop, see send_email_to_me in agent.py).
 *
 * Nothing is sent until the user clicks "Send". They can edit the subject and
 * body first; the recipient is read-only because it is always the user's own
 * confirmed address, decided by the server.
 *
 * Props:
 *   approval   { to, subject, body } - what the agent drafted
 *   onDecide   ({ action: "approve" | "edit" | "reject", to, subject, body }) => void
 *   disabled   true while the decision is being processed (prevents double-clicks)
 */
export default function ApprovalCard({ approval, onDecide, disabled }) {
  const [subject, setSubject] = useState(approval.subject || "");
  const [body, setBody] = useState(approval.body || "");

  const edited = subject !== (approval.subject || "") || body !== (approval.body || "");
  const canSend = !disabled && subject.trim().length > 0 && body.trim().length > 0;

  const send = () => onDecide({ action: edited ? "edit" : "approve", to: approval.to, subject, body });
  const cancel = () => onDecide({ action: "reject", to: approval.to });

  return (
    <div
      role="group"
      aria-label="Approve email"
      className="mt-3 w-full max-w-2xl rounded-2xl border border-[var(--accent)]/40 bg-[var(--bg-elevated)] p-4"
    >
      <div className="mb-3 flex items-start gap-2">
        <span className="mt-0.5 text-[var(--accent)]">
          <MailIcon />
        </span>
        <div>
          <p className="text-[13.5px] font-semibold text-[var(--text-primary)]">Review before sending</p>
          <p className="text-[12px] text-[var(--text-muted)]">Nothing is sent until you approve. You can edit the text first.</p>
        </div>
      </div>

      <div className="space-y-2.5">
        <div>
          <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-muted)]" htmlFor="approval-to">
            To
          </label>
          <input id="approval-to" value={approval.to} readOnly disabled className={FIELD_CLS} />
        </div>
        <div>
          <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-muted)]" htmlFor="approval-subject">
            Subject
          </label>
          <input
            id="approval-subject"
            value={subject}
            maxLength={200}
            onChange={(e) => setSubject(e.target.value)}
            disabled={disabled}
            className={FIELD_CLS}
          />
        </div>
        <div>
          <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-muted)]" htmlFor="approval-body">
            Message
          </label>
          <textarea
            id="approval-body"
            value={body}
            maxLength={10000}
            rows={10}
            onChange={(e) => setBody(e.target.value)}
            disabled={disabled}
            className={`${FIELD_CLS} resize-y leading-6`}
          />
        </div>
      </div>

      <div className="mt-3.5 flex flex-wrap items-center justify-end gap-2">
        <button
          type="button"
          onClick={cancel}
          disabled={disabled}
          className="rounded-lg border border-[var(--border)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text-primary)] transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
        >
          Don&apos;t send
        </button>
        <button
          type="button"
          onClick={send}
          disabled={!canSend}
          className="rounded-lg bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-[var(--accent-contrast)] transition-colors hover:bg-[var(--accent-hover)] disabled:opacity-50"
        >
          {disabled ? "Sending…" : edited ? "Send edited email" : "Send email"}
        </button>
      </div>
    </div>
  );
}