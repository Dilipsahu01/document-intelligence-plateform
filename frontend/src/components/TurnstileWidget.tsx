// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

"use client";

import Script from "next/script";
import { useEffect, useRef } from "react";
import {
  registerTurnstileReset,
  setTurnstileToken,
  TURNSTILE_SITE_KEY,
} from "@/lib/turnstile";

declare global {
  interface Window {
    turnstile?: {
      render: (
        container: HTMLElement,
        options: {
          sitekey: string;
          appearance?: "always" | "execute" | "interaction-only";
          callback?: (token: string) => void;
          "expired-callback"?: () => void;
          "error-callback"?: () => void;
        }
      ) => string;
      reset: (widgetId?: string) => void;
      remove: (widgetId?: string) => void;
    };
  }
}

export function TurnstileWidget() {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const widgetIdRef = useRef<string | null>(null);

  const renderWidget = () => {
    if (!TURNSTILE_SITE_KEY || !containerRef.current || !window.turnstile) {
      return;
    }
    if (widgetIdRef.current) {
      return;
    }
    const id = window.turnstile.render(containerRef.current, {
      sitekey: TURNSTILE_SITE_KEY,
      appearance: "interaction-only",
      callback: (token: string) => setTurnstileToken(token),
      "expired-callback": () => {
        setTurnstileToken("");
        window.turnstile?.reset(id);
      },
      "error-callback": () => setTurnstileToken(""),
    });
    widgetIdRef.current = id;
    registerTurnstileReset(() => {
      if (widgetIdRef.current && window.turnstile) {
        window.turnstile.reset(widgetIdRef.current);
      }
    });
  };

  useEffect(() => {
    renderWidget();
    return () => {
      registerTurnstileReset(null);
      if (widgetIdRef.current && window.turnstile) {
        window.turnstile.remove(widgetIdRef.current);
        widgetIdRef.current = null;
      }
    };
  }, []);

  if (!TURNSTILE_SITE_KEY) {
    return null;
  }

  return (
    <>
      <Script
        src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
        strategy="afterInteractive"
        onLoad={renderWidget}
      />
      <div
        ref={containerRef}
        className="fixed bottom-3 right-3 z-50"
        aria-label="Human verification"
      />
    </>
  );
}
