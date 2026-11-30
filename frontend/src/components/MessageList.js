"use client";

import { useEffect, useRef } from "react";
import ChatMessage from "./ChatMessage";

/** The scrolling list of messages; keeps the newest one in view as it streams. */
export default function MessageList({
  messages,
  hasCustomBackground,
  savedJobIds,
  onToggleSaveJob,
  onDecideApproval,
  approvalBusy,
}) {
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div className="py-4">
      {messages.map((m, i) => (
        <ChatMessage
          key={i}
          role={m.role}
          content={m.content}
          attachments={m.attachments}
          jobs={m.jobs}
          jobsCount={m.jobsCount}
          jobsPageSize={m.jobsPageSize}
          approval={m.approval}
          onDecideApproval={onDecideApproval}
          approvalBusy={approvalBusy}
          onBusyBackground={hasCustomBackground}
          savedJobIds={savedJobIds}
          onToggleSaveJob={onToggleSaveJob}
        />
      ))}
      <div ref={bottomRef} />
    </div>
  );
}