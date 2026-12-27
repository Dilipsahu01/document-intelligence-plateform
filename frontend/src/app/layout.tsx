// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { TurnstileWidget } from "@/components/TurnstileWidget";
import { getSiteUrl } from "@/lib/site";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

const siteUrl = getSiteUrl();
const siteTitle = "Document Intelligence | Cloud-Native RAG Platform";
const siteDescription =
  "Upload PDF, DOCX, TXT, or scanned images and ask grounded questions with hybrid search, reranking, and verified page citations.";

export const metadata: Metadata = {
  metadataBase: new URL(siteUrl),
  title: {
    default: siteTitle,
    template: "%s | Document Intelligence",
  },
  description: siteDescription,
  keywords: [
    "Document Intelligence",
    "Hybrid RAG",
    "PDF Q&A",
    "OCR",
    "AI Document Search",
    "Reranking",
    "Verified Citations",
  ],
  authors: [{ name: "Dilip Sahu", url: "https://dilipsahu01.github.io/" }],
  creator: "Dilip Sahu",
  alternates: {
    canonical: "/",
  },
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-video-preview": -1,
      "max-image-preview": "large",
      "max-snippet": -1,
    },
  },
  openGraph: {
    type: "website",
    locale: "en_US",
    url: "/",
    siteName: "Document Intelligence",
    title: siteTitle,
    description: siteDescription,
  },
  twitter: {
    card: "summary_large_image",
    title: siteTitle,
    description: siteDescription,
  },
  ...(process.env.NEXT_PUBLIC_GOOGLE_SITE_VERIFICATION
    ? {
        verification: {
          google: process.env.NEXT_PUBLIC_GOOGLE_SITE_VERIFICATION,
        },
      }
    : {}),
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <TurnstileWidget>{children}</TurnstileWidget>
      </body>
    </html>
  );
}
