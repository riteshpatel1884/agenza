const SUGGESTIONS = [
  "Search for job openings for me",
  "What can you help me with?",
];

/** The landing view of a brand-new chat: a headline and starter prompts. */
export default function EmptyChat({ onPick }) {
  return (
    <div className="flex h-full flex-col items-center justify-center px-4 text-center sm:px-6">
      <h1 className="text-[22px] font-medium tracking-tight text-[var(--text-primary)] sm:text-[26px]">
        What are you working on?
      </h1>
      <p className="mt-2 max-w-sm text-[14px] text-[var(--text-muted)]">
        Ask a question, paste something to work through, or pick a starting point below.
      </p>
      <div className="mt-6 flex max-w-lg flex-wrap justify-center gap-2">
        {SUGGESTIONS.map((s) => (
          <button
            key={s}
            onClick={() => onPick(s)}
            className="rounded-full border border-[var(--border)] bg-[var(--bg-elevated)] px-3.5 py-1.5 text-[13px] text-[var(--text-primary)] transition-colors hover:border-[var(--accent)] hover:bg-[var(--accent-soft)]"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  );
}