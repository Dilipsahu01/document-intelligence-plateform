"use client";

import React, { useState, useRef, useEffect } from "react";
import { listLLMProviders, streamChat, submitFeedback } from "@/lib/api";
import type {
  ChatMessage,
  CitationItem,
  LLMProviderOption,
} from "@/types/document";

const FEEDBACK_REASONS = [
  { code: "hallucination", label: "Inaccurate / Hallucinated" },
  { code: "missing_info", label: "Missing Info" },
  { code: "wrong_citation", label: "Wrong Citation" },
  { code: "outdated", label: "Outdated" },
];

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

  const abortRef = useRef<AbortController | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    listLLMProviders()
      .then((res) => {
        setProviders(res.providers);
        setSelectedProvider(res.default || "gemini");
      })
      .catch(() => {
        // Fallback options if backend is offline during initial mount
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
                  status: payload.status as ChatMessage["status"],
                  trace_id: payload.trace_id,
                };
              }
              return updated;
            });
          },
          onError: (detail, retryAfter) => {
            setErrorBanner(
              retryAfter ? `${detail} (Retry in ${retryAfter}s)` : detail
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
    <div className="flex flex-col h-[620px] bg-white border border-zinc-200 rounded-2xl overflow-hidden shadow-sm">
      <div className="px-6 py-3 bg-zinc-50 border-b border-zinc-200 flex justify-between items-center gap-3">
        <span className="text-xs font-bold text-zinc-500 uppercase tracking-wider">
          Grounded RAG Chat {stage ? `· ${stage}...` : ""}
        </span>
        <div className="flex items-center gap-3">
          {providers.length > 0 && (
            <select
              aria-label="LLM Provider"
              value={selectedProvider}
              onChange={(e) => setSelectedProvider(e.target.value)}
              disabled={isStreaming}
              className="text-xs bg-white border border-zinc-300 rounded-lg px-2.5 py-1 text-zinc-700 outline-none focus:ring-2 focus:ring-blue-500"
            >
              {providers.map((p) => (
                <option key={p.id} value={p.id} disabled={!p.configured}>
                  {p.label}
                  {!p.configured ? " (No API Key)" : ""}
                </option>
              ))}
            </select>
          )}
          {messages.length > 0 && (
            <button
              onClick={() => {
                setMessages([]);
                setConversationId(null);
                setSelectedCitation(null);
              }}
              className="text-xs text-zinc-400 hover:text-red-500 font-semibold"
            >
              New Chat
            </button>
          )}
        </div>
      </div>

      {errorBanner && (
        <div className="px-6 py-2.5 bg-red-50 border-b border-red-200 text-xs text-red-700">
          {errorBanner}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-6 space-y-5 bg-zinc-50/50">
        {messages.length === 0 ? (
          <div className="text-center text-zinc-400 mt-20">
            <h3 className="text-lg font-bold text-zinc-800 mb-1">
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
                className={`max-w-[85%] rounded-2xl px-5 py-3 ${
                  msg.role === "user"
                    ? "bg-blue-600 text-white"
                    : "bg-white border border-zinc-200 text-zinc-800 shadow-sm"
                }`}
              >
                <p className="whitespace-pre-wrap text-sm leading-relaxed">
                  {msg.content || (isStreaming && idx === messages.length - 1 ? "..." : "")}
                </p>

                {msg.citations && msg.citations.length > 0 && (
                  <div className="mt-3 pt-2.5 border-t border-zinc-100 flex flex-wrap gap-1.5">
                    {msg.citations.map((c) => (
                      <button
                        key={c.label}
                        onClick={() => setSelectedCitation(c)}
                        className="text-[11px] bg-blue-50 hover:bg-blue-100 text-blue-700 px-2 py-0.5 rounded font-medium"
                      >
                        [{c.label}] {c.filename}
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
                            Verified from Documents
                            {(msg.verified_numbers_count ?? 0) > 0
                              ? ` (${msg.verified_numbers_count})`
                              : ""}
                          </span>
                        )}
                      {msg.answer_source === "general_knowledge" && (
                        <span className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 font-medium">
                          General AI Explanation — Not in Documents
                        </span>
                      )}
                      {msg.answer_source === "document_grounded" &&
                        msg.grounding_verified === false && (
                          <span
                            className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 font-medium"
                            title={
                              msg.ungrounded_tokens?.length
                                ? `Ungrounded: ${msg.ungrounded_tokens.join(", ")}`
                                : undefined
                            }
                          >
                            Low Confidence — Verify Source
                            {msg.ungrounded_tokens?.length
                              ? ` (${msg.ungrounded_tokens.slice(0, 3).join(", ")})`
                              : ""}
                          </span>
                        )}
                      {msg.status === "abstained" && (
                        <span className="px-2 py-0.5 rounded bg-zinc-100 text-zinc-600 font-medium">
                          Low-confidence abstention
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
        <div className="px-6 py-4 bg-amber-50 border-t border-amber-200 text-xs text-zinc-800 space-y-1.5">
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
        className="p-4 bg-white border-t border-zinc-200 space-y-2.5"
      >
        <div className="flex items-center justify-between text-xs text-zinc-500">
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
          <span className="text-[11px] text-zinc-400">
            {strictDocOnly
              ? "Abstains if evidence is below threshold"
              : "Allows labeled general AI fallback"}
          </span>
        </div>
        <div className="flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask about your documents..."
            disabled={isStreaming}
            className="flex-1 py-2.5 px-4 rounded-xl border border-zinc-300 focus:ring-2 focus:ring-blue-500 outline-none text-sm text-zinc-900"
          />
          {isStreaming ? (
            <button
              type="button"
              onClick={handleStop}
              className="px-4 py-2.5 bg-red-600 text-white rounded-xl text-sm font-semibold hover:bg-red-700"
            >
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim()}
              className="px-5 py-2.5 bg-blue-600 text-white rounded-xl text-sm font-semibold disabled:bg-zinc-300"
            >
              Send
            </button>
          )}
        </div>
      </form>
    </div>
  );
}
