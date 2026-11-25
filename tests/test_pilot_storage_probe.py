"""Probe control flow tests; these fakes do not establish live S3 compatibility."""

import base64
import hashlib
import importlib.util
import io
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

PATH = Path(__file__).resolve().parents[1] / "deploy/pilot/storage-contract-probe.py"
spec = importlib.util.spec_from_file_location("pilot_storage_probe", PATH)
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class Client:
    def __init__(
        self, *, owner_enforced=False, bad_head=False, accept_invalid=False, overwrite=False, ignore_size=False
    ):
        self.objects = {}
        self.deleted = []
        self.owner_enforced, self.bad_head = owner_enforced, bad_head
        self.accept_invalid, self.overwrite = accept_invalid, overwrite
        self.ignore_size = ignore_size
        self.form_lengths = {}

    def generate_presigned_post(self, **kwargs):
        self.form_lengths[kwargs["Key"]] = kwargs["Conditions"][-1][1]
        return {
            "url": "https://objects.pulseiq.localhost/pulseiq-probe",
            "fields": {**kwargs["Fields"], "key": kwargs["Key"]},
        }

    def post(self, url, fields, payload):
        valid = fields["x-amz-checksum-sha256"] == probe.checksum(payload) and (
            self.ignore_size or len(payload) == self.form_lengths[fields["key"]]
        )
        if valid or self.accept_invalid:
            self.objects[fields["key"]] = payload
            return 201
        return 400

    def head_object(self, **kwargs):
        if self.owner_enforced and kwargs.get("ExpectedBucketOwner") == "000000000000":
            raise ClientError(
                {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}, "HeadObject"
            )
        payload = self.objects[kwargs["Key"]]
        return {"ContentLength": len(payload), "ChecksumSHA256": "wrong" if self.bad_head else probe.checksum(payload)}

    def put_object(self, **kwargs):
        if kwargs["Key"] in self.objects and not self.overwrite:
            raise ClientError(
                {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject"
            )
        self.objects[kwargs["Key"]] = kwargs["Body"]

    def copy_object(self, **kwargs):
        self.objects[kwargs["Key"]] = self.objects[kwargs["CopySource"]["Key"]]

    def get_object(self, **kwargs):
        return {"Body": io.BytesIO(self.objects[kwargs["Key"]])}

    def delete_object(self, **kwargs):
        self.deleted.append(kwargs["Key"])
        self.objects.pop(kwargs["Key"], None)


def run(client):
    return probe.run_probe(
        client,
        bucket="pulseiq-probe",
        endpoint="https://objects.pulseiq.localhost",
        expected_owner="123456789012",
        post=client.post,
    )


def test_success_reports_owner_semantics_separately_and_cleans_only_probe_objects():
    client = Client()
    client.objects["existing-real-data"] = b"untouched"
    result = run(client)
    assert result["storage_contract"] == "passed" and not result["owner_header_enforced"]
    assert result["production_acceptance"] is False and result["live_endpoint_exercised"] is True
    assert client.objects == {"existing-real-data": b"untouched"}
    assert len(client.deleted) == 5 and all(key.startswith("_pulseiq-contract-probe/") for key in client.deleted)


def test_owner_enforcement_is_observed_not_assumed():
    assert run(Client(owner_enforced=True))["owner_header_enforced"] is True


@pytest.mark.parametrize(
    ("settings", "code"),
    [
        ({"bad_head": True}, "head_checksum_or_size_mismatch"),
        ({"accept_invalid": True}, "invalid_checksum_accepted"),
        ({"overwrite": True}, "conditional_put_overwrote_existing_object"),
        ({"ignore_size": True}, "invalid_size_accepted"),
    ],
)
def test_contract_failures_are_closed_and_probe_objects_are_cleaned(settings, code):
    client = Client(**settings)
    with pytest.raises(probe.ProbeFailure, match=code):
        run(client)
    assert not client.objects and len(client.deleted) == 5


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://objects.pulseiq.localhost",
        "https://s3.amazonaws.com",
        "https://u:p@x.localhost",
        "https://x.localhost/path",
        "https://x.localhost:8443",
    ],
)
def test_probe_cannot_be_pointed_at_production_or_credential_bearing_urls(endpoint):
    with pytest.raises(probe.ProbeFailure):
        probe.validate_endpoint(endpoint)


def test_multipart_has_bounded_body_and_no_header_injection():
    body, content_type = probe.multipart({"key": "probe/key", "policy": "example"}, b"test")
    assert content_type.startswith("multipart/form-data; boundary=") and b'name="file"' in body
    with pytest.raises(probe.ProbeFailure):
        probe.multipart({"bad\r\nheader": "x"}, b"test")
    with pytest.raises(probe.ProbeFailure):
        probe.multipart({}, b"x" * 1025)
    assert probe.checksum(b"test") == base64.b64encode(hashlib.sha256(b"test").digest()).decode()
