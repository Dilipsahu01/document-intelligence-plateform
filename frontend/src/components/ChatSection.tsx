// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

"use client";

import React, { useState, useRef, useEffect } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";
import {
  getConversationMessages,
  listConversations,
  listLLMProviders,
  streamChat,
  submitFeedback,
  type ConversationSummary,
  type PersistedMessage,
} from "@/lib/api";
import type {
  ChatMessage,
  CitationItem,
  LLMProviderOption,
} from "@/types/document";

const CONVO_STORAGE_KEY = "docintel_conversation_id";
const CONVO_COOKIE_MAX_AGE = 60 * 60 * 24 * 30; // 30 days

function saveConversationPref(value: string): void {
  try {
    localStorage.setItem(CONVO_STORAGE_KEY, value);
  } catch {
    // Ignore storage quota / privacy mode errors
  }
  document.cookie = `${CONVO_STORAGE_KEY}=${encodeURIComponent(
    value
  )}; path=/; max-age=${CONVO_COOKIE_MAX_AGE}; SameSite=Lax`;
}

function readConversationPref(): string | null {
  try {
    const fromStorage = localStorage.getItem(CONVO_STORAGE_KEY);
    if (fromStorage) return fromStorage;
  } catch {
    // Ignore storage errors
  }
  const match = document.cookie
    .split("; ")
    .find((row) => row.startsWith(`${CONVO_STORAGE_KEY}=`));
  return match ? decodeURIComponent(match.split("=").slice(1).join("=")) : null;
}

function clearConversationPref(): void {
  try {
    localStorage.removeItem(CONVO_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
  document.cookie = `${CONVO_STORAGE_KEY}=; path=/; max-age=0; SameSite=Lax`;
}

const FEEDBACK_REASONS = [
  { code: "hallucination", label: "Inaccurate / Hallucinated" },
  { code: "missing_info", label: "Missing Info" },
  { code: "wrong_citation", label: "Wrong Citation" },
  { code: "outdated", label: "Outdated" },
];

function renderKatex(tex: string, displayMode: boolean): string {
  return katex.renderToString(tex.trim(), {
    displayMode,
    throwOnError: false,
    strict: false,
    output: "html",
  });
}

function renderInlineTokens(
  text: string,
  byLabel: Map<string, { citation: CitationItem; num: number }>,
  byFilePage: Map<string, { citation: CitationItem; num: number }>,
  onSelect: (c: CitationItem) => void,
  keyPrefix: string
): React.ReactNode {
  const tokenRegex =
    /(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\[chunk_[^\]]+\]|\[\s*\d+(?:\s*,\s*\d+)*\s*\]|\[[^\]|]+?\s*\|\s*p\.?\s*\d+(?:\s*,\s*(?:p\.?\s*)?\d+)*\]|\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`)/g;
  const parts = text.split(tokenRegex);

  return parts.map((part, idx) => {
    const key = `${keyPrefix}-${idx}`;
    if (part.startsWith("$$") && part.endsWith("$$") && part.length > 4) {
      const tex = part.slice(2, -2);
      return (
        <span
          key={key}
          className="block my-1.5 overflow-x-auto"
          dangerouslySetInnerHTML={{ __html: renderKatex(tex, true) }}
        />
      );
    }
    if (part.startsWith("$") && part.endsWith("$") && part.length > 2) {
      const tex = part.slice(1, -1);
      // Avoid treating currency prices like "$4.2M ... $9.9M" as inline LaTeX
      const looksLikeCurrency = /^\s*\d/.test(tex) && !/[\\^_{}=]/.test(tex);
      if (!looksLikeCurrency) {
        return (
          <span
            key={key}
            dangerouslySetInnerHTML={{ __html: renderKatex(tex, false) }}
          />
        );
      }
    }
    if (part.startsWith("[chunk_") || /^\[\s*\d+(?:\s*,\s*\d+)*\s*\]$/.test(part)) {
      const matches = part.startsWith("[chunk_")
        ? Array.from(part.matchAll(/chunk_(\d+)/g))
        : Array.from(part.matchAll(/(\d+)/g));
      const entries = matches
        .map((m) => byLabel.get(`chunk_${m[1]}`))
        .filter((e): e is { citation: CitationItem; num: number } => Boolean(e));
      if (entries.length === 0) return <React.Fragment key={key}>{part}</React.Fragment>;
      return (
        <span key={key} className="inline whitespace-nowrap mx-0.5">
          {entries.map((entry, mIdx) => (
            <button
              key={`${key}-c${mIdx}`}
              type="button"
              onClick={() => onSelect(entry.citation)}
              title={`${entry.citation.filename}${
                entry.citation.page_number ? ` p.${entry.citation.page_number}` : ""
              }`}
              className="text-[10px] leading-none font-bold text-blue-700 bg-blue-50 hover:bg-blue-100 border border-blue-200 rounded px-1 py-0.5 mx-0.5 align-super transition-colors"
            >
              {entry.num}
            </button>
          ))}
        </span>
      );
    }
    const filePageMatch = part.match(
      /^\[([^\]|]+?)\s*\|\s*p\.?\s*(\d+(?:\s*,\s*(?:p\.?\s*)?\d+)*)\]$/
    );
    if (filePageMatch) {
      const fname = filePageMatch[1].trim().toLowerCase();
      const pageNums = Array.from(filePageMatch[2].matchAll(/\d+/g)).map((m) => m[0]);
      const entries = pageNums
        .map(
          (p) =>
            byFilePage.get(`${fname}|${p}`) || byFilePage.get(`${fname}|any`)
        )
        .filter((e): e is { citation: CitationItem; num: number } => Boolean(e));
      if (entries.length > 0) {
        return (
          <span key={key} className="inline whitespace-nowrap mx-0.5">
            {entries.map((entry, mIdx) => (
              <button
                key={`${key}-fp${mIdx}`}
                type="button"
                onClick={() => onSelect(entry.citation)}
                title={`${entry.citation.filename}${
                  entry.citation.page_number ? ` p.${entry.citation.page_number}` : ""
                }`}
                className="text-[10px] leading-none font-bold text-blue-700 bg-blue-50 hover:bg-blue-100 border border-blue-200 rounded px-1 py-0.5 mx-0.5 align-super transition-colors"
              >
                {entry.num}
              </button>
            ))}
          </span>
        );
      }
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={key} className="font-semibold text-zinc-900">
          {renderInlineTokens(part.slice(2, -2), byLabel, byFilePage, onSelect, `${key}-b`)}
        </strong>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      return (
        <em key={key} className="italic text-zinc-800">
          {renderInlineTokens(part.slice(1, -1), byLabel, byFilePage, onSelect, `${key}-i`)}
        </em>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={key}
          className="bg-zinc-100 text-zinc-800 px-1 py-0.5 rounded text-xs font-mono"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={key}>{part}</React.Fragment>;
  });
}

function renderContentWithCitations(
  content: string,
  citations: CitationItem[] | undefined,
  onSelect: (c: CitationItem) => void
): React.ReactNode {
  const byLabel = new Map<string, { citation: CitationItem; num: number }>();
  const byFilePage = new Map<string, { citation: CitationItem; num: number }>();
  (citations || []).forEach((c, i) => {
    const entry = { citation: c, num: i + 1 };
    byLabel.set(c.label, entry);
    const fname = c.filename.toLowerCase();
    if (c.page_number !== null) {
      const k = `${fname}|${c.page_number}`;
      if (!byFilePage.has(k)) byFilePage.set(k, entry);
    }
    if (!byFilePage.has(`${fname}|any`)) {
      byFilePage.set(`${fname}|any`, entry);
    }
  });

  const lines = content.split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    if (/^[-*]\s+/.test(trimmed)) {
      const listItems: string[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        listItems.push(lines[i].trim().replace(/^[-*]\s+/, ""));
        i++;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="list-disc pl-5 space-y-1 my-1.5">
          {listItems.map((item, liIdx) => (
            <li key={liIdx} className="leading-relaxed">
              {renderInlineTokens(item, byLabel, byFilePage, onSelect, `ul-${i}-${liIdx}`)}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    if (/^\d+\.\s+/.test(trimmed)) {
      const listItems: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        listItems.push(lines[i].trim().replace(/^\d+\.\s+/, ""));
        i++;
      }
      blocks.push(
        <ol key={`ol-${i}`} className="list-decimal pl-5 space-y-1 my-1.5">
          {listItems.map((item, liIdx) => (
            <li key={liIdx} className="leading-relaxed">
              {renderInlineTokens(item, byLabel, byFilePage, onSelect, `ol-${i}-${liIdx}`)}
            </li>
          ))}
        </ol>
      );
      continue;
    }

    if (/^#{1,3}\s+/.test(trimmed)) {
      const headingText = trimmed.replace(/^#{1,3}\s+/, "");
      blocks.push(
        <p key={`h-${i}`} className="font-bold text-zinc-900 mt-2 mb-1">
          {renderInlineTokens(headingText, byLabel, byFilePage, onSelect, `h-${i}`)}
        </p>
      );
      i++;
      continue;
    }

    blocks.push(
      <p key={`p-${i}`} className="leading-relaxed my-1">
        {renderInlineTokens(line, byLabel, byFilePage, onSelect, `p-${i}`)}
      </p>
    );
    i++;
  }

  return <div className="text-sm space-y-1">{blocks}</div>;
}

function mapPersistedMessages(rows: PersistedMessage[]): ChatMessage[] {
  return rows.map((r) => ({
    id: r.id,
    role: r.role,
    content: r.content,
    citations: r.citations,
    grounding_warning: r.grounding_warning,
    grounding_verified: !r.grounding_warning,
    answer_source:
      r.status === "abstained"
        ? "abstained"
        : r.citations && r.citations.length > 0
        ? "document_grounded"
        : "general_knowledge",
    status: r.status as ChatMessage["status"],
    trace_id: r.trace_id || undefined,
  }));
}

export default function ChatSection() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [stage, setStage] = useState<string | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [selectedCitation, setSelectedCitation] = useState<CitationItem | null>(null);
  const [downvoteIdx, setDownvoteIdx] = useState<number | null>(null);
  const [providers, setProviders] = useState<LLMProviderOption[]>([]);
  const [selectedProvider, setSelectedProvider] = useState<string>("gemini");
  const [strictDocOnly, setStrictDocOnly] = useState<boolean>(false);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [hasMoreHistory, setHasMoreHistory] = useState<boolean>(false);
  const [historyLoaded, setHistoryLoaded] = useState<boolean>(false);
  const [loadingHistory, setLoadingHistory] = useState<boolean>(false);
  const [showHistory, setShowHistory] = useState<boolean>(false);
  const [loadingConvo, setLoadingConvo] = useState<boolean>(false);

  const abortRef = useRef<AbortController | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!isStreaming) {
      inputRef.current?.focus();
    }
  }, [isStreaming]);

  const loadHistoryPage = async (offset = 0) => {
    if (loadingHistory) return;
    setLoadingHistory(true);
    try {
      const res = await listConversations(10, offset);
      setConversations((prev) =>
        offset === 0 ? res.items : [...prev, ...res.items]
      );
      setHasMoreHistory(res.has_more);
      setHistoryLoaded(true);
    } catch {
      // Ignore transient errors
    } finally {
      setLoadingHistory(false);
    }
  };

  const handleSelectConversation = async (targetId: string) => {
    if (isStreaming || loadingConvo) return;
    setLoadingConvo(true);
    setErrorBanner(null);
    try {
      const rows = await getConversationMessages(targetId);
      setConversationId(targetId);
      setMessages(mapPersistedMessages(rows));
      setSelectedCitation(null);
      saveConversationPref(targetId);
      setShowHistory(false);
    } catch {
      setErrorBanner("Failed to load conversation history.");
    } finally {
      setLoadingConvo(false);
    }
  };

  useEffect(() => {
    listLLMProviders()
      .then((res) => {
        setProviders(res.providers);
        setSelectedProvider(res.default || "gemini");
      })
      .catch(() => {
        // Fallback options if backend is offline during initial mount
      });

    const savedConvoId = readConversationPref();
    if (!savedConvoId || savedConvoId === "new") {
      return;
    }

    getConversationMessages(savedConvoId)
      .then((rows) => {
        if (rows.length > 0) {
          setConversationId(savedConvoId);
          setMessages(mapPersistedMessages(rows));
        } else {
          clearConversationPref();
        }
      })
      .catch(() => {
        clearConversationPref();
      });
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [messages, stage]);

  const handleStop = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
    setStage(null);
  };

  const handleSend = async (query: string) => {
    const trimmed = query.trim();
    if (!trimmed || isStreaming) return;

    setErrorBanner(null);
    setInput("");
    setIsStreaming(true);
    setStage("connecting");

    setMessages((prev) => [
      ...prev,
      { role: "user", content: trimmed },
      { role: "assistant", content: "" },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat(
        trimmed,
        conversationId,
        {
          onStatus: (nextStage) => setStage(nextStage),
          onToken: (token) => {
            setMessages((prev) => {
              const updated = [...prev];
              const last = updated[updated.length - 1];
              if (last && last.role === "assistant") {
                updated[updated.length - 1] = {
                  ...last,
                  content: last.content + token,
                };
              }
              return updated;
            });
          },
          onCitations: (citations) => {
            setMessages((prev) => {
              const updated = [...prev];
              const last = updated[updated.length - 1];
              if (last && last.role === "assistant") {
                updated[updated.length - 1] = { ...last, citations };
              }
              return updated;
            });
          },
          onDone: (payload) => {
            setConversationId(payload.conversation_id);
            saveConversationPref(payload.conversation_id);
            setHistoryLoaded(false);
            setMessages((prev) => {
              const updated = [...prev];
              const last = updated[updated.length - 1];
              if (last && last.role === "assistant") {
                updated[updated.length - 1] = {
                  ...last,
                  id: payload.message_id,
                  answer_source: payload.answer_source,
                  grounding_verified: payload.grounding_verified,
                  ungrounded_tokens: payload.ungrounded_tokens,
                  verified_numbers_count: payload.verified_numbers_count,
                  grounding_warning: payload.grounding_warning,
                  confidence_pct: payload.confidence_pct,
                  confidence_level: payload.confidence_level,
                  status: payload.status as ChatMessage["status"],
                  trace_id: payload.trace_id,
                };
              }
              return updated;
            });
          },
          onError: (detail, retryAfter) => {
            const safeMsg =
              !detail || /https?:\/\/|status code|client error|server error/i.test(detail)
                ? "Service is temporarily busy. Please try again in a moment."
                : detail;
            setErrorBanner(
              retryAfter ? `${safeMsg} (Retry in ${retryAfter}s)` : safeMsg
            );
          },
        },
        controller.signal,
        selectedProvider,
        strictDocOnly
      );
    } catch (err: unknown) {
      if ((err as { name?: string })?.name !== "AbortError") {
        setErrorBanner("Connection interrupted. Please try again.");
      }
    } finally {
      setIsStreaming(false);
      setStage(null);
      abortRef.current = null;
    }
  };

  return (
    <div className="flex flex-col h-[72dvh] min-h-[420px] max-h-[620px] lg:h-[75dvh] lg:max-h-[620px] bg-white border border-zinc-200 rounded-2xl overflow-hidden shadow-sm">
      <div className="px-4 sm:px-6 py-3 bg-zinc-50 border-b border-zinc-200 flex flex-wrap sm:flex-nowrap justify-between items-center gap-2.5 sm:gap-3">
        <span
          className="min-w-0 flex-1 truncate text-xs font-bold text-zinc-500 uppercase tracking-wider"
          title={`Grounded RAG Chat${stage ? ` · ${stage}...` : ""}`}
        >
          Grounded RAG Chat {stage ? `· ${stage}...` : ""}
        </span>
        <div className="flex flex-wrap sm:flex-nowrap items-center gap-2 sm:gap-3 w-full sm:w-auto shrink-0 justify-between sm:justify-end">
          <div className="relative">
            <button
              type="button"
              onClick={() => {
                const next = !showHistory;
                setShowHistory(next);
                if (next && !historyLoaded) {
                  void loadHistoryPage(0);
                }
              }}
              disabled={isStreaming}
              className="text-xs px-2.5 py-1 rounded-lg border border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-100 hover:text-zinc-900 font-semibold disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >
              History
            </button>
            {showHistory && (
              <div className="absolute right-0 mt-1.5 w-[min(20rem,calc(100vw-2.5rem))] max-h-[45dvh] sm:max-h-72 overflow-y-auto bg-white border border-zinc-200 rounded-xl shadow-lg z-30 p-1.5 space-y-1">
                {loadingHistory && conversations.length === 0 ? (
                  <p className="text-xs text-zinc-400 px-3 py-2">
                    Loading history...
                  </p>
                ) : conversations.length === 0 ? (
                  <p className="text-xs text-zinc-400 px-3 py-2">
                    No previous chats yet.
                  </p>
                ) : (
                  <>
                    {conversations.map((c) => {
                      const isActive = c.conversation_id === conversationId;
                      return (
                        <button
                          key={c.conversation_id}
                          type="button"
                          onClick={() => handleSelectConversation(c.conversation_id)}
                          disabled={loadingConvo}
                          className={`w-full text-left px-3 py-2 rounded-lg text-xs transition-colors ${
                            isActive
                              ? "bg-blue-50 text-blue-800 border border-blue-200"
                              : "hover:bg-zinc-100 text-zinc-700"
                          }`}
                        >
                          <div className="font-semibold truncate">{c.title}</div>
                          <div className="text-[10px] text-zinc-400 mt-0.5 flex justify-between">
                            <span>{c.message_count} messages</span>
                            <span>
                              {c.updated_at
                                ? new Date(c.updated_at).toLocaleDateString()
                                : ""}
                            </span>
                          </div>
                        </button>
                      );
                    })}
                    {hasMoreHistory && (
                      <button
                        type="button"
                        onClick={() => void loadHistoryPage(conversations.length)}
                        disabled={loadingHistory}
                        className="w-full text-center text-xs font-semibold text-blue-600 hover:bg-blue-50 py-1.5 rounded-lg disabled:opacity-50"
                      >
                        {loadingHistory ? "Loading..." : "Load more (10)"}
                      </button>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={() => {
              setMessages([]);
              setConversationId(null);
              setSelectedCitation(null);
              setErrorBanner(null);
              setInput("");
              setShowHistory(false);
              saveConversationPref("new");
            }}
            disabled={isStreaming}
            className="text-xs px-2.5 py-1 rounded-lg border border-zinc-300 bg-white text-zinc-700 hover:bg-zinc-100 hover:text-zinc-900 font-semibold disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          >
            + New Chat
          </button>
        </div>
      </div>

      {errorBanner && (
        <div className="px-6 py-2.5 bg-red-50 border-b border-red-200 text-xs text-red-700">
          {errorBanner}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-3.5 sm:p-6 space-y-4 sm:space-y-5 bg-zinc-50/50">
        {messages.length === 0 ? (
          <div className="text-center text-zinc-400 mt-12 sm:mt-20 px-2">
            <h3 className="text-base sm:text-lg font-bold text-zinc-800 mb-1">
              Ask questions across your uploaded documents
            </h3>
            <p className="text-xs">
              Answers are grounded in hybrid search + reranking with verified page citations.
            </p>
          </div>
        ) : (
          messages.map((msg, idx) => (
            <div
              key={idx}
              className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
            >
              <div
                className={`max-w-[92%] sm:max-w-[85%] rounded-2xl px-4 sm:px-5 py-2.5 sm:py-3 break-words ${
                  msg.role === "user"
                    ? "bg-blue-600 text-white"
                    : "bg-white border border-zinc-200 text-zinc-800 shadow-sm"
                }`}
              >
                {msg.content ? (
                  msg.role === "assistant" ? (
                    renderContentWithCitations(
                      msg.content,
                      msg.citations,
                      setSelectedCitation
                    )
                  ) : (
                    <p className="whitespace-pre-wrap text-sm leading-relaxed">
                      {msg.content}
                    </p>
                  )
                ) : (
                  <p className="text-sm leading-relaxed">
                    {isStreaming && idx === messages.length - 1 ? "..." : ""}
                  </p>
                )}

                {msg.citations && msg.citations.length > 0 && (
                  <div className="mt-3 pt-2.5 border-t border-zinc-100 flex flex-wrap gap-1.5">
                    {msg.citations.map((c, cIdx) => (
                      <button
                        key={c.label}
                        onClick={() => setSelectedCitation(c)}
                        className="text-[11px] bg-blue-50 hover:bg-blue-100 text-blue-700 px-2 py-0.5 rounded font-medium"
                      >
                        [{cIdx + 1}] {c.filename}
                        {c.page_number ? ` p.${c.page_number}` : ""}
                      </button>
                    ))}
                  </div>
                )}

                {msg.role === "assistant" && msg.id && (
                  <div className="mt-2.5 pt-2 border-t border-zinc-100 flex items-center justify-between gap-2 text-[11px]">
                    <div className="flex items-center gap-2 flex-wrap">
                      {msg.answer_source === "document_grounded" &&
                        msg.grounding_verified === true && (
                          <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium">
                            Verified
                          </span>
                        )}
                      {msg.answer_source === "document_grounded" &&
                        msg.grounding_verified === false && (
                          <span
                            className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 font-medium"
                            title={
                              msg.ungrounded_tokens?.length
                                ? `Check source for: ${msg.ungrounded_tokens.join(", ")}`
                                : "Verify against cited source"
                            }
                          >
                            Verify Source
                          </span>
                        )}
                      {msg.answer_source === "general_knowledge" && (
                        <span className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 font-medium">
                          General AI
                        </span>
                      )}
                      {msg.status === "abstained" && (
                        <span className="px-2 py-0.5 rounded bg-zinc-100 text-zinc-600 font-medium">
                          No matching docs
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={async () => {
                          await submitFeedback(msg.id!, "up");
                          setMessages((prev) =>
                            prev.map((m, i) => (i === idx ? { ...m, feedback: "up" } : m))
                          );
                          setDownvoteIdx(null);
                        }}
                        className={`px-2 py-0.5 rounded border ${
                          msg.feedback === "up"
                            ? "bg-emerald-50 border-emerald-300 text-emerald-700"
                            : "border-zinc-200 text-zinc-500 hover:bg-zinc-50"
                        }`}
                        title="Helpful"
                      >
                        👍
                      </button>
                      <button
                        onClick={() => setDownvoteIdx(downvoteIdx === idx ? null : idx)}
                        className={`px-2 py-0.5 rounded border ${
                          msg.feedback === "down"
                            ? "bg-red-50 border-red-300 text-red-700"
                            : "border-zinc-200 text-zinc-500 hover:bg-zinc-50"
                        }`}
                        title="Report issue"
                      >
                        👎
                      </button>
                    </div>
                  </div>
                )}

                {downvoteIdx === idx && msg.id && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {FEEDBACK_REASONS.map((r) => (
                      <button
                        key={r.code}
                        onClick={async () => {
                          await submitFeedback(msg.id!, "down", r.code);
                          setMessages((prev) =>
                            prev.map((m, i) => (i === idx ? { ...m, feedback: "down" } : m))
                          );
                          setDownvoteIdx(null);
                        }}
                        className="text-[10px] px-2 py-0.5 rounded bg-red-50 hover:bg-red-100 text-red-700 border border-red-200"
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))
        )}
        <div ref={messagesEndRef} />
      </div>

      {selectedCitation && (
        <div className="px-4 sm:px-6 py-3 sm:py-4 max-h-[30dvh] overflow-y-auto bg-amber-50 border-t border-amber-200 text-xs text-zinc-800 space-y-1.5">
          <div className="flex justify-between items-center gap-4">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-bold text-amber-900">
                [{selectedCitation.label}] {selectedCitation.filename}
              </span>
              {selectedCitation.page_number !== null && (
                <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 font-medium">
                  Page {selectedCitation.page_number}
                </span>
              )}
              {selectedCitation.document_version_id && (
                <span className="px-1.5 py-0.5 rounded bg-white border border-amber-200 font-mono text-[10px] text-zinc-600">
                  ver: {selectedCitation.document_version_id.slice(0, 8)}
                </span>
              )}
              {selectedCitation.rerank_score != null && (
                <span className="px-1.5 py-0.5 rounded bg-white border border-amber-200 font-mono text-[10px] text-zinc-600">
                  rerank: {selectedCitation.rerank_score.toFixed(3)}
                </span>
              )}
            </div>
            <button
              onClick={() => setSelectedCitation(null)}
              className="text-zinc-400 hover:text-zinc-700 font-bold"
            >
              ✕
            </button>
          </div>
          <p className="text-zinc-700 bg-white/80 p-2.5 rounded-lg border border-amber-200/70 whitespace-pre-wrap leading-relaxed">
            {selectedCitation.quote}
          </p>
        </div>
      )}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleSend(input);
        }}
        className="p-3 sm:p-4 bg-white border-t border-zinc-200 space-y-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-500">
          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={strictDocOnly}
                onChange={(e) => setStrictDocOnly(e.target.checked)}
                disabled={isStreaming}
                className="rounded border-zinc-300 text-blue-600 focus:ring-blue-500"
              />
              <span className="font-medium text-zinc-700">Strict Doc-Only Mode</span>
            </label>
            {providers.length > 0 && (
              <div className="relative inline-flex items-center">
                <select
                  aria-label="LLM Provider"
                  value={selectedProvider}
                  onChange={(e) => setSelectedProvider(e.target.value)}
                  disabled={isStreaming}
                  className="appearance-none bg-transparent hover:bg-zinc-100 text-zinc-600 font-medium text-xs pl-2 pr-6 py-1 rounded-lg cursor-pointer outline-none focus:ring-2 focus:ring-blue-500 disabled:opacity-50 transition-colors"
                >
                  {providers.map((p) => (
                    <option key={p.id} value={p.id} disabled={!p.configured}>
                      {p.label}
                    </option>
                  ))}
                </select>
                <svg
                  className="w-3.5 h-3.5 text-zinc-400 pointer-events-none absolute right-1.5"
                  viewBox="0 0 20 20"
                  fill="currentColor"
                  aria-hidden="true"
                >
                  <path
                    fillRule="evenodd"
                    d="M5.23 7.21a.75.75 0 011.06.02L10 11.168l3.71-3.938a.75.75 0 111.08 1.04l-4.25 4.5a.75.75 0 01-1.08 0l-4.25-4.5a.75.75 0 01.02-1.06z"
                    clipRule="evenodd"
                  />
                </svg>
              </div>
            )}
          </div>
          <span className="text-[11px] text-zinc-400">
            {strictDocOnly
              ? "Abstains if evidence is below threshold"
              : "Allows labeled general AI fallback"}
          </span>
        </div>
        <div className="flex gap-2">
          <input
            ref={inputRef}
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask about your documents..."
            disabled={isStreaming}
            className="flex-1 min-w-0 py-2.5 px-3.5 sm:px-4 rounded-xl border border-zinc-300 focus:ring-2 focus:ring-blue-500 outline-none text-base sm:text-sm text-zinc-900"
          />
          {isStreaming ? (
            <button
              type="button"
              onClick={handleStop}
              className="px-4 py-2.5 bg-red-600 text-white rounded-xl text-sm font-semibold hover:bg-red-700 shrink-0"
            >
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              className="px-4 sm:px-5 py-2.5 bg-blue-600 text-white rounded-xl text-sm font-semibold disabled:bg-zinc-300 shrink-0"
            >
              Send
            </button>
          )}
        </div>
      </form>
    </div>
  );
}
