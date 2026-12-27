// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

export const TURNSTILE_SITE_KEY =
  process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY || "";

let currentToken = "";
let resetCallback: (() => void) | null = null;
const waiters: Array<(token: string) => void> = [];

export function setTurnstileToken(token: string): void {
  currentToken = token;
  if (token) {
    while (waiters.length > 0) {
      const resolve = waiters.shift();
      resolve?.(token);
    }
  }
}

export function registerTurnstileReset(fn: (() => void) | null): void {
  resetCallback = fn;
}

export async function consumeTurnstileToken(
  timeoutMs = 5000
): Promise<string> {
  if (!TURNSTILE_SITE_KEY || typeof window === "undefined") {
    return "";
  }

  let token = currentToken;
  if (!token) {
    token = await new Promise<string>((resolve) => {
      const timer = setTimeout(() => {
        const idx = waiters.indexOf(onToken);
        if (idx >= 0) waiters.splice(idx, 1);
        resolve("");
      }, timeoutMs);

      function onToken(t: string) {
        clearTimeout(timer);
        resolve(t);
      }
      waiters.push(onToken);
    });
  }

  if (token) {
    currentToken = "";
    // Turnstile tokens are single-use; immediately refresh for the next request.
    resetCallback?.();
  }
  return token;
}
