// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

"use client";

import Script from "next/script";
import { useEffect, useRef, useState } from "react";
import { API_BASE_URL } from "@/lib/api";
import {
  getHumanToken,
  setHumanToken,
  TURNSTILE_SITE_KEY,
} from "@/lib/turnstile";

declare global {
  interface Window {
    turnstile?: {
      render: (
        container: HTMLElement,
        options: {
          sitekey: string;
          theme?: "light" | "dark" | "auto";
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

export function TurnstileWidget({ children }: { children: React.ReactNode }) {
  const [verified, setVerified] = useState<boolean>(() => {
    if (!TURNSTILE_SITE_KEY) return true;
    return false;
  });
  const [statusText, setStatusText] = useState<string>(
    "Verifying you are human. This may take a few seconds."
  );
  const [errorText, setErrorText] = useState<string>("");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const widgetIdRef = useRef<string | null>(null);

  useEffect(() => {
    if (!TURNSTILE_SITE_KEY) {
      setVerified(true);
      return;
    }
    if (getHumanToken()) {
      setVerified(true);
    }
  }, []);

  const renderWidget = () => {
    if (
      verified ||
      !TURNSTILE_SITE_KEY ||
      !containerRef.current ||
      !window.turnstile ||
      widgetIdRef.current
    ) {
      return;
    }

    const id = window.turnstile.render(containerRef.current, {
      sitekey: TURNSTILE_SITE_KEY,
      theme: "light",
      appearance: "always",
      callback: async (token: string) => {
        setErrorText("");
        setStatusText("Verification complete. Connecting to Document Intelligence...");
        try {
          const res = await fetch(`${API_BASE_URL}/api/auth/verify-turnstile`, {
            method: "POST",
            headers: { "X-Turnstile-Token": token },
          });
          if (!res.ok) {
            throw new Error("Verification rejected by server.");
          }
          const data = (await res.json()) as {
            verified?: boolean;
            token?: string;
            expires_in?: number;
          };
          if (data.token) {
            setHumanToken(data.token, data.expires_in ?? 7200);
          }
          setStatusText("Verification successful. Redirecting...");
          setTimeout(() => setVerified(true), 450);
        } catch {
          setErrorText("Verification failed. Retrying security check...");
          setStatusText("Please complete the human verification check below.");
          window.turnstile?.reset(id);
        }
      },
      "expired-callback": () => {
        setStatusText("Security check expired. Please verify again.");
        window.turnstile?.reset(id);
      },
      "error-callback": () => {
        setErrorText("Unable to load Cloudflare verification. Please refresh.");
      },
    });
    widgetIdRef.current = id;
  };

  useEffect(() => {
    if (!verified) {
      renderWidget();
    }
    return () => {
      if (widgetIdRef.current && window.turnstile) {
        window.turnstile.remove(widgetIdRef.current);
        widgetIdRef.current = null;
      }
    };
  }, [verified]);

  if (!TURNSTILE_SITE_KEY || verified) {
    return <>{children}</>;
  }

  return (
    <>
      <Script
        src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
        strategy="afterInteractive"
        onLoad={renderWidget}
      />
      <main className="min-h-screen bg-zinc-50 flex items-center justify-center px-4">
        <div className="w-full max-w-md bg-white border border-zinc-200 rounded-2xl shadow-sm p-8 text-center space-y-5">
          <div className="space-y-1.5">
            <h1 className="text-2xl font-black text-zinc-900 tracking-tight">
              Document <span className="text-blue-600">Intelligence</span>
            </h1>
            <p className="text-sm font-semibold text-zinc-800">
              Checking if the site connection is secure
            </p>
          </div>

          <p className="text-xs text-zinc-500 leading-relaxed">
            Document Intelligence needs to review the security of your
            connection before proceeding to the workspace.
          </p>

          <div className="flex justify-center min-h-[70px] items-center">
            <div ref={containerRef} aria-label="Cloudflare Turnstile verification" />
          </div>

          <p className="text-xs text-zinc-600">{statusText}</p>
          {errorText ? (
            <p className="text-xs font-medium text-red-600">{errorText}</p>
          ) : null}

          <div className="pt-3 border-t border-zinc-100 text-[11px] text-zinc-400">
            Protected by Cloudflare Turnstile
          </div>
        </div>
      </main>
    </>
  );
}
