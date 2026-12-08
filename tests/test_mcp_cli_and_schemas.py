"""Unit tests for MCP JSON-RPC 2.0 stdio server, CLI runner, glama.json, and .actor schemas."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.billing import PPE_PRICES_MICRO_USD
from src.engine import RadarEngine
from src.main import run_cli
from src.mcp_server import GrantsRadarMcpServer
from src.sources import GRANTS_GOV_FETCH_URL, GRANTS_GOV_SEARCH_URL

ACTOR_DIR = _PROJECT_ROOT / ".actor"
FIXED_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)


class _MockFetcher:
    def post_json(self, url: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
        if url == GRANTS_GOV_SEARCH_URL:
            return {
                "errorcode": 0,
                "data": {
                    "hitCount": 1,
                    "oppHits": [
                        {
                            "id": "363789",
                            "number": "DOE-AI-2026",
                            "title": "Artificial Intelligence for Clean Energy Grids",
                            "agencyCode": "DOE",
                            "agency": "Department of Energy",
                            "openDate": "12/01/2026",
                            "closeDate": "12/20/2026",
                            "oppStatus": "posted",
                            "docType": "synopsis",
                            "cfdaList": ["81.049"],
                        }
                    ],
                },
            }
        if url == GRANTS_GOV_FETCH_URL:
            return {
                "data": {
                    "id": 363789,
                    "opportunityNumber": "DOE-AI-2026",
                    "opportunityTitle": "Artificial Intelligence for Clean Energy Grids",
                    "owningAgencyCode": "DOE",
                    "topAgencyDetails": {"agencyName": "Department of Energy"},
                    "agencyDetails": {"agencyName": "Office of Science"},
                    "cfdas": [{"cfdaNumber": "81.049", "programTitle": "Office of Science"}],
                    "synopsis": {
                        "awardFloor": "200000",
                        "awardCeiling": "1000000",
                        "responseDate": "Dec 20, 2026 11:59:59 PM EST",
                        "synopsisDesc": "<p>AI grid research solicitation.</p>",
                        "applicantTypes": [{"id": "06", "description": "Higher education"}],
                    },
                }
            }
        return {
            "results": [
                {
                    "Award ID": "DE-SC0025001",
                    "Recipient Name": "MASSACHUSETTS INSTITUTE OF TECHNOLOGY",
                    "Award Amount": 1250000.0,
                    "Awarding Agency": "Department of Energy",
                    "Awarding Sub Agency": "Office of Science",
                    "Start Date": "2026-01-15",
                    "End Date": "2028-01-14",
                    "Description": "AI simulation for clean energy systems.",
                    "Award Type": "Project Grant",
                    "CFDA Number": "81.049",
                    "generated_internal_id": "ASST_NON_DESC0025001_089",
                }
            ]
        }


class TestMcpCliAndSchemas(unittest.TestCase):
    def _make_engine(self) -> RadarEngine:
        return RadarEngine(fetcher=_MockFetcher(), now_provider=lambda: FIXED_NOW)

    def test_mcp_protocol_end_to_end_over_stdio(self) -> None:
        server = GrantsRadarMcpServer(engine=self._make_engine())
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_funding_sources", "arguments": {}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "search_federal_grants",
                    "arguments": {"query": "AI", "max_output_items": 5},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "fetch_grant_opportunity_details",
                    "arguments": {"opportunity_id": "363789", "keywords": ["AI"]},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "get_grants_funding_brief",
                    "arguments": {"query": "AI", "max_output_items": 5},
                },
            },
            {"jsonrpc": "2.0", "id": 8, "method": "resources/list"},
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "resources/read",
                "params": {"uri": "grants-radar://pricing"},
            },
            {"jsonrpc": "2.0", "id": 10, "method": "unknown/method"},
        ]

        stdin_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n{bad json\n")
        stdout_buf = io.StringIO()
        server.serve_stdio(stdin=stdin_buf, stdout=stdout_buf)

        lines = [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 11)
        by_id = {msg["id"]: msg for msg in lines if msg.get("id") is not None}

        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "grants-gov-funding-radar-mcp")
        self.assertEqual(by_id[2]["result"], {})
        tool_names = [t["name"] for t in by_id[3]["result"]["tools"]]
        self.assertEqual(
            tool_names,
            [
                "search_federal_grants",
                "fetch_grant_opportunity_details",
                "get_grants_funding_brief",
                "list_funding_sources",
            ],
        )
        self.assertEqual(len(by_id[4]["result"]["structuredContent"]["sources"]), 2)
        self.assertEqual(by_id[5]["result"]["structuredContent"]["total_returned"], 2)
        self.assertEqual(by_id[6]["result"]["structuredContent"]["opportunity"]["opportunity_id"], "363789")
        self.assertIn("GRANTS_FUNDING_BRIEF.md", by_id[7]["result"]["content"][0]["text"])
        self.assertEqual(len(by_id[8]["result"]["resources"]), 2)
        self.assertIn("PAY_PER_EVENT", by_id[9]["result"]["contents"][0]["text"])
        self.assertEqual(by_id[10]["error"]["code"], -32601)
        self.assertEqual(lines[-1]["error"]["code"], -32700)

    def test_cli_outputs_json_and_markdown_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_json = Path(tmpdir) / "report.json"
            out_md = Path(tmpdir) / "GRANTS_FUNDING_BRIEF.md"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_cli(
                    argv=[
                        "--query",
                        "AI",
                        "--max-output-items",
                        "5",
                        "--output-json",
                        str(out_json),
                        "--output-md",
                        str(out_md),
                    ],
                    engine=self._make_engine(),
                )
            self.assertEqual(rc, 0)
            stdout_data = json.loads(buf.getvalue())
            self.assertEqual(stdout_data["total_returned"], 2)
            self.assertTrue(out_json.is_file())
            self.assertTrue(out_md.is_file())
            self.assertIn("Department of Energy", out_md.read_text(encoding="utf-8"))

    def test_schemas_and_glama_json(self) -> None:
        glama = json.loads((_PROJECT_ROOT / "glama.json").read_text(encoding="utf-8"))
        self.assertEqual(glama["maintainers"], ["allengoldon"])

        for fname in (
            "actor.json",
            "input_schema.json",
            "output_schema.json",
            "dataset_schema.json",
            "pay_per_event_plan.json",
        ):
            self.assertTrue((ACTOR_DIR / fname).is_file(), f"Missing .actor/{fname}")

        actor = json.loads((ACTOR_DIR / "actor.json").read_text(encoding="utf-8"))
        self.assertEqual(actor["actorSpecification"], 1)
        self.assertEqual(actor["name"], "grants-gov-funding-radar-mcp")
        self.assertRegex(actor["version"], r"^\d+\.\d+$")
        self.assertTrue((ACTOR_DIR / actor["dockerfile"]).is_file())

        input_schema = json.loads((ACTOR_DIR / "input_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(input_schema["type"], "object")
        self.assertEqual(input_schema["schemaVersion"], 1)
        valid_apify_v1_types = {"string", "boolean", "integer", "array", "object"}
        for name, spec in input_schema["properties"].items():
            self.assertIn(spec["type"], valid_apify_v1_types, f"Invalid Apify type on {name}")
            if spec.get("editor") == "stringList":
                self.assertNotIn("items", spec, f"stringList field {name} must not define items")
            if spec.get("isSecret") is True:
                self.assertNotIn("default", spec, f"isSecret field {name} must not define default")
                self.assertNotIn("prefill", spec, f"isSecret field {name} must not define prefill")

        output_schema = json.loads((ACTOR_DIR / "output_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(output_schema.get("type"), "object")
        self.assertEqual(output_schema.get("actorOutputSchemaVersion"), 1)

        dataset_schema = json.loads((ACTOR_DIR / "dataset_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(dataset_schema.get("actorSpecification"), 1)
        self.assertIn("overview", dataset_schema.get("views", {}))

        ppe = json.loads((ACTOR_DIR / "pay_per_event_plan.json").read_text(encoding="utf-8"))
        self.assertEqual(ppe["pricingModel"], "PAY_PER_EVENT")
        self.assertEqual({e["eventName"]: e["priceMicroUsd"] for e in ppe["events"]}, PPE_PRICES_MICRO_USD)


if __name__ == "__main__":
    unittest.main()
