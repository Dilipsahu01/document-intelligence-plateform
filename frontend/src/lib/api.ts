// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

import axios from "axios";
import { getHumanToken } from "@/lib/turnstile";
import type {
  CitationItem,
  DocumentItem,
  DocumentVersionItem,
  IngestionJobStatus,
  LLMProviderOption,
} from "@/types/document";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const api = axios.create({
  baseURL: API_BASE_URL,
});

const ACCESS_CODE_STORAGE_KEY = "docintel_access_code";
const WORKSPACE_ID_STORAGE_KEY = "docintel_workspace_id";

export function getOrCreateWorkspaceId(): string {
  if (typeof window === "undefined") return "";
  let id = localStorage.getItem(WORKSPACE_ID_STORAGE_KEY) || "";
  if (!id) {
    id =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `${Date.now().toString(16)}-${Math.random().toString(16).slice(2, 10)}-4000-8000-${Math.random().toString(16).slice(2, 14)}`;
    localStorage.setItem(WORKSPACE_ID_STORAGE_KEY, id);
  }
  return id;
}

export function getStoredAccessCode(): string {
  if (typeof window === "undefined") return "";
  return localStorage.getItem(ACCESS_CODE_STORAGE_KEY) || "";
}

export function setStoredAccessCode(code: string): void {
  if (typeof window === "undefined") return;
  const trimmed = code.trim();
  if (trimmed) {
    localStorage.setItem(ACCESS_CODE_STORAGE_KEY, trimmed);
  } else {
    localStorage.removeItem(ACCESS_CODE_STORAGE_KEY);
  }
}

api.interceptors.request.use((config) => {
  const workspaceId = getOrCreateWorkspaceId();
  if (workspaceId) {
    config.headers.set("X-Tenant-ID", workspaceId);
  }
  const code = getStoredAccessCode();
  if (code) {
    config.headers.set("X-Access-Code", code);
  }
  return config;
});

export async function getAuthStatus(): Promise<{
  requires_code: boolean;
  authorized: boolean;
}> {
  const response = await api.get("/api/auth/status");
  return response.data;
}

export async function uploadDocument(
  file: File,
  documentId?: string
): Promise<{
  deduplicated: boolean;
  document_id: string;
  document_version_id: string;
  version_number: number;
  job_id: string | null;
  status: string;
}> {
  const formData = new FormData();
  formData.append("file", file);
  if (documentId) {
    formData.append("document_id", documentId);
  }
  const humanToken = getHumanToken();
  const headers: Record<string, string> = {
    "Content-Type": "multipart/form-data",
  };
  if (humanToken) {
    headers["X-Human-Token"] = humanToken;
  }
  const response = await api.post("/api/documents/upload", formData, {
    headers,
  });
  return response.data;
}

export async function listDocuments(): Promise<DocumentItem[]> {
  const response = await api.get("/api/documents");
  return response.data;
}

export async function getJobStatus(jobId: string): Promise<IngestionJobStatus> {
  const response = await api.get(`/api/documents/jobs/${jobId}`);
  return response.data;
}

export async function listDocumentVersions(
  documentId: string
): Promise<DocumentVersionItem[]> {
  const response = await api.get(`/api/documents/${documentId}/versions`);
  return response.data;
}

export async function activateDocumentVersion(
  documentId: string,
  versionId: string
): Promise<void> {
  await api.post(`/api/documents/${documentId}/versions/${versionId}/activate`);
}

export async function deleteDocument(documentId: string): Promise<void> {
  await api.delete(`/api/documents/${documentId}`);
}

export type StreamEventHandler = {
  onStatus?: (stage: string, rewrittenQuery?: string) => void;
  onToken?: (token: string) => void;
  onCitations?: (citations: CitationItem[]) => void;
  onAbstention?: (payload: {
    message: string;
    top_score: number | null;
    threshold: number;
  }) => void;
  onDone?: (payload: {
    message_id: string;
    conversation_id: string;
    status: string;
    answer_source: "document_grounded" | "general_knowledge" | "abstained";
    grounding_verified: boolean;
    ungrounded_tokens: string[];
    verified_numbers_count: number;
    grounding_warning: boolean;
    confidence_pct?: number | null;
    confidence_level?: "high" | "medium" | "low";
    trace_id: string;
  }) => void;
  onError?: (detail: string, retryAfter?: number) => void;
};

export async function listLLMProviders(): Promise<{
  default: string;
  providers: LLMProviderOption[];
}> {
  const response = await api.get("/api/chat/providers");
  return response.data;
}

export interface PersistedMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: CitationItem[];
  grounding_warning: boolean;
  status: string;
  trace_id: string | null;
}

export interface ConversationSummary {
  conversation_id: string;
  title: string;
  message_count: number;
  updated_at: string;
}

export async function listConversations(
  limit = 10,
  offset = 0
): Promise<{
  items: ConversationSummary[];
  has_more: boolean;
}> {
  const response = await api.get("/api/chat/conversations", {
    params: { limit, offset },
  });
  return response.data;
}

export async function getLatestConversation(): Promise<{
  conversation_id: string | null;
  messages: PersistedMessage[];
}> {
  const response = await api.get("/api/chat/conversations/latest");
  return response.data;
}

export async function getConversationMessages(
  conversationId: string
): Promise<PersistedMessage[]> {
  const response = await api.get(`/api/chat/conversations/${conversationId}/messages`);
  return response.data;
}

export async function submitFeedback(
  messageId: string,
  rating: "up" | "down",
  reasonCode?: string
): Promise<void> {
  await api.post("/api/chat/feedback", {
    message_id: messageId,
    rating,
    reason_code: reasonCode,
  });
}

export async function streamChat(
  query: string,
  conversationId: string | null,
  handlers: StreamEventHandler,
  signal?: AbortSignal,
  llmProvider?: string,
  strictDocOnly: boolean = false
): Promise<void> {
  const workspaceId = getOrCreateWorkspaceId();
  const accessCode = getStoredAccessCode();
  const humanToken = getHumanToken();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (workspaceId) {
    headers["X-Tenant-ID"] = workspaceId;
  }
  if (accessCode) {
    headers["X-Access-Code"] = accessCode;
  }
  if (humanToken) {
    headers["X-Human-Token"] = humanToken;
  }

  const response = await fetch(`${API_BASE_URL}/api/chat/stream`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      query,
      conversation_id: conversationId,
      llm_provider: llmProvider || undefined,
      strict_doc_only: strictDocOnly,
    }),
    signal,
  });

  if (response.status === 429) {
    const retryAfter = Number(response.headers.get("Retry-After") || "60");
    handlers.onError?.("Rate limit exceeded. Please wait before retrying.", retryAfter);
    return;
  }

  if (!response.ok || !response.body) {
    let detail = `Server error (${response.status})`;
    try {
      const errJson = await response.json();
      if (errJson?.detail) detail = errJson.detail;
    } catch {
      // Ignore non-JSON error body
    }
    handlers.onError?.(detail);
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const part of parts) {
      const lines = part.split("\n");
      let eventType = "message";
      let dataStr = "";
      for (const line of lines) {
        if (line.startsWith("event: ")) {
          eventType = line.slice(7).trim();
        } else if (line.startsWith("data: ")) {
          dataStr = line.slice(6).trim();
        }
      }
      if (!dataStr) continue;
      const payload = JSON.parse(dataStr);

      if (eventType === "status") {
        handlers.onStatus?.(payload.stage, payload.rewritten_query);
      } else if (eventType === "token") {
        handlers.onToken?.(payload.text || "");
      } else if (eventType === "citations") {
        handlers.onCitations?.(payload.citations || []);
      } else if (eventType === "low_confidence_abstention") {
        handlers.onAbstention?.(payload);
      } else if (eventType === "done") {
        handlers.onDone?.(payload);
      } else if (eventType === "error") {
        handlers.onError?.(payload.detail || "Streaming error");
      }
    }
  }
}
