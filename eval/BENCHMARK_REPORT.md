# Industry Benchmark Report

## Methodology

A **42-question stratified evaluation** was executed across three industry benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR with Gemini Vision fallback)—against the live cloud stack (Supabase PostgreSQL `pgvector` + `tsvector`, Upstash Redis, Jina Embeddings v3, Jina Reranker v2, and Gemini 2.5 Flash).

## Summary Metrics

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 12 | 1.000 | 0.817 | 0.900 | 0.703 | 41.7% | 66.7% | 75.0% | 5099 ms | 14674 ms | 14685 ms |
| **TAT-QA** | 15 | 0.933 | 0.933 | 0.933 | 0.850 | 73.3% | 86.7% | 86.7% | 5168 ms | 8520 ms | 24395 ms |
| **DocVQA** | 15 | 0.733 | 0.733 | 0.867 | 0.867 | 60.0% | 66.7% | 86.7% | 5246 ms | 9650 ms | 11167 ms |
| **Overall** | 42 | 0.875 | 0.829 | 0.900 | 0.820 | 59.5% | 73.8% | 83.3% | 5164 ms | 9650 ms | 14674 ms |

## Top 3 Failure Cases & Root-Cause Diagnosis

### 1. [FinanceBench] `financebench_id_00603`
- **Question:** What drove the increase in Ulta Beauty's merchandise inventories balance at end of FY2023?
- **Expected:** Increase in Merchandise inventories balance was driven by the opening of 47 new stores. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.
- **Predicted:** I could not find that information in the indexed documents.
- **Diagnosis:** Table/span extraction mismatch or phrasing difference

### 2. [FinanceBench] `financebench_id_00605`
- **Question:** What percent of Ulta Beauty's total spend on stock repurchases for FY 2023 occurred in Q4 of FY2023?
- **Expected:** 36%. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.
- **Predicted:** I could not find that information in the indexed documents.
- **Diagnosis:** Table/span extraction mismatch or phrasing difference

### 3. [FinanceBench] `financebench_id_00606`
- **Question:** Did Ulta Beauty's wages expense as a percent of net sales increase or decrease in FY2023?
- **Expected:** Wages expense as a percent of net sales increased in FY2023. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.
- **Predicted:** I could not find that information in the indexed documents.
- **Diagnosis:** Table/span extraction mismatch or phrasing difference
