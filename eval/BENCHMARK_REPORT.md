# Industry Benchmark Report

## Methodology

A **72-question stratified evaluation** was executed across three industry benchmarks—**FinanceBench** (SEC 10-K/10-Q PDFs), **TAT-QA** (hybrid financial tables and narrative prose), and **DocVQA** (scanned document PNG images processed via Tesseract 5 OCR with Gemini Vision fallback)—against PostgreSQL (`pgvector` + `tsvector`), Redis, `jina-embeddings-v3`, `jina-reranker-v3.5`, and `gemini-2.5-flash`.

## Summary Metrics

| Benchmark | N | Dense R@5 | Dense MRR | Hybrid+Rerank R@5 | Hybrid+Rerank MRR | Numeric/Span Match | LLM-Judge Correct | Grounding Pass Rate | p50 Latency | p90 Latency | p95 Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **FinanceBench** | 24 | 0.682 | 0.492 | 0.955 | 0.742 | 33.3% | 70.8% | 62.5% | 5246 ms | 15853 ms | 17796 ms |
| **TAT-QA** | 24 | 0.792 | 0.771 | 0.875 | 0.826 | 66.7% | 79.2% | 66.7% | 4389 ms | 6475 ms | 6990 ms |
| **DocVQA** | 24 | 0.708 | 0.654 | 0.792 | 0.792 | 70.8% | 70.8% | 83.3% | 4559 ms | 11493 ms | 11699 ms |
| **Overall** | 72 | 0.729 | 0.643 | 0.871 | 0.788 | 56.9% | 73.6% | 70.8% | 4886 ms | 10262 ms | 13979 ms |

## Top 3 Failure Cases & Root-Cause Diagnosis

### 1. [FinanceBench] `financebench_id_00822`
- **Question:** Were there any board member nominees who had substantially more votes against joining than the other nominees?
- **Expected:** Yes, his name is Richard A. Johnson
- **Predicted:** I could not find high-confidence evidence in the indexed documents.
- **Diagnosis:** Low-confidence abstention (rerank score below threshold)

### 2. [FinanceBench] `financebench_id_01902`
- **Question:** Which Best Buy product category performed the best (by top line) in the domestic (USA) Market during Q2 of FY2024?
- **Expected:** The entertainment segment experienced the highest growth of 9% during Q2 FY2024, primarily from gaming division.
- **Predicted:** Based on the Domestic revenue by product category for the three months ended July 29, 2023 (Q2 of fiscal 2024), the top-performing category by top line was **Computing and Mobile Phones**, with revenue of $3,674 million [chunk_0]. 

For comparison, the revenue breakdown for the other domestic catego
- **Diagnosis:** Generation / grounding mismatch

### 3. [FinanceBench] `financebench_id_01936`
- **Question:** What is the nature & purpose of AMCOR's restructuring liability as oF Q2 of FY2023 close?
- **Expected:** 87% of the total restructuring liability is related Employee liabilities.
- **Predicted:** Based on the provided documents for the period ended December 31, 2022 (corresponding to Q2 of fiscal 2023), AMCOR's restructuring activities were primarily comprised of activities related to the Russia-Ukraine conflict [chunk_3]. Additionally, prior restructuring activities (such as those in the th
- **Diagnosis:** Table/span extraction mismatch or phrasing difference
