# Industry Benchmark Report

## Methodology

A **63-question stratified evaluation** was executed across three industry benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR with Gemini Vision fallback)—against the live cloud stack (Supabase PostgreSQL `pgvector` + `tsvector`, Upstash Redis, Jina Embeddings v3, Jina Reranker v2, and Gemini 2.5 Flash).

## Summary Metrics

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 15 | 0.800 | 0.617 | 0.867 | 0.669 | 26.7% | 60.0% | 66.7% | 4017 ms | 11005 ms | 11611 ms |
| **TAT-QA** | 24 | 0.833 | 0.800 | 0.833 | 0.733 | 58.3% | 79.2% | 75.0% | 3319 ms | 7779 ms | 10071 ms |
| **DocVQA** | 24 | 0.750 | 0.681 | 0.792 | 0.771 | 62.5% | 62.5% | 83.3% | 4781 ms | 9200 ms | 11697 ms |
| **Overall** | 63 | 0.794 | 0.711 | 0.825 | 0.732 | 52.4% | 68.3% | 76.2% | 4017 ms | 9200 ms | 11611 ms |

## Top 3 Failure Cases & Root-Cause Diagnosis

### 1. [FinanceBench] `financebench_id_00822`
- **Question:** Were there any board member nominees who had substantially more votes against joining than the other nominees?
- **Expected:** Yes, his name is Richard A. Johnson
- **Predicted:** I could not find high-confidence evidence in the indexed documents.
- **Diagnosis:** Low-confidence abstention (rerank score below threshold)

### 2. [FinanceBench] `financebench_id_01930`
- **Question:** How much was the Real change in Sales for AMCOR in FY 2023 vs FY 2022, if we exclude the impact of FX movement, passthrough costs and one-off items?
- **Expected:** The Real Growth was flat in FY 2023 vs FY 2022.
- **Predicted:** To find the real change in net sales for Amcor excluding the pass-through of raw material costs, currency impacts, and acquisitions, disposed, and ceased operations (one-off items), we look at the period results provided in the documents:

For the six months ended December 31, 2022 (compared to the 
- **Diagnosis:** Table/span extraction mismatch or phrasing difference

### 3. [FinanceBench] `financebench_id_01902`
- **Question:** Which Best Buy product category performed the best (by top line) in the domestic (USA) Market during Q2 of FY2024?
- **Expected:** The entertainment segment experienced the highest growth of 9% during Q2 FY2024, primarily from gaming division.
- **Predicted:** Based on the Domestic revenue by product category for the three months ended July 29, 2023 (during fiscal 2024), the top-performing product category by top line was **Computing and Mobile Phones**, with revenue of $3,674 million [chunk_0].
- **Diagnosis:** Generation / grounding mismatch
