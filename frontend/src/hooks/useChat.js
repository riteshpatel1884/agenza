"use client";

import { useCallback, useRef, useState } from "react";
import {
  fetchConversations,
  fetchHistory,
  streamChat,
  resumeChat,
  fetchPendingApproval,
  renameConversation,
  deleteConversation,
} from "../lib/api";
import { makeThreadId } from "../lib/chatUtils";

// Puts `approval` on the last assistant message (adding an empty one if the
// conversation doesn't end with the assistant), clearing it everywhere else.
function withSingleApproval(messages, approval) {
  const cleared = messages.map((m) => (m.approval ? { ...m, approval: undefined } : m));
  if (!approval) return cleared;

  const last = cleared[cleared.length - 1];
  if (last && last.role === "assistant") {
    return [...cleared.slice(0, -1), { ...last, approval }];
  }
  return [...cleared, { role: "assistant", content: "", approval }];
}

/**
 * Everything about the conversation itself: the sidebar list, the active thread,
 * its messages, streaming a reply, and the human-in-the-loop approval card.
 *
 * Approval flow: when the agent wants to email the user something, the server
 * pauses the run and sends an `approval` event; we attach it to the assistant
 * message so ChatMessage renders an ApprovalCard. `decideApproval` posts the
 * user's decision to /chat/resume and streams the rest into a new message. After
 * a resume we re-check with the server (reconcileApproval) so the card can never
 * be left on screen once the server no longer has anything waiting - which is
 * what stops a stale card from being clicked twice.
 *
 * Options:
 *   getToken      Clerk's getToken
 *   setErrorMsg   shared error banner setter (also used by other hooks)
 *   usage         current usage (a locked-out user can't send)
 *   refreshUsage  called when a reply finishes
 *   onSavedJob    called when the assistant bookmarks a job in chat
 */
export default function useChat({ getToken, setErrorMsg, usage, refreshUsage, onSavedJob }) {
  const [conversations, setConversations] = useState([]);
  const [threadId, setThreadId] = useState(() => makeThreadId());
  const [messages, setMessages] = useState([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [approvalBusy, setApprovalBusy] = useState(false);

  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;

  const hasPendingApproval = messages.some((m) => m.approval);

  const refreshConversations = useCallback(async () => {
    try {
      const token = await getTokenRef.current();
      const data = await fetchConversations(token);
      setConversations(data.conversations || []);
    } catch {
      // Non-fatal - the sidebar just stays empty/stale until the next refresh.
    }
  }, []);

  const updateLast = (patch) =>
    setMessages((prev) => {
      if (prev.length === 0) return prev;
      const updated = [...prev];
      const last = updated[updated.length - 1];
      updated[updated.length - 1] = typeof patch === "function" ? patch(last) : { ...last, ...patch };
      return updated;
    });

  // After a stream ends, a trailing assistant bubble that never received anything
  // (the request failed, or the run produced no text) would sit there as
  // bouncing dots forever - remove it.
  const dropEmptyTail = () =>
    setMessages((prev) => {
      const last = prev[prev.length - 1];
      const empty = last && last.role === "assistant" && !last.content && !last.jobs && !last.approval;
      return empty ? prev.slice(0, -1) : prev;
    });

  function streamHandlers(afterDone) {
    return {
      onToken: (t) => updateLast((last) => ({ ...last, content: last.content + t })),
      onJobs: (jobs, count, pageSize) => updateLast({ jobs, jobsCount: count, jobsPageSize: pageSize }),
      onSavedJob: (job) => onSavedJob?.(job),
      onApproval: (approval) => updateLast({ approval }),
      onError: (err) => setErrorMsg(err),
      onDone: () => {
        setIsStreaming(false);
        setApprovalBusy(false);
        dropEmptyTail();
        refreshConversations();
        refreshUsage?.();
        afterDone?.();
      },
    };
  }

  // `attachments` are files already read by the server (see ChatInput /
  // uploadChatAttachment): [{ filename, text, truncated }]. Their text goes to
  // the model with the message; the bubble only shows the file names.
  async function send(text, attachments = []) {
    if (usage && !usage.allowed) return;

    setErrorMsg("");
    setMessages((prev) => [
      ...prev,
      {
        role: "user",
        content: text,
        attachments: attachments.length ? attachments.map((a) => ({ filename: a.filename })) : undefined,
      },
      { role: "assistant", content: "" },
    ]);
    setIsStreaming(true);

    const token = await getToken();
    await streamChat({ token, message: text, threadId, attachments, ...streamHandlers() });
  }

  // Asks the server what (if anything) this thread is waiting on and makes the
  // screen match: no pending approval -> no card anywhere.
  async function reconcileApproval(forThreadId) {
    try {
      const token = await getTokenRef.current();
      const pending = await fetchPendingApproval(token, forThreadId);
      setMessages((prev) => withSingleApproval(prev, pending));
    } catch {
      // Non-fatal - the next message / reload will re-sync.
    }
  }

  async function decideApproval(decision) {
    if (approvalBusy || isStreaming) return;

    setErrorMsg("");
    setApprovalBusy(true);
    setIsStreaming(true);
    // The card stays (disabled, "Sending...") while the decision is processed;
    // the rest of the run streams into a fresh assistant message below it.
    setMessages((prev) => [...prev, { role: "assistant", content: "" }]);

    const token = await getToken();
    await resumeChat({
      token,
      threadId,
      decision,
      ...streamHandlers(() => reconcileApproval(threadId)),
    });
  }

  function newChat() {
    setThreadId(makeThreadId());
    setMessages([]);
    setErrorMsg("");
  }

  async function selectConversation(id) {
    setThreadId(id);
    setErrorMsg("");
    try {
      const token = await getToken();
      const data = await fetchHistory(token, id);
      setMessages(data.messages || []);

      // A conversation left paused on an email: bring the card back.
      try {
        const pending = await fetchPendingApproval(token, id);
        if (pending) setMessages((prev) => withSingleApproval(prev, pending));
      } catch {
        // The history is what matters; a failed pending-check just means no card.
      }
    } catch {
      setErrorMsg("Could not load that conversation.");
    }
  }

  async function renameConv(id, title) {
    const previous = conversations;
    setConversations((prev) => prev.map((c) => (c.thread_id === id ? { ...c, title } : c)));
    try {
      const token = await getToken();
      await renameConversation(token, id, title);
    } catch {
      setConversations(previous);
      setErrorMsg("Could not rename that conversation.");
    }
  }

  async function deleteConv(id) {
    const previous = conversations;
    setConversations((prev) => prev.filter((c) => c.thread_id !== id));
    try {
      const token = await getToken();
      await deleteConversation(token, id);
      if (id === threadId) newChat();
    } catch {
      setConversations(previous);
      setErrorMsg("Could not delete that conversation.");
    }
  }

  return {
    conversations,
    threadId,
    messages,
    isStreaming,
    approvalBusy,
    hasPendingApproval,
    refreshConversations,
    send,
    decideApproval,
    newChat,
    selectConversation,
    renameConv,
    deleteConv,
  };
}