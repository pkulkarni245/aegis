"""
s3_storage.py
=============
Storage utility to fetch manifest and Puffin files from S3 / MinIO or local filesystem.
"""

import os
import urllib.parse
from typing import Optional
import boto3
from botocore.client import Config
from botocore.exceptions import ClientError


class StorageReader:
    """
    Unified reader for S3 (MinIO / AWS) and local file URIs.
    """

    def __init__(
        self,
        s3_endpoint_url: Optional[str] = None,
        aws_access_key_id: Optional[str] = None,
        aws_secret_access_key: Optional[str] = None,
        region_name: str = "us-east-1",
    ):
        self.s3_endpoint_url = s3_endpoint_url or os.getenv("AWS_S3_ENDPOINT", "http://minio:9000")
        # Local dev credentials must be provided via environment variables (no hardcoded defaults)
        self.aws_access_key = aws_access_key_id or os.getenv("AWS_ACCESS_KEY_ID", "")
        self.aws_secret_key = aws_secret_access_key or os.getenv("AWS_SECRET_ACCESS_KEY", "")
        self.region_name = region_name or os.getenv("AWS_REGION", "us-east-1")

        self._s3_client = None

    @property
    def s3_client(self):
        if self._s3_client is None:
            self._s3_client = boto3.client(
                "s3",
                endpoint_url=self.s3_endpoint_url,
                aws_access_key_id=self.aws_access_key,
                aws_secret_access_key=self.aws_secret_key,
                region_name=self.region_name,
                config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
            )
        return self._s3_client

    def read_bytes(self, uri: str) -> bytes:
        """
        Reads raw binary content from an S3 or local URI.
        Supported URI schemes: s3://, s3a://, file://, or absolute / relative paths.
        """
        if not uri:
            raise ValueError("URI cannot be empty")

        if uri.startswith("s3://") or uri.startswith("s3a://"):
            parsed = urllib.parse.urlparse(uri)
            bucket = parsed.netloc
            key = parsed.path.lstrip("/")
            try:
                response = self.s3_client.get_object(Bucket=bucket, Key=key)
                return response["Body"].read()
            except ClientError as e:
                raise FileNotFoundError(f"Failed to read S3 object s3://{bucket}/{key}: {e}")

        elif uri.startswith("file://"):
            parsed = urllib.parse.urlparse(uri)
            file_path = parsed.path
            with open(file_path, "rb") as f:
                return f.read()

        else:
            # Local filesystem path
            if os.path.exists(uri):
                with open(uri, "rb") as f:
                    return f.read()
            # If path format is bucket/key without scheme
            if "/" in uri:
                parts = uri.split("/", 1)
                try:
                    response = self.s3_client.get_object(Bucket=parts[0], Key=parts[1])
                    return response["Body"].read()
                except Exception:
                    pass

            raise FileNotFoundError(f"Could not resolve or read URI: {uri}")
