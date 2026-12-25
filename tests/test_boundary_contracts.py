"""Boundary contract tests: uvx pyproject entrypoint, SSRF vectors, empty/429 degradation, MCP JSON-RPC."""

from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path
from typing import Any

from src.engine import RadarEngine
from src.fetcher import FetchError, SSRFBlockedError, validate_official_api_url
from src.main import main as cli_main
from src.mcp_server import GrantsRadarMcpServer
from src.models import RadarConfig

REPO_ROOT = Path(__file__).resolve().parent.parent


class _RateLimitedFetcher:
    def get_json(self, url: str) -> Any:
        raise FetchError("HTTP 429 Too Many Requests")

    def post_json(self, url: str, payload: Any = None) -> Any:
        raise FetchError("HTTP 429 Too Many Requests")


class TestBoundaryContracts(unittest.TestCase):
    def test_pyproject_uvx_entrypoint_and_clean_metadata(self) -> None:
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("[project.scripts]", pyproject)
        self.assertIn('grants-gov-funding-radar-mcp = "src.main:main"', pyproject)
        for rel in ("README.md", "pyproject.toml", ".actor/actor.json"):
            self.assertNotIn("captcha", (REPO_ROOT / rel).read_text(encoding="utf-8").lower())

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_ssrf_boundary_vectors_blocked(self) -> None:
        allowed = ("api.grants.gov", "api.usaspending.gov")
        for bad_url in (
            "http://api.grants.gov/v1/api/search2",
            "https://user:pass@api.grants.gov/v1/api/search2",
            "https://api.grants.gov:8443/v1/api/search2",
            "https://evil.example.com/v1/api/search2",
            "https://169.254.169.254/latest/meta-data/",
        ):
            with self.assertRaises(SSRFBlockedError, msg=bad_url):
                validate_official_api_url(bad_url, allowed_hosts=allowed, resolve_dns=False)

        for private_ip in ("127.0.0.1", "169.254.169.254", "100.64.0.1", "::ffff:127.0.0.1"):
            with self.assertRaises(SSRFBlockedError, msg=private_ip):
                validate_official_api_url(
                    "https://api.grants.gov/v1/api/search2",
                    allowed_hosts=allowed,
                    resolve_dns=True,
                    dns_resolver=lambda _h, _p, ip=private_ip: [ip],
                    allow_fake_ip_for_proxy=False,
                )

    def test_empty_input_and_429_rate_limit_graceful_degradation(self) -> None:
        engine = RadarEngine(fetcher=_RateLimitedFetcher())
        cfg = RadarConfig.from_input({"query": "", "keywords": [], "maxPagesPerSource": 1})
        result = engine.run(cfg)
        self.assertEqual(result.opportunities, [])
        self.assertIsInstance(result.billing, dict)
        self.assertTrue(any(s.status == "error" for s in result.source_stats))

    def test_mcp_jsonrpc_initialize_tools_list_and_errors(self) -> None:
        server = GrantsRadarMcpServer(engine=RadarEngine(fetcher=_RateLimitedFetcher()))
        init = server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "audit", "version": "1.0"}},
            }
        )
        self.assertEqual(init["jsonrpc"], "2.0")
        self.assertEqual(init["id"], 1)
        self.assertTrue(init["result"].get("protocolVersion"))
        self.assertTrue(init["result"]["serverInfo"].get("name"))
        self.assertIsInstance(init["result"].get("capabilities"), dict)

        self.assertIsNone(server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        listed = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = listed["result"]["tools"]
        self.assertGreaterEqual(len(tools), 1)
        for tool in tools:
            self.assertTrue(tool.get("name"))
            self.assertTrue(tool.get("description"))
            self.assertEqual(tool.get("inputSchema", {}).get("type"), "object")

        unknown_method = server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "unknown/method"})
        self.assertEqual(unknown_method["error"]["code"], -32601)

        unknown_tool = server.handle_request(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "does_not_exist", "arguments": {}}}
        )
        self.assertTrue("error" in unknown_tool or unknown_tool.get("result", {}).get("isError") is True)


if __name__ == "__main__":
    unittest.main()
