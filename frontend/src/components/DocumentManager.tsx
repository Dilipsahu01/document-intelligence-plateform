// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

"use client";

import React, { useState, useEffect, useRef } from "react";
import {
  deleteDocument,
  getJobStatus,
  listDocuments,
  listDocumentVersions,
  activateDocumentVersion,
  uploadDocument,
} from "@/lib/api";
import type {
  DocumentItem,
  DocumentVersionItem,
  IngestionJobStatus,
} from "@/types/document";

const STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  parsing: "Analyzing document",
  ocr: "Extracting text & visuals",
  chunking: "Structuring chunks",
  embedding: "Indexing vectors",
  indexed: "Indexed",
  failed: "Needs attention",
};

export default function DocumentManager() {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [activeJobs, setActiveJobs] = useState<Record<string, IngestionJobStatus>>({});
  const [versionsByDoc, setVersionsByDoc] = useState<Record<string, DocumentVersionItem[]>>({});
  const [isDragging, setIsDragging] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [deletingIds, setDeletingIds] = useState<Record<string, boolean>>({});
  const [showAllDocs, setShowAllDocs] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const refreshDocuments = async () => {
    try {
      const docs = await listDocuments();
      setDocuments(docs);
    } catch {
      // Backend might be offline during initial render
    }
  };

  useEffect(() => {
    refreshDocuments();
  }, []);

  // Poll active jobs until terminal state (indexed / failed)
  useEffect(() => {
    const pendingJobIds = Object.entries(activeJobs)
      .filter(([, job]) => job.status !== "indexed" && job.status !== "failed")
      .map(([id]) => id);

    if (pendingJobIds.length === 0) return;

    const timer = setInterval(async () => {
      for (const jobId of pendingJobIds) {
        try {
          const updated = await getJobStatus(jobId);
          if (updated.status === "indexed") {
            setActiveJobs((prev) => {
              const next = { ...prev };
              delete next[jobId];
              return next;
            });
            await refreshDocuments();
          } else {
            setActiveJobs((prev) => ({
              ...prev,
              [jobId]: { ...updated, filename: prev[jobId]?.filename },
            }));
            if (updated.status === "failed") {
              await refreshDocuments();
            }
          }
        } catch {
          // Ignore transient polling error
        }
      }
    }, 1500);

    return () => clearInterval(timer);
  }, [activeJobs]);

  const handleFiles = async (files: FileList | null, targetDocumentId?: string) => {
    if (!files || files.length === 0) return;
    setUploadError(null);
    setIsUploading(true);

    try {
      for (const file of Array.from(files)) {
        const res = await uploadDocument(file, targetDocumentId);
        if (res.job_id) {
          setActiveJobs((prev) => ({
            ...prev,
            [res.job_id!]: {
              job_id: res.job_id!,
              document_id: res.document_id,
              document_version_id: res.document_version_id,
              filename: file.name,
              status: res.status as IngestionJobStatus["status"],
              total_pages: 0,
              processed_pages: 0,
              attempt_count: 0,
              error_message: null,
            },
          }));
        }
      }
      await refreshDocuments();
    } catch (err: unknown) {
      const axiosErr = err as { response?: { data?: { detail?: string } } };
      const detail = axiosErr?.response?.data?.detail;
      const msg =
        detail && !/https?:\/\/|status code|client error|server error/i.test(detail)
          ? detail
          : "Upload failed. Please try again in a moment.";
      setUploadError(msg);
    } finally {
      setIsUploading(false);
    }
  };

  const handleDelete = async (documentId: string) => {
    if (deletingIds[documentId]) return;
    setDeletingIds((prev) => ({ ...prev, [documentId]: true }));
    try {
      await deleteDocument(documentId);
      setDocuments((prev) => prev.filter((d) => d.id !== documentId));
    } catch {
      setUploadError("Failed to delete document. Please try again.");
    } finally {
      setDeletingIds((prev) => {
        const copy = { ...prev };
        delete copy[documentId];
        return copy;
      });
    }
  };

  const toggleVersions = async (documentId: string) => {
    if (versionsByDoc[documentId]) {
      setVersionsByDoc((prev) => {
        const copy = { ...prev };
        delete copy[documentId];
        return copy;
      });
      return;
    }
    const versions = await listDocumentVersions(documentId);
    setVersionsByDoc((prev) => ({ ...prev, [documentId]: versions }));
  };

  const handleActivateVersion = async (documentId: string, versionId: string) => {
    await activateDocumentVersion(documentId, versionId);
    const versions = await listDocumentVersions(documentId);
    setVersionsByDoc((prev) => ({ ...prev, [documentId]: versions }));
    await refreshDocuments();
  };

  return (
    <div className="space-y-6">
      {/* Drag & Drop Upload Zone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsDragging(false);
          handleFiles(e.dataTransfer.files);
        }}
        onClick={() => fileInputRef.current?.click()}
        className={`cursor-pointer border-2 border-dashed rounded-2xl p-5 sm:p-8 text-center transition-colors ${
          isDragging
            ? "border-blue-500 bg-blue-50"
            : "border-zinc-300 bg-zinc-50 hover:border-zinc-400"
        }`}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"
          className="hidden"
          onChange={(e) => handleFiles(e.target.files)}
        />
        <p className="text-sm font-semibold text-zinc-800">
          {isUploading ? "Uploading..." : "Drag & drop documents here, or click to browse"}
        </p>
        <p className="text-xs text-zinc-500 mt-1">
          Supports PDF (native & scanned), DOCX, TXT, and PNG/JPG images
        </p>
      </div>

      {uploadError && (
        <div className="p-3 bg-red-50 border border-red-200 rounded-xl text-xs text-red-700">
          {uploadError}
        </div>
      )}

      {/* Active Ingestion Jobs (hide completed indexed jobs) */}
      {Object.values(activeJobs).filter((j) => j.status !== "indexed").length > 0 && (
        <div className="space-y-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-zinc-400">
            Ingestion Pipeline
          </h3>
          {Object.values(activeJobs)
            .filter((j) => j.status !== "indexed")
            .map((job) => (
            <div
              key={job.job_id}
              className="px-4 py-2.5 bg-white border border-zinc-200 rounded-xl text-xs space-y-1"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-zinc-700 truncate">
                  {job.filename || `Document ${job.document_id.slice(0, 8)}`}
                  {job.total_pages > 0 ? ` (${job.processed_pages}/${job.total_pages} pages)` : ""}
                </span>
                <span
                  className={`px-2.5 py-0.5 rounded-full font-semibold shrink-0 ${
                    job.status === "indexed"
                      ? "bg-emerald-50 text-emerald-700"
                      : job.status === "failed"
                      ? "bg-amber-50 text-amber-700"
                      : job.error_message?.startsWith("Retry attempt")
                      ? "bg-amber-50 text-amber-700"
                      : "bg-blue-50 text-blue-700"
                  }`}
                >
                  {job.error_message?.startsWith("Retry attempt") && job.status !== "failed" && job.status !== "indexed"
                    ? "Retrying (2/2)"
                    : STAGE_LABELS[job.status] || job.status}
                </span>
              </div>
              {job.status === "failed" && (
                <p className="text-[11px] text-amber-700">
                  {job.error_message ||
                    "Unable to process this file automatically. Please try re-uploading a cleaner or smaller copy."}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Document List */}
      <div className="space-y-3">
        <div className="flex justify-between items-center">
          <div className="flex items-center gap-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-zinc-400">
              Indexed Documents ({documents.length})
            </h3>
            {documents.length > 2 && (
              <button
                type="button"
                onClick={() => setShowAllDocs((prev) => !prev)}
                className="px-2 py-0.5 text-[11px] font-semibold rounded-full bg-zinc-100 hover:bg-zinc-200 text-zinc-600 transition-colors"
              >
                {showAllDocs ? "Show less" : `+${documents.length - 2} more`}
              </button>
            )}
          </div>
          <button
            onClick={refreshDocuments}
            className="text-xs text-blue-600 hover:underline font-medium"
          >
            Refresh
          </button>
        </div>

        {documents.length === 0 ? (
          <div className="p-5 sm:p-8 text-center border border-zinc-200 rounded-2xl bg-white text-sm text-zinc-500">
            No documents uploaded yet. Drop a PDF, DOCX, TXT, or PNG above to get started.
          </div>
        ) : (
          (showAllDocs ? documents : documents.slice(0, 2)).map((doc) => (
            <div
              key={doc.id}
              className="p-3.5 sm:p-4 bg-white border border-zinc-200 rounded-xl space-y-3"
            >
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 sm:gap-4">
                <div className="min-w-0">
                  <p className="font-semibold text-sm text-zinc-900 truncate">{doc.title}</p>
                  {doc.filename !== doc.title && (
                    <p className="text-xs text-zinc-400 truncate">{doc.filename}</p>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2 sm:shrink-0">
                  <span
                    className={`px-2.5 py-0.5 text-[11px] rounded-full font-semibold ${
                      doc.status === "indexed"
                        ? "bg-emerald-50 text-emerald-700"
                        : doc.status === "failed"
                        ? "bg-red-50 text-red-700"
                        : "bg-amber-50 text-amber-700"
                    }`}
                  >
                    {STAGE_LABELS[doc.status] || doc.status}
                  </span>
                  <label className="cursor-pointer text-xs px-2.5 py-1 border border-zinc-200 rounded-lg hover:bg-zinc-50 text-zinc-700">
                    New Version
                    <input
                      type="file"
                      className="hidden"
                      accept=".pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"
                      onChange={(e) => handleFiles(e.target.files, doc.id)}
                    />
                  </label>
                  <button
                    onClick={() => toggleVersions(doc.id)}
                    className="text-xs px-2.5 py-1 border border-zinc-200 rounded-lg hover:bg-zinc-50 text-zinc-700"
                  >
                    Versions
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(doc.id)}
                    disabled={Boolean(deletingIds[doc.id])}
                    className="text-xs px-2.5 py-1 border border-red-200 rounded-lg hover:bg-red-50 text-red-600 disabled:opacity-60 disabled:cursor-not-allowed"
                  >
                    {deletingIds[doc.id] ? "Deleting..." : "Delete"}
                  </button>
                </div>
              </div>

              {versionsByDoc[doc.id] && (
                <div className="pt-2 border-t border-zinc-100 space-y-1.5">
                  {versionsByDoc[doc.id].map((v) => (
                    <div
                      key={v.id}
                      className="flex items-center justify-between text-xs text-zinc-600"
                    >
                      <span>
                        v{v.version_number} · {v.status}
                        {v.page_count ? ` · ${v.page_count}p` : ""}
                      </span>
                      {v.is_active ? (
                        <span className="text-emerald-600 font-semibold">Active</span>
                      ) : (
                        <button
                          onClick={() => handleActivateVersion(doc.id, v.id)}
                          className="text-blue-600 hover:underline"
                        >
                          Activate
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
