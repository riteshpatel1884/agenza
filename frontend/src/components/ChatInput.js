"use client";

import { useEffect, useRef, useState } from "react";
import { uploadChatAttachment } from "../lib/api";

function ArrowUpIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 19V5M5 12l7-7 7 7" />
    </svg>
  );
}

function PaperclipIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M21.44 11.05l-9.19 9.19a5 5 0 0 1-7.07-7.07l9.19-9.19a3.5 3.5 0 0 1 4.95 4.95L10.13 17.1a2 2 0 0 1-2.83-2.83l8.49-8.48" />
    </svg>
  );
}

function FileTextIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6M16 13H8M16 17H8M10 9H8" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
      <path d="M18 6L6 18M6 6l12 12" />
    </svg>
  );
}

const MAX_FILES = 3;
const ACCEPT = ".pdf,.docx,.txt,.md,.csv,.json,.log";

/**
 * `getToken` is optional - pass the Clerk `getToken` function so files can be
 * attached. If it's omitted the paperclip button is simply hidden.
 *
 * Attaching a file uploads it to /chat/attachments, which extracts its text.
 * That text is kept here until the message is sent, then passed to
 * onSend(text, attachments) so the model actually receives it. (Your saved
 * resume for job matching is managed separately in Settings > Job Search.)
 */
export default function ChatInput({ onSend, disabled, getToken }) {
  const [value, setValue] = useState("");
  const textareaRef = useRef(null);
  const fileInputRef = useRef(null);

  const [attachments, setAttachments] = useState([]); // [{ id, filename, text, truncated }]
  const [uploading, setUploading] = useState(false);
  const [attachError, setAttachError] = useState("");

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [value]);

  const hasContent = value.trim().length > 0 || attachments.length > 0;
  const canSend = hasContent && !disabled && !uploading;

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!canSend) return;
    onSend(
      value.trim(),
      attachments.map(({ filename, text, truncated }) => ({ filename, text, truncated }))
    );
    setValue("");
    setAttachments([]);
    setAttachError("");
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  async function handleFileChange(e) {
    const files = Array.from(e.target.files || []);
    e.target.value = ""; // allow re-selecting the same file again later
    if (files.length === 0 || !getToken) return;

    const room = MAX_FILES - attachments.length;
    if (room <= 0) {
      setAttachError(`You can attach up to ${MAX_FILES} files per message.`);
      return;
    }

    setUploading(true);
    setAttachError("");
    try {
      const token = await getToken();
      const added = [];
      for (const file of files.slice(0, room)) {
        try {
          const data = await uploadChatAttachment(token, file);
          added.push({
            id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            filename: data.filename || file.name,
            text: data.text,
            truncated: !!data.truncated,
          });
        } catch (err) {
          setAttachError(`${file.name}: ${err.message || "could not be read."}`);
        }
      }
      if (added.length) setAttachments((prev) => [...prev, ...added]);
      if (files.length > room) setAttachError(`Only ${MAX_FILES} files fit in one message.`);
    } finally {
      setUploading(false);
    }
  }

  function removeAttachment(id) {
    setAttachments((prev) => prev.filter((a) => a.id !== id));
    setAttachError("");
  }

  return (
    <form onSubmit={handleSubmit} className="mx-auto w-full max-w-2xl px-4 pb-4">
      {getToken && (
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPT}
          multiple
          onChange={handleFileChange}
          className="hidden"
        />
      )}

      {attachments.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {attachments.map((a) => (
            <div
              key={a.id}
              className="flex w-fit items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-elevated)] py-1 pl-2.5 pr-1.5 text-[12px] text-[var(--text-muted)]"
              title={a.truncated ? "Large file - only the first part will be read" : a.filename}
            >
              <FileTextIcon />
              <span className="max-w-[160px] truncate">{a.filename}</span>
              {a.truncated && <span className="text-[var(--text-faint)]">(partial)</span>}
              <button
                type="button"
                onClick={() => removeAttachment(a.id)}
                title="Remove attachment"
                className="flex h-4 w-4 items-center justify-center rounded-full text-[var(--text-faint)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <CloseIcon />
              </button>
            </div>
          ))}
        </div>
      )}

      {attachError && <p className="mb-1.5 text-[12px] text-[var(--danger)]">{attachError}</p>}

      <div className="rounded-2xl border border-[var(--border)] bg-[var(--bg-elevated)] px-4 py-3 shadow-[var(--shadow-elevated)] focus-within:border-[var(--accent)]">
        <textarea
          ref={textareaRef}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={attachments.length ? "Ask something about the file..." : "Message..."}
          rows={1}
          disabled={disabled}
          className="max-h-40 w-full resize-none bg-transparent text-[15px] leading-6 text-[var(--text-primary)] placeholder-[var(--text-faint)] outline-none"
        />
        <div className="mt-2 flex items-center justify-between">
          <div className="flex items-center gap-2">
            {getToken && (
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading || disabled || attachments.length >= MAX_FILES}
                title="Attach a file (PDF, DOCX, TXT, MD, CSV, JSON)"
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-50"
              >
                <PaperclipIcon />
              </button>
            )}
            <p className="hidden text-[12px] text-[var(--text-muted)] sm:block">
              {uploading ? "Reading your file…" : "Enter to send, Shift + Enter for a new line"}
            </p>
          </div>
          <button
            type="submit"
            disabled={!canSend}
            className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors ${
              canSend
                ? "bg-[var(--accent)] text-[var(--accent-contrast)] hover:bg-[var(--accent-hover)]"
                : "bg-[var(--border-soft)] text-[var(--text-faint)]"
            }`}
          >
            <ArrowUpIcon />
          </button>
        </div>
      </div>
    </form>
  );
}