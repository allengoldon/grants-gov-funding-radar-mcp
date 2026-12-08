"""JSON-RPC 2.0 stdio Model Context Protocol (MCP) Server for Grants.gov & USASpending Radar."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, IO, List, Mapping, Optional

from src import __version__
from src.engine import RadarEngine
from src.models import RadarConfig, parse_optional_budget_usd
from src.sources import get_supported_sources_catalog

MCP_PROTOCOL_VERSION: str = "2024-11-05"
PACKAGE_ROOT: Path = Path(__file__).resolve().parent.parent


def _load_pricing_plan() -> Dict[str, Any]:
    plan_path = PACKAGE_ROOT / ".actor" / "pay_per_event_plan.json"
    if plan_path.is_file():
        return json.loads(plan_path.read_text(encoding="utf-8"))
    return {"pricingModel": "PAY_PER_EVENT", "events": []}


TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "search_federal_grants",
        "description": (
            "Search live US federal research grant opportunities from Grants.gov (search2 + fetchOpportunity) "
            "and historical federal grant award benchmarks from USASpending.gov with 0-100 deadline urgency & "
            "relevance match scoring, Zero-PII scrubbing, and deduplication."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Primary search query (e.g., artificial intelligence, clean energy, cancer, quantum).",
                    "default": "artificial intelligence",
                },
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional additional OR-matched keywords.",
                },
                "sources": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Subset of ['grants_gov', 'usaspending'].",
                },
                "agencies": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Agency shortcuts (NIH, NSF, DOE, DOD, NASA, EPA, HHS, USDA) or Grants.gov codes.",
                },
                "eligibilities": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Applicant types (university, nonprofit, small_business, for_profit, state_local, tribal) or 2-digit codes.",
                },
                "opp_statuses": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Subset of ['posted', 'forecasted', 'closed', 'archived'].",
                },
                "min_award_floor": {
                    "type": "number",
                    "description": "Minimum award floor or benchmark amount in USD.",
                    "default": 0,
                },
                "max_award_ceiling": {
                    "type": "number",
                    "description": "Optional upper bound on award ceiling in USD (0 = unlimited).",
                    "default": 0,
                },
                "max_days_until_deadline": {
                    "type": "integer",
                    "description": "Maximum days remaining until close date (0 = unlimited).",
                    "default": 0,
                },
                "only_open": {
                    "type": "boolean",
                    "description": "Exclude closed/archived Grants.gov notices and passed deadlines.",
                    "default": True,
                },
                "enrich_opportunity_details": {
                    "type": "boolean",
                    "description": "Call Grants.gov fetchOpportunity for floor/ceiling and eligibility enrichment.",
                    "default": True,
                },
                "max_detail_fetches": {
                    "type": "integer",
                    "description": "Maximum Grants.gov fetchOpportunity calls (0-50).",
                    "default": 15,
                },
                "max_pages_per_source": {
                    "type": "integer",
                    "description": "Maximum API pages per source (1-10).",
                    "default": 2,
                },
                "max_output_items": {
                    "type": "integer",
                    "description": "Maximum ranked funding records to return (1-200).",
                    "default": 20,
                },
                "max_budget_usd": {
                    "type": "number",
                    "description": "Optional finite PPE budget cap in USD.",
                },
            },
        },
    },
    {
        "name": "fetch_grant_opportunity_details",
        "description": (
            "Retrieve and score full Zero-PII solicitation details (award floor/ceiling, CFDA, eligibility, "
            "deadline urgency) for a specific Grants.gov opportunity ID via api.grants.gov/v1/api/fetchOpportunity."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "opportunity_id": {
                    "type": "string",
                    "description": "Numeric Grants.gov opportunity ID (e.g., '363789').",
                },
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional keywords to score relevance against.",
                },
                "max_budget_usd": {
                    "type": "number",
                    "description": "Optional finite PPE budget cap in USD.",
                },
            },
            "required": ["opportunity_id"],
        },
    },
    {
        "name": "get_grants_funding_brief",
        "description": (
            "Generate GRANTS_FUNDING_BRIEF.md executive Markdown funding intelligence brief summarizing "
            "top-ranked Grants.gov solicitations and USASpending award benchmarks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": "artificial intelligence"},
                "keywords": {"type": "array", "items": {"type": "string"}},
                "sources": {"type": "array", "items": {"type": "string"}},
                "agencies": {"type": "array", "items": {"type": "string"}},
                "eligibilities": {"type": "array", "items": {"type": "string"}},
                "only_open": {"type": "boolean", "default": True},
                "max_output_items": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "list_funding_sources",
        "description": (
            "List official Grants.gov and USASpending API endpoints, supported agency/eligibility shortcuts, "
            "Zero-PII & SSRF compliance policy, and DevPulse Labs ecosystem links."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


RESOURCE_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "uri": "grants-radar://sources",
        "name": "Supported US Federal Funding Sources",
        "description": "Official Grants.gov & USASpending API catalog, Zero-PII/SSRF controls, and DevPulse links.",
        "mimeType": "application/json",
    },
    {
        "uri": "grants-radar://pricing",
        "name": "Pay-Per-Event Pricing Plan",
        "description": "Apify Pay-Per-Event (PPE) event definitions and USD rates.",
        "mimeType": "application/json",
    },
]


class GrantsRadarMcpServer:
    """Stateless JSON-RPC 2.0 MCP server wrapping RadarEngine."""

    def __init__(self, engine: Optional[RadarEngine] = None) -> None:
        self._engine = engine or RadarEngine()

    def handle_request(self, request: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Process a single JSON-RPC 2.0 request object and return a response dict (or None for notifications)."""
        if not isinstance(request, Mapping):
            return self._error(None, -32600, "Invalid Request: expected JSON object.")

        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") if isinstance(request.get("params"), Mapping) else {}

        if not isinstance(method, str) or not method:
            return self._error(req_id, -32600, "Invalid Request: missing method.")

        if method.startswith("notifications/"):
            return None

        if method == "initialize":
            return self._result(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {
                        "name": "grants-gov-funding-radar-mcp",
                        "version": __version__,
                    },
                },
            )

        if method == "ping":
            return self._result(req_id, {})

        if method == "tools/list":
            return self._result(req_id, {"tools": TOOL_DEFINITIONS})

        if method == "tools/call":
            return self._handle_tool_call(req_id, params)

        if method == "resources/list":
            return self._result(req_id, {"resources": RESOURCE_DEFINITIONS})

        if method == "resources/read":
            return self._handle_resource_read(req_id, params)

        return self._error(req_id, -32601, f"Method not found: {method}")

    def _handle_tool_call(
        self, req_id: Any, params: Mapping[str, Any]
    ) -> Dict[str, Any]:
        tool_name = str(params.get("name") or "").strip()
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, Mapping):
            return self._error(req_id, -32602, "Tool arguments must be a JSON object.")

        if tool_name == "list_funding_sources":
            payload = get_supported_sources_catalog()
            return self._result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, indent=2, ensure_ascii=True),
                        }
                    ],
                    "structuredContent": payload,
                    "isError": False,
                },
            )

        if tool_name == "search_federal_grants":
            config = RadarConfig.from_input(arguments)
            result = self._engine.run(config)
            summary = result.to_summary_dict()
            return self._result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(summary, indent=2, ensure_ascii=True),
                        }
                    ],
                    "structuredContent": summary,
                    "isError": False,
                },
            )

        if tool_name == "fetch_grant_opportunity_details":
            opp_id = str(
                arguments.get("opportunity_id") or arguments.get("opportunityId") or ""
            ).strip()
            if not opp_id:
                return self._error(req_id, -32602, "Missing required argument: opportunity_id.")
            raw_kw = arguments.get("keywords")
            kw_list = [str(k).strip() for k in raw_kw] if isinstance(raw_kw, list) else []
            budget_usd = parse_optional_budget_usd(
                arguments.get("max_budget_usd", arguments.get("maxBudgetUsd"))
            )
            try:
                detail = self._engine.inspect_opportunity(
                    opportunity_id=opp_id,
                    keywords=kw_list,
                    max_budget_usd=budget_usd,
                )
            except Exception as exc:
                return self._result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"Error inspecting opportunity {opp_id}: {exc}"}],
                        "isError": True,
                    },
                )
            return self._result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(detail, indent=2, ensure_ascii=True),
                        }
                    ],
                    "structuredContent": detail,
                    "isError": False,
                },
            )

        if tool_name == "get_grants_funding_brief":
            config = RadarConfig.from_input(arguments)
            result = self._engine.run(config)
            return self._result(
                req_id,
                {
                    "content": [{"type": "text", "text": result.markdown_brief}],
                    "structuredContent": {
                        "run_timestamp": result.run_timestamp,
                        "total_returned": result.total_returned,
                        "billing": result.billing,
                        "markdown_brief": result.markdown_brief,
                    },
                    "isError": False,
                },
            )

        return self._error(req_id, -32602, f"Unknown tool: {tool_name}")

    def _handle_resource_read(
        self, req_id: Any, params: Mapping[str, Any]
    ) -> Dict[str, Any]:
        uri = str(params.get("uri") or "").strip()
        if uri == "grants-radar://sources":
            text = json.dumps(get_supported_sources_catalog(), indent=2, ensure_ascii=True)
            return self._result(
                req_id,
                {
                    "contents": [
                        {"uri": uri, "mimeType": "application/json", "text": text}
                    ]
                },
            )
        if uri == "grants-radar://pricing":
            text = json.dumps(_load_pricing_plan(), indent=2, ensure_ascii=True)
            return self._result(
                req_id,
                {
                    "contents": [
                        {"uri": uri, "mimeType": "application/json", "text": text}
                    ]
                },
            )
        return self._error(req_id, -32602, f"Unknown resource URI: {uri}")

    def serve_stdio(
        self,
        stdin: Optional[IO[str]] = None,
        stdout: Optional[IO[str]] = None,
    ) -> None:
        """Serve newline-delimited JSON-RPC 2.0 MCP traffic over stdio."""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout

        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = self._error(None, -32700, f"Parse error: {exc}")
                out_stream.write(json.dumps(resp, ensure_ascii=True) + "\n")
                out_stream.flush()
                continue

            response = self.handle_request(request)
            if response is not None:
                out_stream.write(json.dumps(response, ensure_ascii=True) + "\n")
                out_stream.flush()

    @staticmethod
    def _result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }


def run_mcp_stdio(engine: Optional[RadarEngine] = None) -> int:
    server = GrantsRadarMcpServer(engine=engine)
    server.serve_stdio()
    return 0
