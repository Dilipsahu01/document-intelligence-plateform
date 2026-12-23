# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""S3-compatible object storage service (MinIO locally, AWS S3 / Cloudflare R2 in cloud)."""

import asyncio
from functools import lru_cache
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import get_settings


class ObjectStorageService:
    """Async-friendly wrapper around boto3 S3 client."""

    def __init__(
        self,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket_name: str,
        region: str = "us-east-1",
    ) -> None:
        self.bucket_name = bucket_name
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
        )

    def _ensure_bucket_sync(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.bucket_name)
        except ClientError:
            self._client.create_bucket(Bucket=self.bucket_name)

    async def ensure_bucket(self) -> None:
        """Create the target bucket if it does not exist."""
        await asyncio.to_thread(self._ensure_bucket_sync)

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> str:
        """Upload raw bytes to object storage and return the storage key."""
        await self.ensure_bucket()
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket_name,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    async def download_bytes(self, key: str) -> bytes:
        """Download raw bytes for a given storage key."""
        resp = await asyncio.to_thread(
            self._client.get_object,
            Bucket=self.bucket_name,
            Key=key,
        )
        return await asyncio.to_thread(resp["Body"].read)

    async def delete_object(self, key: str) -> None:
        """Delete an object from storage."""
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self.bucket_name,
            Key=key,
        )


@lru_cache
def get_storage_service() -> ObjectStorageService:
    """Return a cached ObjectStorageService instance."""
    settings = get_settings()
    return ObjectStorageService(
        endpoint_url=settings.s3_endpoint_url,
        access_key=settings.s3_access_key_id,
        secret_key=settings.s3_secret_access_key,
        bucket_name=settings.s3_bucket_name,
        region=settings.s3_region,
    )
