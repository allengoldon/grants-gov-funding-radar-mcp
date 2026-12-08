"""Unit tests for SSRF-hardened SafeHttpFetcher, URL validation, and bounded decompression."""

from __future__ import annotations

import gzip
import io
import json
import sys
import unittest
import urllib.error
import zlib
from pathlib import Path
from typing import Any, List

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.fetcher import (
    FetchError,
    SSRFBlockedError,
    SafeHttpFetcher,
    _decode_bounded_response,
    validate_official_api_url,
)


class _FakeResponse:
    def __init__(self, url: str, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._url = url
        self._buf = io.BytesIO(body)
        self.headers = headers or {}

    def geturl(self) -> str:
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


class _FakeOpener:
    def __init__(self, actions: List[Any]) -> None:
        self._actions = list(actions)
        self.calls = 0

    def open(self, req: Any, timeout: float = 10.0) -> Any:
        self.calls += 1
        action = self._actions.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


class TestFetcherSSRFAndRetries(unittest.TestCase):
    def test_allows_official_grants_and_usaspending_urls(self) -> None:
        public_dns = lambda host, port: ["156.111.10.20"]
        u1 = validate_official_api_url(
            "https://api.grants.gov/v1/api/search2",
            dns_resolver=public_dns,
        )
        u2 = validate_official_api_url(
            "https://api.usaspending.gov/api/v2/search/spending_by_award/",
            dns_resolver=public_dns,
        )
        self.assertEqual(u1, "https://api.grants.gov/v1/api/search2")
        self.assertEqual(u2, "https://api.usaspending.gov/api/v2/search/spending_by_award/")

    def test_blocks_ssrf_schemes_hosts_ips_and_ports(self) -> None:
        public_dns = lambda host, port: ["156.111.10.20"]
        bad_urls = [
            "",
            "http://api.grants.gov/v1/api/search2",
            "file:///etc/passwd",
            "https://user:pass@api.grants.gov/v1/api/search2",
            "https://api.grants.gov:8443/v1/api/search2",
            "https://evil.example.com/v1/api/search2",
            "https://localhost/v1/api/search2",
            "https://169.254.169.254/latest/meta-data/",
            "https://2130706433/v1/api/search2",
            "https://0x7f000001/v1/api/search2",
            "https://metadata.google.internal/computeMetadata/v1/",
            "https://api.grants.gov\n/v1/api/search2",
        ]
        for url in bad_urls:
            with self.assertRaises(SSRFBlockedError, msg=f"Should block {url!r}"):
                validate_official_api_url(url, dns_resolver=public_dns)

        private_ips = ["127.0.0.1", "10.0.0.5", "172.16.1.1", "192.168.1.10", "100.64.0.1", "169.254.169.254", "::1"]
        for ip in private_ips:
            with self.assertRaises(SSRFBlockedError, msg=f"Should block DNS IP {ip}"):
                validate_official_api_url(
                    "https://api.grants.gov/v1/api/search2",
                    dns_resolver=lambda h, p, addr=ip: [addr],
                )

    def test_blocks_unsafe_redirect_final_url(self) -> None:
        opener = _FakeOpener(
            [
                _FakeResponse(
                    url="https://evil.example.com/steal",
                    body=b'{"ok":true}',
                )
            ]
        )
        fetcher = SafeHttpFetcher(
            dns_resolver=lambda h, p: ["156.111.10.20"],
            opener_factory=lambda: opener,
        )
        with self.assertRaises(SSRFBlockedError):
            fetcher.post_json("https://api.grants.gov/v1/api/search2", {"keyword": "ai"})

    def test_bounded_decompression_and_retry_on_429(self) -> None:
        payload_bytes = gzip.compress(json.dumps({"errorcode": 0, "data": {"oppHits": []}}).encode("utf-8"))
        err_429 = urllib.error.HTTPError(
            url="https://api.grants.gov/v1/api/search2",
            code=429,
            msg="Too Many Requests",
            hdrs={"Retry-After": "0.01"},  # type: ignore[arg-type]
            fp=None,
        )
        opener = _FakeOpener(
            [
                err_429,
                _FakeResponse(
                    url="https://api.grants.gov/v1/api/search2",
                    body=payload_bytes,
                    headers={"Content-Encoding": "gzip"},
                ),
            ]
        )
        sleeps: List[float] = []
        fetcher = SafeHttpFetcher(
            max_retries=2,
            dns_resolver=lambda h, p: ["156.111.10.20"],
            sleep_fn=lambda s: sleeps.append(s),
            opener_factory=lambda: opener,
        )
        result = fetcher.post_json("https://api.grants.gov/v1/api/search2", {"keyword": "ai"})
        self.assertEqual(result["errorcode"], 0)
        self.assertEqual(opener.calls, 2)
        self.assertEqual(len(sleeps), 1)

        # Zip bomb / oversized decompression check
        big_gzip = gzip.compress(b"A" * 5000)
        with self.assertRaises(FetchError):
            _decode_bounded_response(big_gzip, "gzip", max_bytes=1024)

        big_deflate = zlib.compress(b"B" * 5000)
        with self.assertRaises(FetchError):
            _decode_bounded_response(big_deflate, "deflate", max_bytes=1024)


if __name__ == "__main__":
    unittest.main()
