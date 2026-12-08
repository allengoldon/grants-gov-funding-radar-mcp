"""SSRF-hardened HTTPS-only JSON client for official Grants.gov and USASpending.gov APIs."""

from __future__ import annotations

import gzip
import ipaddress
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any, Callable, Dict, FrozenSet, Iterable, Mapping, Optional, Tuple, Union

from src.models import DEFAULT_USER_AGENT

ALLOWED_FUNDING_API_HOSTS: FrozenSet[str] = frozenset(
    {
        "api.grants.gov",
        "api.usaspending.gov",
    }
)
_FAKE_IP_PROXY_NET = ipaddress.ip_network("198.18.0.0/15")
MAX_RESPONSE_BYTES: int = 10 * 1024 * 1024  # 10 MiB memory safety cap
RETRYABLE_HTTP_STATUSES: FrozenSet[int] = frozenset({429, 500, 502, 503, 504})

BLOCKED_HOSTNAMES: FrozenSet[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)

BLOCKED_HOSTNAME_SUFFIXES: Tuple[str, ...] = (
    ".localhost",
    ".local",
    ".localdomain",
    ".internal",
    ".home.arpa",
)

_BLOCKED_V4_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
)
_BLOCKED_V6_NETWORKS = (
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
_METADATA_IPS: FrozenSet[str] = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "100.100.100.200",
        "fd00:ec2::254",
    }
)


class FetchError(RuntimeError):
    """Raised when an upstream Grants.gov or USASpending API call fails."""


class SSRFBlockedError(FetchError):
    """Raised when a URL or redirect violates scheme, allowlist, or public-IP SSRF checks."""


def _is_non_public_ip(ip_text: str) -> bool:
    """Return True if the IP belongs to loopback, private, CGNAT, link-local, or metadata ranges."""
    cleaned = ip_text.split("%", 1)[0].strip()
    if not cleaned or cleaned in _METADATA_IPS:
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return True

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if isinstance(addr, ipaddress.IPv4Address):
        if any(addr in net for net in _BLOCKED_V4_NETWORKS):
            return True
    else:
        if any(addr in net for net in _BLOCKED_V6_NETWORKS):
            return True

    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    )


def _is_obfuscated_ip_host(hostname: str) -> bool:
    """Reject decimal, octal, or hex IPv4 literal obfuscations such as 2130706433 or 0x7f000001."""
    stripped = hostname.strip("[]")
    try:
        ipaddress.ip_address(stripped)
        return True
    except ValueError:
        pass

    parts = stripped.split(".")
    if 1 <= len(parts) <= 4 and all(p != "" for p in parts):
        numeric_like = True
        has_non_decimal = False
        for part in parts:
            if part.startswith(("0x", "0X")):
                try:
                    int(part, 16)
                    has_non_decimal = True
                    continue
                except ValueError:
                    numeric_like = False
                    break
            if part.isdigit():
                if len(part) > 1 and part.startswith("0"):
                    has_non_decimal = True
                continue
            numeric_like = False
            break
        if numeric_like and (has_non_decimal or len(parts) < 4):
            return True
    return False


def _is_fake_ip_proxy_address(ip_text: str) -> bool:
    """Return True if ip_text is in RFC 2544 (198.18.0.0/15) used by local desktop TUN proxies."""
    try:
        addr = ipaddress.ip_address(ip_text.split("%", 1)[0].strip())
    except ValueError:
        return False
    return isinstance(addr, ipaddress.IPv4Address) and addr in _FAKE_IP_PROXY_NET


def _has_local_system_proxy() -> bool:
    """Detect whether an OS/env proxy is configured outside Apify Cloud."""
    if os.environ.get("APIFY_IS_AT_HOME"):
        return False
    proxies = urllib.request.getproxies()
    return bool(
        proxies.get("https")
        or proxies.get("HTTPS")
        or proxies.get("http")
        or proxies.get("HTTP")
    )


def _default_dns_resolver(hostname: str, port: int) -> Iterable[str]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos if info and info[4]]


def validate_official_api_url(
    url: str,
    allowed_hosts: FrozenSet[str] = ALLOWED_FUNDING_API_HOSTS,
    resolve_dns: bool = True,
    dns_resolver: Callable[[str, int], Iterable[str]] = _default_dns_resolver,
    allow_fake_ip_for_proxy: bool = False,
) -> str:
    """Strictly validate that a URL is HTTPS port 443 on an allowlisted federal funding host."""
    if not isinstance(url, str) or not url.strip():
        raise SSRFBlockedError("Empty URL is not allowed.")

    cleaned = url.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise SSRFBlockedError("URL must not contain control or whitespace characters.")

    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme != "https":
        raise SSRFBlockedError(
            f"Unsupported URL scheme '{scheme or 'none'}'; only HTTPS is permitted."
        )

    if parsed.username is not None or parsed.password is not None:
        raise SSRFBlockedError("Embedded URL credentials are not permitted.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SSRFBlockedError("URL must contain a valid hostname.")

    if hostname in BLOCKED_HOSTNAMES or any(
        hostname.endswith(suffix) for suffix in BLOCKED_HOSTNAME_SUFFIXES
    ):
        raise SSRFBlockedError(f"Blocked internal or reserved hostname: '{hostname}'.")

    if _is_obfuscated_ip_host(hostname):
        raise SSRFBlockedError(
            f"Direct or obfuscated IP literal access is blocked: '{hostname}'."
        )

    if "." not in hostname:
        raise SSRFBlockedError(
            f"Single-label internal hostnames are blocked: '{hostname}'."
        )

    try:
        port = parsed.port if parsed.port is not None else 443
    except ValueError as exc:
        raise SSRFBlockedError(f"Invalid port in URL: {cleaned}") from exc

    if port != 443:
        raise SSRFBlockedError(
            f"Non-standard port {port} is blocked for HTTPS (expected 443)."
        )

    if hostname not in allowed_hosts:
        raise SSRFBlockedError(
            f"Host '{hostname}' is not in the allowlisted official federal funding API hosts."
        )

    if resolve_dns:
        try:
            resolved_ips = list(dns_resolver(hostname, port))
        except OSError as exc:
            raise FetchError(f"DNS resolution failed for {hostname}: {exc}") from exc
        if not resolved_ips:
            raise SSRFBlockedError(f"DNS returned no addresses for '{hostname}'.")
        for ip_text in resolved_ips:
            if _is_non_public_ip(ip_text):
                if allow_fake_ip_for_proxy and _is_fake_ip_proxy_address(ip_text):
                    continue
                raise SSRFBlockedError(
                    f"Resolved non-public/SSRF IP address '{ip_text}' for host '{hostname}'."
                )

    return cleaned


class _SsrfRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect destination against SSRF & host allowlist rules."""

    def __init__(
        self,
        allowed_hosts: FrozenSet[str],
        dns_resolver: Callable[[str, int], Iterable[str]],
        allow_fake_ip_for_proxy: bool = False,
    ) -> None:
        super().__init__()
        self._allowed_hosts = allowed_hosts
        self._dns_resolver = dns_resolver
        self._allow_fake_ip_for_proxy = allow_fake_ip_for_proxy

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        target = urllib.parse.urljoin(req.full_url, newurl)
        validate_official_api_url(
            target,
            allowed_hosts=self._allowed_hosts,
            resolve_dns=True,
            dns_resolver=self._dns_resolver,
            allow_fake_ip_for_proxy=self._allow_fake_ip_for_proxy,
        )
        return super().redirect_request(req, fp, code, msg, headers, target)


def _decode_bounded_response(
    raw_bytes: bytes, content_encoding: str, max_bytes: int
) -> bytes:
    """Safely decompress gzip/deflate payloads while enforcing a strict memory ceiling."""
    encoding = (content_encoding or "").strip().lower()
    if not raw_bytes or encoding in ("", "identity"):
        return raw_bytes

    if encoding == "gzip":
        try:
            decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = decomp.decompress(raw_bytes, max_bytes + 1)
            if len(data) > max_bytes or decomp.unconsumed_tail:
                raise FetchError(f"Decompressed gzip payload exceeded {max_bytes} bytes.")
            tail = decomp.flush(max_bytes - len(data) + 1)
            combined = data + tail
            if len(combined) > max_bytes:
                raise FetchError(f"Decompressed gzip payload exceeded {max_bytes} bytes.")
            return combined
        except zlib.error:
            try:
                data = gzip.decompress(raw_bytes)
                if len(data) > max_bytes:
                    raise FetchError(
                        f"Decompressed gzip payload exceeded {max_bytes} bytes."
                    )
                return data
            except OSError as exc:
                raise FetchError(f"Invalid gzip response stream: {exc}") from exc

    if encoding == "deflate":
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decomp = zlib.decompressobj(wbits)
                data = decomp.decompress(raw_bytes, max_bytes + 1)
                if len(data) > max_bytes or decomp.unconsumed_tail:
                    raise FetchError(
                        f"Decompressed deflate payload exceeded {max_bytes} bytes."
                    )
                combined = data + decomp.flush(max_bytes - len(data) + 1)
                if len(combined) > max_bytes:
                    raise FetchError(
                        f"Decompressed deflate payload exceeded {max_bytes} bytes."
                    )
                return combined
            except zlib.error:
                continue

    return raw_bytes


class SafeHttpFetcher:
    """Retry-capable, SSRF-protected HTTPS JSON client for Grants.gov and USASpending."""

    def __init__(
        self,
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        backoff_seconds: float = 0.75,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        allowed_hosts: FrozenSet[str] = ALLOWED_FUNDING_API_HOSTS,
        user_agent: str = DEFAULT_USER_AGENT,
        dns_resolver: Callable[[str, int], Iterable[str]] = _default_dns_resolver,
        sleep_fn: Callable[[float], None] = time.sleep,
        opener_factory: Optional[Callable[[], urllib.request.OpenerDirector]] = None,
    ) -> None:
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.max_retries = max(0, int(max_retries))
        self.backoff_seconds = max(0.0, float(backoff_seconds))
        self.max_response_bytes = max(1024, int(max_response_bytes))
        self.allowed_hosts = allowed_hosts
        self.user_agent = user_agent
        self._dns_resolver = dns_resolver
        self._sleep = sleep_fn
        self._opener_factory = opener_factory
        self._allow_fake_ip_for_proxy = (
            dns_resolver is _default_dns_resolver
            and opener_factory is None
            and _has_local_system_proxy()
        )

    def _build_opener(self) -> urllib.request.OpenerDirector:
        if self._opener_factory is not None:
            return self._opener_factory()
        redirect_handler = _SsrfRedirectHandler(
            allowed_hosts=self.allowed_hosts,
            dns_resolver=self._dns_resolver,
            allow_fake_ip_for_proxy=self._allow_fake_ip_for_proxy,
        )
        return urllib.request.build_opener(redirect_handler)

    def _request_json(
        self,
        url: str,
        method: str,
        payload: Optional[Mapping[str, Any]] = None,
    ) -> Union[Dict[str, Any], Any]:
        safe_url = validate_official_api_url(
            url,
            allowed_hosts=self.allowed_hosts,
            resolve_dns=True,
            dns_resolver=self._dns_resolver,
            allow_fake_ip_for_proxy=self._allow_fake_ip_for_proxy,
        )
        opener = self._build_opener()
        body_bytes = (
            json.dumps(payload, ensure_ascii=True).encode("utf-8")
            if payload is not None
            else None
        )
        headers: Dict[str, str] = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
            "User-Agent": self.user_agent,
        }
        if body_bytes is not None:
            headers["Content-Type"] = "application/json"

        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                safe_url,
                data=body_bytes,
                headers=headers,
                method=method,
            )
            try:
                with opener.open(req, timeout=self.timeout_seconds) as resp:
                    final_url = resp.geturl() or safe_url
                    validate_official_api_url(
                        final_url,
                        allowed_hosts=self.allowed_hosts,
                        resolve_dns=True,
                        dns_resolver=self._dns_resolver,
                        allow_fake_ip_for_proxy=self._allow_fake_ip_for_proxy,
                    )
                    raw_body = resp.read(self.max_response_bytes + 1)
                    if len(raw_body) > self.max_response_bytes:
                        raise FetchError(
                            f"Response from {safe_url} exceeded {self.max_response_bytes} bytes."
                        )
                    content_encoding = (
                        resp.headers.get("Content-Encoding", "")
                        if getattr(resp, "headers", None)
                        else ""
                    )
                    decoded = _decode_bounded_response(
                        raw_body, content_encoding, self.max_response_bytes
                    )
                    text = decoded.decode("utf-8", errors="replace")
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise FetchError(
                            f"Invalid JSON payload from {final_url}: {exc}"
                        ) from exc
            except SSRFBlockedError:
                raise
            except FetchError:
                raise
            except urllib.error.HTTPError as exc:
                status = getattr(exc, "code", 0)
                if status in RETRYABLE_HTTP_STATUSES and attempt < self.max_retries:
                    retry_after = self._parse_retry_after(exc.headers)
                    delay = (
                        retry_after
                        if retry_after is not None
                        else self.backoff_seconds * (2**attempt)
                    )
                    self._sleep(min(delay, 5.0))
                    last_error = exc
                    continue
                raise FetchError(
                    f"HTTP {status} from {safe_url}: {exc.reason}"
                ) from exc
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
                if attempt < self.max_retries:
                    self._sleep(min(self.backoff_seconds * (2**attempt), 5.0))
                    last_error = exc
                    continue
                raise FetchError(f"Network error calling {safe_url}: {exc}") from exc

        raise FetchError(f"Failed calling {safe_url}: {last_error}")

    def get_json(self, url: str) -> Union[Dict[str, Any], Any]:
        """Issue an allowlisted HTTPS GET request and decode JSON."""
        return self._request_json(url, method="GET", payload=None)

    def post_json(
        self, url: str, payload: Mapping[str, Any]
    ) -> Union[Dict[str, Any], Any]:
        """Issue an allowlisted HTTPS POST JSON request and decode JSON."""
        return self._request_json(url, method="POST", payload=payload)

    @staticmethod
    def _parse_retry_after(headers: Any) -> Optional[float]:
        if not headers:
            return None
        raw = headers.get("Retry-After")
        if raw is None:
            return None
        try:
            value = float(str(raw).strip())
            if value >= 0:
                return value
        except ValueError:
            return None
        return None
