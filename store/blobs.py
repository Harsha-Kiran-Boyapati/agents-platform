"""Where a checkpoint's archive lives: an S3-compatible bucket (Fly Tigris) when
`BUCKET_NAME` is set, else the checkpoint row itself (local runs, tests).

Rows say which one holds theirs (`blob_key` is set or `data` is), so switching the
setting never strands an old version.
"""
from __future__ import annotations

import os

_client = None


def enabled() -> bool:
    return bool(os.environ.get("BUCKET_NAME"))


def _s3():
    global _client
    if _client is None:
        import boto3                      # lazy: only the deployed server needs it
        _client = boto3.client("s3")      # endpoint, region and keys come from AWS_* env
    return _client


def put(key: str, data: bytes) -> None:
    _s3().put_object(Bucket=os.environ["BUCKET_NAME"], Key=key, Body=data,
                     ContentType="application/gzip")


def get(key: str) -> bytes:
    return _s3().get_object(Bucket=os.environ["BUCKET_NAME"], Key=key)["Body"].read()
