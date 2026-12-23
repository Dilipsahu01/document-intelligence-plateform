// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

import AccessGate from "@/components/AccessGate";
import ChatSection from "@/components/ChatSection";
import DocumentManager from "@/components/DocumentManager";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-zinc-50 pb-8 sm:pb-16">
      <header className="bg-white border-b border-zinc-200 mb-6 sm:mb-10">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-5 sm:py-8 flex flex-col md:flex-row md:items-center md:justify-between gap-4 sm:gap-6">
          <div>
            <h1 className="text-3xl sm:text-4xl font-black text-zinc-900 tracking-tight">
              Document <span className="text-blue-600">Intelligence</span>
            </h1>
            <p className="text-zinc-500 mt-2 text-sm max-w-2xl">
              Upload PDFs, Word documents, text files, or scanned images—then ask questions
              and verify every answer with hybrid search, reranking, and clickable page citations.
            </p>
          </div>

          <div className="flex flex-col items-start md:items-end text-left md:text-right space-y-1.5 shrink-0">
            <div className="text-lg font-black tracking-wider text-zinc-900 uppercase leading-tight">
              DILIP SAHU
            </div>
            <div className="flex flex-wrap items-center md:justify-end gap-x-2.5 gap-y-1 text-xs text-zinc-600">
              <a
                href="mailto:dilipsahuop@gmail.com"
                className="hover:text-blue-600 transition-colors"
              >
                dilipsahuop@gmail.com
              </a>
              <span className="text-zinc-300">|</span>
              <a
                href="https://dilipsahu01.github.io/"
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium hover:text-blue-600 transition-colors"
              >
                Portfolio
              </a>
              <span className="text-zinc-300">|</span>
              <a
                href="https://dilipsahu01.github.io/Dilip_Sahu_Resume.pdf"
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium hover:text-blue-600 transition-colors"
              >
                Resume
              </a>
            </div>
            <nav
              aria-label="Author links"
              className="flex flex-wrap items-center md:justify-end gap-x-3.5 gap-y-1 text-xs font-medium text-zinc-700"
            >
              <a
                href="https://github.com/Dilipsahu01/"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 hover:text-blue-600 transition-colors"
              >
                <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.56 0-.28-.01-1.02-.02-2-3.2.7-3.88-1.54-3.88-1.54-.52-1.33-1.28-1.69-1.28-1.69-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.7 1.26 3.36.96.1-.75.4-1.26.73-1.55-2.55-.29-5.24-1.28-5.24-5.68 0-1.25.45-2.28 1.19-3.08-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.17 1.18a11.03 11.03 0 0 1 5.77 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.59.23 2.76.11 3.05.74.8 1.19 1.83 1.19 3.08 0 4.41-2.69 5.39-5.26 5.67.41.36.78 1.06.78 2.14 0 1.55-.01 2.8-.01 3.18 0 .31.21.67.8.56A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z" />
                </svg>
                GitHub
              </a>
              <a
                href="https://www.linkedin.com/in/dilip-sahu-7b8789324/"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 hover:text-blue-600 transition-colors"
              >
                <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M19 3a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h14Zm-.5 15.5v-5.3a3.26 3.26 0 0 0-3.26-3.26c-.85 0-1.84.52-2.28 1.3v-1.11h-2.79v8.37h2.79v-4.93c0-.77.62-1.4 1.39-1.4a1.4 1.4 0 0 1 1.4 1.4v4.93h2.75ZM6.88 8.56a1.68 1.68 0 0 0 1.68-1.68c0-.93-.75-1.69-1.68-1.69a1.69 1.69 0 0 0-1.69 1.69c0 .93.76 1.68 1.69 1.68Zm1.39 9.94v-8.37H5.5v8.37h2.77Z" />
                </svg>
                LinkedIn
              </a>
              <a
                href="https://leetcode.com/u/dilip_sahu01/"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 hover:text-blue-600 transition-colors"
              >
                <svg className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M13.483 0a1.374 1.374 0 0 0-.961.438L7.116 6.226l-3.854 4.126a5.266 5.266 0 0 0-1.209 2.104 5.35 5.35 0 0 0-.125.513 5.527 5.527 0 0 0 .062 2.362 5.83 5.83 0 0 0 .349 1.017 5.938 5.938 0 0 0 1.271 1.818l4.277 4.193.039.038c2.248 2.165 5.852 2.133 8.063-.074l2.396-2.392c.54-.54.54-1.414.003-1.955a1.378 1.378 0 0 0-1.951-.003l-2.396 2.392a3.021 3.021 0 0 1-4.205.038l-.02-.019-4.276-4.193c-.652-.64-.972-1.469-.948-2.263a2.68 2.68 0 0 1 .066-.523 2.545 2.545 0 0 1 .619-1.164L9.13 8.114c1.058-1.134 3.204-1.27 4.43-.278l3.501 2.831c.593.48 1.461.387 1.94-.207a1.384 1.384 0 0 0-.207-1.943l-3.5-2.831c-.8-.647-1.766-1.045-2.774-1.202l2.015-2.158A1.384 1.384 0 0 0 13.483 0Zm-2.866 12.815a1.38 1.38 0 0 0-1.38 1.382 1.38 1.38 0 0 0 1.38 1.382H20.79a1.38 1.38 0 0 0 1.38-1.382 1.38 1.38 0 0 0-1.38-1.382h-10.173Z" />
                </svg>
                LeetCode
              </a>
            </nav>
          </div>
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-4 sm:px-6">
        <AccessGate>
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 lg:gap-8">
            <section className="lg:col-span-5">
              <DocumentManager />
            </section>
            <section className="lg:col-span-7">
              <ChatSection />
            </section>
          </div>
        </AccessGate>
      </div>
    </main>
  );
}
