# Industry Benchmark Report

## Methodology

A **42-question stratified evaluation** was executed across three industry benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR with Gemini Vision fallback)—against the live cloud stack (Supabase PostgreSQL `pgvector` + `tsvector`, Upstash Redis, Jina Embeddings v3, Jina Reranker v2, and Gemini 2.5 Flash).

## Summary Metrics

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 12 | 1.000 | 1.000 | 1.000 | 1.000 | 33.3% | 33.3% | 58.3% | 4030 ms | 4596 ms | 5525 ms |
| **TAT-QA** | 15 | 1.000 | 1.000 | 1.000 | 0.950 | 66.7% | 66.7% | 66.7% | 3895 ms | 4733 ms | 4876 ms |
| **DocVQA** | 15 | 0.800 | 0.756 | 0.800 | 0.800 | 46.7% | 46.7% | 100.0% | 5041 ms | 7191 ms | 7498 ms |
| **Overall** | 42 | 0.929 | 0.913 | 0.929 | 0.911 | 50.0% | 50.0% | 76.2% | 4030 ms | 5654 ms | 6031 ms |

## Top 3 Failure Cases & Root-Cause Diagnosis

### 1. [FinanceBench] `financebench_id_00601`
- **Question:** What drove the reduction in SG&A expense as a percent of net sales in FY2023?
- **Expected:** Lower marketing expenses and leverage of incentive compensation due to higher sales. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.
- **Predicted:** Based on the provided documents, SG&A expenses as a percentage of net sales decreased to 23.5% compared to 23.9% in fiscal 2021 [chunk_0]. This reduction was primarily due to:
* Lower marketing expenses [chunk_0]
* Leverage of incentive compensation due to higher sales [chunk_0]

These were partiall
- **Diagnosis:** Table/span extraction mismatch or phrasing difference

### 2. [FinanceBench] `financebench_id_00603`
- **Question:** What drove the increase in Ulta Beauty's merchandise inventories balance at end of FY2023?
- **Expected:** Increase in Merchandise inventories balance was driven by the opening of 47 new stores. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.
- **Predicted:** Based on the provided documents, the $104.2 million increase in merchandise inventories at the end of the fourth quarter of fiscal 2022 (referred to as fiscal 2023 in the context of the fiscal year ending January 28, 2023) was primarily due to:

* The opening of 47 new stores since January 29, 2022 
- **Diagnosis:** Generation / grounding mismatch

### 3. [FinanceBench] `financebench_id_00605`
- **Question:** What percent of Ulta Beauty's total spend on stock repurchases for FY 2023 occurred in Q4 of FY2023?
- **Expected:** 36%. The answer here assumes FY2023 refers to the 12 months ended on January 28, 2023 (although the company refers to this period as its fiscal 2022.
- **Predicted:** I could not find that information in the indexed documents.
- **Diagnosis:** Table/span extraction mismatch or phrasing difference
