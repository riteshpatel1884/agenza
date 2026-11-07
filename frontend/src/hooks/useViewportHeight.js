"use client";

import { useEffect, useState } from "react";

/**
 * The real visible viewport height in pixels (or null before the first
 * measurement).
 *
 * Mobile browsers (and in-app browsers) slide their address bar and bottom
 * chrome in and out as you scroll, but plain CSS `100vh`/`h-screen` is locked to
 * the *tallest* state of the page - which pushed the composer below the fold and
 * hid the header behind the browser's own UI. We track the actual visible height
 * with the Visual Viewport API (falling back to window.innerHeight) so the app
 * shell is always exactly what's on screen, and the composer stays pinned just
 * above the on-screen keyboard when it opens.
 */
export default function useViewportHeight() {
  const [viewportHeight, setViewportHeight] = useState(null);

  useEffect(() => {
    function update() {
      const vv = window.visualViewport;
      setViewportHeight(vv ? vv.height : window.innerHeight);
    }
    update();
    window.visualViewport?.addEventListener("resize", update);
    window.addEventListener("resize", update);
    window.addEventListener("orientationchange", update);
    return () => {
      window.visualViewport?.removeEventListener("resize", update);
      window.removeEventListener("resize", update);
      window.removeEventListener("orientationchange", update);
    };
  }, []);

  return viewportHeight;
}