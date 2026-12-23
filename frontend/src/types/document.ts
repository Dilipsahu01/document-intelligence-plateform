// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

export interface DocumentItem {
  id: string;
  title: string;
  filename: string;
  mime_type: string;
  active_version_id: string | null;
  status: string;
  created_at: string;
}

export interface DocumentVersionItem {
  id: string;
  version_number: number;
  status: string;
  page_count: number | null;
  file_size_bytes: number;
  is_active: boolean;
  created_at: string;
}

export interface IngestionJobStatus {
  job_id: string;
  document_id: string;
  document_version_id: string;
  filename?: string;
  status: "queued" | "parsing" | "ocr" | "chunking" | "embedding" | "indexed" | "failed";
  total_pages: number;
  processed_pages: number;
  attempt_count: number;
  error_message: string | null;
}

export interface CitationItem {
  label: string;
  chunk_id: string;
  document_id: string;
  document_version_id?: string;
  document_title: string;
  filename: string;
  page_number: number | null;
  rerank_score?: number | null;
  quote: string;
}

export interface LLMProviderOption {
  id: "gemini" | "groq" | "anthropic";
  label: string;
  configured: boolean;
  is_default: boolean;
  model: string;
}

export interface ChatMessage {
  id?: string;
  role: "user" | "assistant";
  content: string;
  citations?: CitationItem[];
  answer_source?: "document_grounded" | "general_knowledge" | "abstained";
  grounding_verified?: boolean;
  ungrounded_tokens?: string[];
  verified_numbers_count?: number;
  grounding_warning?: boolean;
  confidence_pct?: number | null;
  confidence_level?: "high" | "medium" | "low";
  feedback?: "up" | "down";
  status?: "completed" | "stopped" | "error" | "abstained";
  trace_id?: string;
}
