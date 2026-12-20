"""Locust mixed-workload load test: concurrent ingestion uploads + SSE streaming chat."""

from locust import HttpUser, between, task


class DocumentIntelligenceUser(HttpUser):
    """Simulates concurrent document uploads, polling, and streaming chat."""

    wait_time = between(1, 3)

    @task(1)
    def health_check(self) -> None:
        self.client.get("/health")

    @task(2)
    def list_documents(self) -> None:
        self.client.get("/api/documents")

    @task(1)
    def upload_txt_document(self) -> None:
        content = b"Load test document: APAC Q3 revenue grew 24 percent."
        self.client.post(
            "/api/documents/upload",
            files={"file": ("loadtest.txt", content, "text/plain")},
        )

    @task(4)
    def stream_chat(self) -> None:
        with self.client.post(
            "/api/chat/stream",
            json={"query": "What was APAC Q3 revenue growth?"},
            stream=True,
            catch_response=True,
        ) as resp:
            if resp.status_code in (200, 429):
                for _ in resp.iter_lines():
                    pass
                resp.success()
            else:
                resp.failure(f"Unexpected status {resp.status_code}")
