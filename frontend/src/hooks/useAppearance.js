"use client";

import { useEffect, useState } from "react";
import {
  applyAccentColor,
  loadAccentColor,
  saveAccentColor,
  loadChatBackground,
  saveChatBackground,
  backgroundToStyle,
  SIDEBAR_STORAGE_KEY,
} from "../lib/theme";

/**
 * Theme, accent colour, chat wallpaper and sidebar-collapse state, with their
 * persistence. Pass `enabled` = "the user is signed in and the app is showing"
 * so saved preferences load once the shell actually renders.
 */
export default function useAppearance(enabled) {
  const [theme, setTheme] = useState("light");
  const [accentColor, setAccentColor] = useState("#14b8a6");
  const [chatBackground, setChatBackground] = useState({ id: "none", type: "none" });
  // Sidebar collapse is tracked independently of theme, with its own persisted
  // key, so toggling the theme can never affect it.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    setAccentColor(loadAccentColor());
    setChatBackground(loadChatBackground());
    const savedCollapsed = localStorage.getItem(SIDEBAR_STORAGE_KEY);
    if (savedCollapsed) setSidebarCollapsed(savedCollapsed === "true");
  }, [enabled]);

  // Re-apply whenever either the accent colour or the theme changes, so the two
  // effects that set them (ThemeToggle's mount effect and the saved-colour load
  // above) can fire in either order without leaving stale CSS vars.
  useEffect(() => {
    applyAccentColor(accentColor, theme);
  }, [accentColor, theme]);

  // The hover/soft/contrast shades differ between light and dark, so the accent
  // CSS vars are re-derived whenever the theme flips.
  function onThemeChange(nextTheme) {
    setTheme(nextTheme);
    applyAccentColor(accentColor, nextTheme);
  }

  function onAccentChange(hex) {
    setAccentColor(hex);
    saveAccentColor(hex);
    applyAccentColor(hex, theme);
  }

  function onBackgroundChange(bg) {
    setChatBackground(bg);
    saveChatBackground(bg);
  }

  function toggleSidebarCollapsed() {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next));
      return next;
    });
  }

  // A custom background is only ever shown in light mode. Its colours are fixed
  // pastel hex values with no dark equivalent, so dark mode always wins and shows
  // the clean dark canvas; the wallpaper returns as chosen when you switch back.
  const hasCustomBackground = theme === "light" && Boolean(chatBackground?.type) && chatBackground.type !== "none";
  const mainStyle = theme === "dark" ? {} : backgroundToStyle(chatBackground);

  return {
    theme,
    accentColor,
    chatBackground,
    sidebarCollapsed,
    hasCustomBackground,
    mainStyle,
    onThemeChange,
    onAccentChange,
    onBackgroundChange,
    toggleSidebarCollapsed,
  };
}