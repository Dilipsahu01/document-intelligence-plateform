// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

import { ImageResponse } from "next/og";

export const alt = "Document Intelligence | Cloud-Native RAG Platform";
export const size = {
  width: 1200,
  height: 630,
};
export const contentType = "image/png";

const FEATURES = [
  "Hybrid Vector + Full-Text Search",
  "Cross-Encoder Reranking",
  "Verified Page Citations",
  "OCR & Vision Fallback",
];

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "64px 72px",
          background: "linear-gradient(135deg, #09090b 0%, #18181b 60%, #1e293b 100%)",
          color: "#fafafa",
          fontFamily: "sans-serif",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "12px",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              padding: "8px 18px",
              borderRadius: "9999px",
              background: "rgba(37, 99, 235, 0.18)",
              border: "1px solid rgba(96, 165, 250, 0.4)",
              color: "#93c5fd",
              fontSize: "18px",
              fontWeight: 700,
              letterSpacing: "0.08em",
            }}
          >
            CLOUD-NATIVE HYBRID RAG
          </div>
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "20px",
          }}
        >
          <div
            style={{
              display: "flex",
              fontSize: "72px",
              fontWeight: 900,
              letterSpacing: "-0.03em",
              lineHeight: 1.05,
            }}
          >
            <span>Document&nbsp;</span>
            <span style={{ color: "#3b82f6" }}>Intelligence</span>
          </div>

          <div
            style={{
              display: "flex",
              fontSize: "28px",
              lineHeight: 1.4,
              color: "#d4d4d8",
              maxWidth: "980px",
            }}
          >
            Upload PDF, DOCX, TXT, or scanned images and ask grounded questions with
            hybrid search, reranking, and clickable page citations.
          </div>
        </div>

        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            borderTop: "1px solid rgba(255, 255, 255, 0.12)",
            paddingTop: "28px",
          }}
        >
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "12px",
            }}
          >
            {FEATURES.map((feature) => (
              <div
                key={feature}
                style={{
                  display: "flex",
                  padding: "8px 16px",
                  borderRadius: "10px",
                  background: "rgba(255, 255, 255, 0.06)",
                  border: "1px solid rgba(255, 255, 255, 0.12)",
                  fontSize: "18px",
                  color: "#e4e4e7",
                }}
              >
                {feature}
              </div>
            ))}
          </div>

          <div
            style={{
              display: "flex",
              fontSize: "20px",
              fontWeight: 700,
              color: "#a1a1aa",
              letterSpacing: "0.05em",
            }}
          >
            DILIP SAHU
          </div>
        </div>
      </div>
    ),
    {
      ...size,
    }
  );
}
