// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

export const TURNSTILE_SITE_KEY =
  process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY || "";

const HUMAN_TOKEN_KEY = "docintel_human_token";
const HUMAN_TOKEN_EXP_KEY = "docintel_human_token_exp";

export function getHumanToken(): string {
  if (typeof window === "undefined") return "";
  const token = sessionStorage.getItem(HUMAN_TOKEN_KEY) || "";
  const exp = Number(sessionStorage.getItem(HUMAN_TOKEN_EXP_KEY) || "0");
  if (!token || (exp > 0 && Date.now() >= exp)) {
    sessionStorage.removeItem(HUMAN_TOKEN_KEY);
    sessionStorage.removeItem(HUMAN_TOKEN_EXP_KEY);
    return "";
  }
  return token;
}

export function setHumanToken(token: string, expiresInSeconds: number): void {
  if (typeof window === "undefined") return;
  if (!token) {
    sessionStorage.removeItem(HUMAN_TOKEN_KEY);
    sessionStorage.removeItem(HUMAN_TOKEN_EXP_KEY);
    return;
  }
  const expMs =
    expiresInSeconds > 0
      ? Date.now() + Math.max(60, expiresInSeconds - 60) * 1000
      : 0;
  sessionStorage.setItem(HUMAN_TOKEN_KEY, token);
  sessionStorage.setItem(HUMAN_TOKEN_EXP_KEY, String(expMs));
}
