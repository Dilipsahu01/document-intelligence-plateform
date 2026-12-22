# Industry Benchmark Report

## Methodology

A **42-question stratified evaluation** was executed across three industry benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR with Gemini Vision fallback)—against the live cloud stack (Supabase PostgreSQL `pgvector` + `tsvector`, Upstash Redis, Jina Embeddings v3, Jina Reranker v2, and Gemini 2.5 Flash).

## Summary Metrics

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 12 | 1.000 | 1.000 | 1.000 | 1.000 | 41.7% | 66.7% | 75.0% | 3453 ms | 6210 ms | 8722 ms |
| **TAT-QA** | 15 | 1.000 | 1.000 | 1.000 | 0.950 | 73.3% | 86.7% | 86.7% | 3095 ms | 8933 ms | 18035 ms |
| **DocVQA** | 15 | 0.800 | 0.750 | 0.867 | 0.867 | 60.0% | 66.7% | 86.7% | 2892 ms | 10562 ms | 14564 ms |
| **Overall** | 42 | 0.929 | 0.911 | 0.952 | 0.935 | 59.5% | 73.8% | 83.3% | 3294 ms | 8722 ms | 10562 ms |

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
