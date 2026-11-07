"use client";

import UsageMeter from "@/components/UsageMeter";
import ThemeToggle from "./ThemeToggle";
import { BookmarkIcon, MenuIcon, PanelIcon, SettingsIcon } from "./icons";

/** The sticky top bar: sidebar toggles, saved jobs, usage meter, settings, theme. */
export default function AppHeader({
  hasMessages,
  sidebarCollapsed,
  onToggleSidebarCollapsed,
  onOpenMobileSidebar,
  savedJobsCount,
  onOpenSavedJobs,
  usage,
  secondsLeft,
  onOpenUsage,
  onOpenSettings,
  onThemeChange,
}) {
  return (
    <header className="sticky top-0 z-20 flex shrink-0 items-center justify-between gap-2 border-b border-[var(--border)] px-3 py-3 backdrop-blur-md sm:px-6 sm:py-3.5">
      <div className="flex min-w-0 items-center gap-1.5">
        <button
          onClick={onOpenMobileSidebar}
          title="Open sidebar"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] md:hidden"
        >
          <MenuIcon />
        </button>
        {sidebarCollapsed && (
          <button
            onClick={onToggleSidebarCollapsed}
            title="Expand sidebar"
            className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] md:flex"
          >
            <PanelIcon />
          </button>
        )}
        <p className="hidden truncate text-[13px] text-[var(--text-muted)] sm:block">{hasMessages ? "Chat" : "New chat"}</p>
      </div>
      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        <button
          type="button"
          onClick={onOpenSavedJobs}
          title="Saved jobs"
          className="flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2 py-1.5 text-[12px] font-medium text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)] sm:px-2.5"
        >
          <BookmarkIcon />
          {savedJobsCount > 0 && <span className="tabular-nums">{savedJobsCount}</span>}
        </button>
        <UsageMeter usage={usage} secondsLeft={secondsLeft} onClick={onOpenUsage} />
        <button
          onClick={onOpenSettings}
          title="Customize"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-hover)]"
        >
          <SettingsIcon />
        </button>
        <ThemeToggle onThemeChange={onThemeChange} />
      </div>
    </header>
  );
}