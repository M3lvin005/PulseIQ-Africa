"""Exercise the pilot's real S3 endpoint; never substitutes for a running server.

Only disposable objects below a fresh probe UUID are removed. Credentials come
from the explicitly configured AWS environment, not command arguments or logs.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


class ProbeFailure(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def checksum(payload: bytes) -> str:
    return base64.b64encode(hashlib.sha256(payload).digest()).decode("ascii")


def validate_endpoint(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".localhost")
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
    ):
        raise ProbeFailure("explicit_local_pilot_https_origin_required")
    return value


def multipart(fields: Mapping[str, str], payload: bytes) -> tuple[bytes, str]:
    if len(fields) > 32 or len(payload) > 1024:
        raise ProbeFailure("probe_body_limit")
    boundary = "pulseiq-probe-" + uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", name) or not isinstance(value, str) or len(value) > 16384:
            raise ProbeFailure("unexpected_presigned_fields")
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        parts.append(value.encode() + b"\r\n")
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="probe.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n".encode()
        + payload
        + f"\r\n--{boundary}--\r\n".encode()
    )
    body = b"".join(parts)
    if len(body) > 65536:
        raise ProbeFailure("probe_body_limit")
    return body, "multipart/form-data; boundary=" + boundary


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def uploader(ca_file: Path) -> Callable[[str, Mapping[str, str], bytes], int]:
    context = ssl.create_default_context(cafile=str(ca_file))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context), NoRedirect()
    )

    def send(url: str, fields: Mapping[str, str], payload: bytes) -> int:
        body, content_type = multipart(fields, payload)
        request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": content_type})
        try:
            with opener.open(request, timeout=10) as response:
                response.read(4097)
                return int(response.status)
        except urllib.error.HTTPError as error:
            error.close()
            return error.code

    return send


def run_probe(
    client: Any,
    *,
    bucket: str,
    endpoint: str,
    expected_owner: str,
    post: Callable[[str, Mapping[str, str], bytes], int],
    addressing_style: str = "path",
) -> dict[str, Any]:
    endpoint = validate_endpoint(endpoint)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket) or not re.fullmatch(r"[0-9]{12}", expected_owner):
        raise ProbeFailure("invalid_probe_scope")
    if addressing_style not in {"path", "virtual"}:
        raise ProbeFailure("invalid_addressing_style")
    expected_upload = (
        endpoint + "/" + bucket if addressing_style == "path" else "https://" + bucket + "." + urlsplit(endpoint).netloc
    )
    prefix = "_pulseiq-contract-probe/" + str(uuid4()) + "/"
    payload = b"record,value\n0001,7\n"
    keys = [prefix + name for name in ("valid.csv", "bad-checksum.csv", "bad-size.csv", "normalized.bin", "copied.csv")]
    cleanup_failures = 0

    def head(key: str, expected: bytes = payload) -> dict[str, Any]:
        value = client.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED", ExpectedBucketOwner=expected_owner)
        if value.get("ChecksumSHA256") != checksum(expected) or value.get("ContentLength") != len(expected):
            raise ProbeFailure("head_checksum_or_size_mismatch")
        return value

    try:
        for index, body in enumerate((payload, b"x" * len(payload), payload + b"x")):
            fields = {
                "Content-Type": "text/csv",
                "success_action_status": "201",
                "x-amz-checksum-algorithm": "SHA256",
                "x-amz-checksum-sha256": checksum(body if index == 2 else payload),
                "x-amz-server-side-encryption": "AES256",
            }
            conditions: list[Any] = [{name: value} for name, value in fields.items()]
            conditions.append(["content-length-range", len(payload), len(payload)])
            form = client.generate_presigned_post(
                Bucket=bucket, Key=keys[index], Fields=fields, Conditions=conditions, ExpiresIn=60
            )
            if form.get("url", "").rstrip("/") != expected_upload:
                raise ProbeFailure("presigned_upload_origin_or_path_mismatch")
            code = post(form["url"], form["fields"], body)
            if index == 0:
                if code != 201:
                    raise ProbeFailure("valid_presigned_post_rejected")
                head(keys[0])
            elif not 400 <= code < 500:
                raise ProbeFailure("invalid_checksum_accepted" if index == 1 else "invalid_size_accepted")

        normalized = b"pulseiq-normalized-contract-probe"
        client.put_object(
            Bucket=bucket,
            Key=keys[3],
            Body=normalized,
            ContentType="application/octet-stream",
            ChecksumAlgorithm="SHA256",
            ChecksumSHA256=checksum(normalized),
            IfNoneMatch="*",
            ServerSideEncryption="AES256",
            ExpectedBucketOwner=expected_owner,
        )
        head(keys[3], normalized)
        try:
            client.put_object(
                Bucket=bucket,
                Key=keys[3],
                Body=b"replacement",
                ContentType="application/octet-stream",
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=checksum(b"replacement"),
                IfNoneMatch="*",
                ServerSideEncryption="AES256",
                ExpectedBucketOwner=expected_owner,
            )
        except ClientError as error:
            if error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise ProbeFailure("conditional_put_unverified") from None
        else:
            raise ProbeFailure("conditional_put_overwrote_existing_object")
        head(keys[3], normalized)
        client.copy_object(
            Bucket=bucket,
            Key=keys[4],
            CopySource={"Bucket": bucket, "Key": keys[0]},
            ChecksumAlgorithm="SHA256",
            ServerSideEncryption="AES256",
            ExpectedBucketOwner=expected_owner,
            ExpectedSourceBucketOwner=expected_owner,
        )
        head(keys[4])
        response = client.get_object(
            Bucket=bucket, Key=keys[4], ChecksumMode="ENABLED", ExpectedBucketOwner=expected_owner
        )
        stream = response["Body"]
        try:
            if stream.read(1025) != payload:
                raise ProbeFailure("copied_bytes_mismatch")
        finally:
            stream.close()
        wrong_owner = "000000000000" if expected_owner != "000000000000" else "111111111111"
        owner_enforced = False
        try:
            client.head_object(Bucket=bucket, Key=keys[0], ExpectedBucketOwner=wrong_owner)
        except ClientError as error:
            owner_enforced = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 403
        result = {
            "storage_contract": "passed",
            "owner_header_enforced": owner_enforced,
            "production_acceptance": False,
            "live_endpoint_exercised": True,
        }
    finally:
        for key in keys:
            try:
                client.delete_object(Bucket=bucket, Key=key, ExpectedBucketOwner=expected_owner)
            except Exception:
                cleanup_failures += 1
    result["cleanup_failures"] = cleanup_failures
    if cleanup_failures:
        raise ProbeFailure("probe_cleanup_incomplete")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Test the real isolated pilot S3 contract; no production acceptance")
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--ca-file", type=Path, required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--owner", required=True)
    parser.add_argument("--addressing-style", choices=("path", "virtual"), default="virtual")
    parser.add_argument("--require-owner-enforcement", action="store_true")
    args = parser.parse_args()
    client = None
    try:
        validate_endpoint(args.endpoint)
        if not args.ca_file.is_file():
            raise ProbeFailure("pilot_ca_file_required")
        access_key = os.environ.get("AWS_ACCESS_KEY_ID", "")
        secret_key = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
        if not access_key or not secret_key:
            raise ProbeFailure("explicit_pilot_credentials_required")
        client = boto3.Session(aws_access_key_id=access_key, aws_secret_access_key=secret_key).client(
            "s3",
            endpoint_url=args.endpoint,
            region_name=args.region,
            verify=str(args.ca_file),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": args.addressing_style},
                connect_timeout=5,
                read_timeout=5,
                proxies={},
                retries={"total_max_attempts": 1},
            ),
        )
        result = run_probe(
            client,
            bucket=args.bucket,
            endpoint=args.endpoint,
            expected_owner=args.owner,
            post=uploader(args.ca_file),
            addressing_style=args.addressing_style,
        )
        if args.require_owner_enforcement and not result["owner_header_enforced"]:
            raise ProbeFailure("expected_bucket_owner_not_enforced")
        print(json.dumps(result, sort_keys=True))
        return 0
    except ProbeFailure as error:
        print(json.dumps({"storage_contract": "failed", "code": error.code, "production_acceptance": False}))
    except Exception:
        print(
            json.dumps(
                {"storage_contract": "failed", "code": "storage_probe_unavailable", "production_acceptance": False}
            )
        )
    finally:
        if client is not None:
            client.close()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
