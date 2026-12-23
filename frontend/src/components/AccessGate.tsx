// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

"use client";

import React, { useEffect, useState } from "react";
import { getAuthStatus, setStoredAccessCode } from "@/lib/api";

export default function AccessGate({
  children,
}: {
  children: React.ReactNode;
}) {
  const [checking, setChecking] = useState(true);
  const [requiresCode, setRequiresCode] = useState(false);
  const [authorized, setAuthorized] = useState(true);
  const [codeInput, setCodeInput] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const urlCode = params.get("code");
    if (urlCode) {
      setStoredAccessCode(urlCode);
      params.delete("code");
      const cleanSearch = params.toString();
      const nextUrl =
        window.location.pathname + (cleanSearch ? `?${cleanSearch}` : "");
      window.history.replaceState({}, "", nextUrl);
    }

    getAuthStatus()
      .then((res) => {
        setRequiresCode(res.requires_code);
        setAuthorized(res.authorized);
      })
      .catch(() => {
        // Allow render if backend is waking up from cold start
        setRequiresCode(false);
        setAuthorized(true);
      })
      .finally(() => setChecking(false));
  }, []);

  const handleUnlock = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = codeInput.trim();
    if (!trimmed) return;
    setSubmitting(true);
    setErrorMsg(null);
    setStoredAccessCode(trimmed);
    try {
      const res = await getAuthStatus();
      setRequiresCode(res.requires_code);
      setAuthorized(res.authorized);
      if (!res.authorized) {
        setStoredAccessCode("");
        setErrorMsg("Invalid access code. Please check your invite link.");
      }
    } catch {
      setErrorMsg("Could not verify code right now. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  if (checking) {
    return (
      <div className="w-[92%] sm:w-full max-w-md mx-auto mt-10 sm:mt-16 p-5 sm:p-6 bg-white border border-zinc-200 rounded-2xl shadow-sm text-center text-sm text-zinc-500">
        Connecting to Document Intelligence backend...
      </div>
    );
  }

  if (requiresCode && !authorized) {
    return (
      <div className="w-[92%] sm:w-full max-w-md mx-auto mt-8 sm:mt-12 p-5 sm:p-8 bg-white border border-zinc-200 rounded-2xl shadow-sm">
        <h2 className="text-lg font-bold text-zinc-900">Access Code Required</h2>
        <p className="text-xs text-zinc-500 mt-1.5 leading-relaxed">
          Enter the invite code from Dilip Sahu&apos;s Resume or LinkedIn post (or open the shared invite link directly) to upload documents and chat.
        </p>
        <form onSubmit={handleUnlock} className="mt-5 space-y-3">
          <input
            type="text"
            value={codeInput}
            onChange={(e) => setCodeInput(e.target.value)}
            placeholder="Enter access code..."
            className="w-full px-3.5 py-2 text-base sm:text-sm border border-zinc-300 rounded-xl outline-none focus:ring-2 focus:ring-blue-500 text-zinc-900"
          />
          {errorMsg && <p className="text-xs text-red-600">{errorMsg}</p>}
          <button
            type="submit"
            disabled={submitting || !codeInput.trim()}
            className="w-full py-2.5 bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold rounded-xl disabled:opacity-50 transition-colors"
          >
            {submitting ? "Verifying..." : "Unlock Workspace"}
          </button>
        </form>
      </div>
    );
  }

  return <>{children}</>;
}
