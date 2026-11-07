"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import Sidebar from "../components/Sidebar";
import UsageDetailsModal from "../components/UsageDetailsModal";
import SavedJobsModal from "../components/SavedJobsModal";
import SettingsModal from "../components/SettingsModal";
import AppHeader from "../components/AppHeader";
import EmptyChat from "../components/EmptyChat";
import MessageList from "../components/MessageList";
import ChatFooter from "../components/ChatFooter";
import useAppearance from "../hooks/useAppearance";
import useChat from "../hooks/useChat";
import useSavedJobs from "../hooks/useSavedJobs";
import useUsage from "../hooks/useUsage";
import useViewportHeight from "../hooks/useViewportHeight";

/**
 * The app shell. All the real logic lives in the hooks:
 *   useChat        conversations, streaming, the email-approval card
 *   useUsage       the hourly token budget + lock-out countdown
 *   useSavedJobs   bookmarks
 *   useAppearance  theme / accent / wallpaper / sidebar collapse
 */
export default function Home() {
  // isLoaded: Clerk has finished checking the session. isSignedIn should always
  // be true here in practice - middleware.js redirects signed-out visitors to
  // /sign-in before this page renders - but we still guard on isLoaded so we
  // don't fire API calls with a null token during that first instant.
  const { getToken, isLoaded, isSignedIn } = useAuth();
  const ready = isLoaded && isSignedIn;

  const [errorMsg, setErrorMsg] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [usageModalOpen, setUsageModalOpen] = useState(false);
  const [savedJobsModalOpen, setSavedJobsModalOpen] = useState(false);
  // Separate from the desktop collapse rail: on small screens the sidebar is an
  // off-canvas overlay with its own state (not persisted - it should always start
  // closed on a fresh mobile visit).
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  const viewportHeight = useViewportHeight();
  const appearance = useAppearance(ready);
  const { usage, secondsLeft, chatLocked, refreshUsage } = useUsage(getToken);
  const saved = useSavedJobs({ getToken, setErrorMsg });
  const chat = useChat({
    getToken,
    setErrorMsg,
    usage,
    refreshUsage,
    onSavedJob: saved.markSaved,
  });

  const { refreshConversations } = chat;
  const { refreshSavedJobs } = saved;
  useEffect(() => {
    if (!ready) return;
    refreshConversations();
    refreshUsage();
    refreshSavedJobs();
  }, [ready, refreshConversations, refreshUsage, refreshSavedJobs]);

  // Middleware already redirects signed-out visitors to /sign-in, so this is just
  // the brief flash while Clerk confirms the session client-side.
  if (!ready) {
    return <div className="flex h-screen items-center justify-center bg-[var(--bg-canvas)]" />;
  }

  return (
    <div
      className="flex h-dvh h-screen overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]"
      style={viewportHeight ? { height: `${viewportHeight}px` } : undefined}
    >
      <Sidebar
        conversations={chat.conversations}
        activeThreadId={chat.threadId}
        onSelect={chat.selectConversation}
        onNewChat={chat.newChat}
        collapsed={appearance.sidebarCollapsed}
        onToggleCollapsed={appearance.toggleSidebarCollapsed}
        onRenameConversation={chat.renameConv}
        onDeleteConversation={chat.deleteConv}
        mobileOpen={mobileSidebarOpen}
        onCloseMobile={() => setMobileSidebarOpen(false)}
      />

      <div
        className="relative flex min-w-0 flex-1 flex-col overflow-hidden bg-[var(--bg-canvas)]"
        style={appearance.mainStyle}
      >
        <AppHeader
          hasMessages={chat.messages.length > 0}
          sidebarCollapsed={appearance.sidebarCollapsed}
          onToggleSidebarCollapsed={appearance.toggleSidebarCollapsed}
          onOpenMobileSidebar={() => setMobileSidebarOpen(true)}
          savedJobsCount={saved.savedJobs.length}
          onOpenSavedJobs={() => setSavedJobsModalOpen(true)}
          usage={usage}
          secondsLeft={secondsLeft}
          onOpenUsage={() => setUsageModalOpen(true)}
          onOpenSettings={() => setSettingsOpen(true)}
          onThemeChange={appearance.onThemeChange}
        />

        <main className="scroll-theme relative z-10 flex-1 overflow-y-auto overscroll-contain">
          {chat.messages.length === 0 ? (
            <EmptyChat onPick={chat.send} />
          ) : (
            <MessageList
              messages={chat.messages}
              hasCustomBackground={appearance.hasCustomBackground}
              savedJobIds={saved.savedJobIds}
              onToggleSaveJob={saved.toggleSaveJob}
              onDecideApproval={chat.decideApproval}
              approvalBusy={chat.approvalBusy}
            />
          )}
        </main>

        <ChatFooter
          errorMsg={errorMsg}
          chatLocked={chatLocked}
          secondsLeft={secondsLeft}
          onSend={chat.send}
          // A paused email blocks new messages (the server enforces this too).
          disabled={chat.isStreaming || chatLocked || chat.hasPendingApproval}
          getToken={getToken}
        />
      </div>

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        theme={appearance.theme}
        accentColor={appearance.accentColor}
        onAccentChange={appearance.onAccentChange}
        chatBackground={appearance.chatBackground}
        onBackgroundChange={appearance.onBackgroundChange}
        getToken={getToken}
      />

      <UsageDetailsModal
        open={usageModalOpen}
        onClose={() => setUsageModalOpen(false)}
        usage={usage}
        secondsLeft={secondsLeft}
      />

      <SavedJobsModal
        open={savedJobsModalOpen}
        onClose={() => setSavedJobsModalOpen(false)}
        jobs={saved.savedJobs}
        loading={!saved.loaded}
        onRemove={saved.removeSavedJob}
      />
    </div>
  );
}