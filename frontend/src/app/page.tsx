import ChatSection from "@/components/ChatSection";
import DocumentManager from "@/components/DocumentManager";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-zinc-50 pb-16">
      <header className="bg-white border-b border-zinc-200 mb-10">
        <div className="max-w-7xl mx-auto px-6 py-10">
          <h1 className="text-4xl font-black text-zinc-900 tracking-tight">
            Document <span className="text-blue-600">Intelligence</span>
          </h1>
          <p className="text-zinc-500 mt-2 text-sm max-w-2xl">
            Cloud-native RAG platform with multi-format ingestion (PDF, DOCX, TXT, PNG),
            hybrid pgvector + tsvector retrieval, reranking, and verified citations.
          </p>
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-6 grid grid-cols-1 lg:grid-cols-12 gap-8">
        <section className="lg:col-span-5">
          <DocumentManager />
        </section>
        <section className="lg:col-span-7">
          <ChatSection />
        </section>
      </div>
    </main>
  );
}
