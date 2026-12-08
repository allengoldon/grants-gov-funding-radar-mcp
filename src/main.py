"""Apify Actor and local CLI entrypoint for US Grants.gov & USASpending Federal Funding Radar."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from src.engine import RadarEngine
from src.mcp_server import run_mcp_stdio
from src.models import RadarConfig, SUPPORTED_OPP_STATUSES, SUPPORTED_SOURCES


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grants-gov-funding-radar-mcp",
        description=(
            "Query live US federal research grant opportunities from Grants.gov "
            "and historical award benchmarks from USASpending.gov."
        ),
    )
    parser.add_argument("--query", type=str, default=None, help="Primary search query.")
    parser.add_argument(
        "--keywords",
        type=str,
        default=None,
        help="Comma-separated keywords (OR-matched alongside --query).",
    )
    parser.add_argument(
        "--sources",
        type=str,
        default=",".join(SUPPORTED_SOURCES),
        help="Comma-separated sources: grants_gov,usaspending.",
    )
    parser.add_argument(
        "--agencies",
        type=str,
        default="",
        help="Optional comma-separated agencies: NIH,NSF,DOE,DOD,NASA,EPA.",
    )
    parser.add_argument(
        "--eligibilities",
        type=str,
        default="",
        help="Optional comma-separated eligibilities: university,nonprofit,small_business,for_profit.",
    )
    parser.add_argument(
        "--opp-statuses",
        type=str,
        default="posted,forecasted",
        help=f"Comma-separated Grants.gov statuses: {','.join(SUPPORTED_OPP_STATUSES)}.",
    )
    parser.add_argument(
        "--min-award-floor",
        type=float,
        default=0.0,
        help="Minimum award floor or benchmark amount in USD.",
    )
    parser.add_argument(
        "--max-award-ceiling",
        type=float,
        default=0.0,
        help="Maximum award ceiling in USD (0 disables upper bound).",
    )
    parser.add_argument(
        "--max-days-until-deadline",
        type=int,
        default=0,
        help="Maximum days remaining until close date (0 disables limit).",
    )
    parser.add_argument(
        "--include-closed",
        action="store_true",
        help="Include closed/archived Grants.gov notices and expired deadlines.",
    )
    parser.add_argument(
        "--no-detail-enrich",
        action="store_true",
        help="Disable Grants.gov fetchOpportunity detail enrichment calls.",
    )
    parser.add_argument(
        "--max-detail-fetches",
        type=int,
        default=15,
        help="Max Grants.gov fetchOpportunity calls (0-50).",
    )
    parser.add_argument(
        "--max-pages-per-source",
        type=int,
        default=2,
        help="Max paginated API calls per official source (1-10).",
    )
    parser.add_argument(
        "--usaspending-lookback-days",
        type=int,
        default=365,
        help="Lookback window in days for USASpending benchmark awards (7-1825).",
    )
    parser.add_argument(
        "--max-output-items",
        type=int,
        default=20,
        help="Max ranked funding records to return (1-200).",
    )
    parser.add_argument(
        "--max-budget-usd",
        type=float,
        default=None,
        help="Optional finite PPE budget cap in USD.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Stdout format for local CLI execution.",
    )
    parser.add_argument(
        "--output-json",
        type=str,
        default=None,
        help="Optional file path to write the full JSON report.",
    )
    parser.add_argument(
        "--output-md",
        type=str,
        default=None,
        help="Optional file path to write GRANTS_FUNDING_BRIEF.md.",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run as a JSON-RPC 2.0 stdio Model Context Protocol (MCP) server.",
    )
    return parser


def _config_from_cli_args(args: argparse.Namespace) -> RadarConfig:
    raw: Dict[str, Any] = {
        "sources": args.sources,
        "agencies": args.agencies,
        "eligibilities": args.eligibilities,
        "opp_statuses": args.opp_statuses,
        "min_award_floor": args.min_award_floor,
        "max_award_ceiling": args.max_award_ceiling,
        "max_days_until_deadline": args.max_days_until_deadline,
        "only_open": not args.include_closed,
        "enrich_opportunity_details": not args.no_detail_enrich,
        "max_detail_fetches": args.max_detail_fetches,
        "max_pages_per_source": args.max_pages_per_source,
        "usaspending_lookback_days": args.usaspending_lookback_days,
        "max_output_items": args.max_output_items,
    }
    if args.query is not None:
        raw["query"] = args.query
    if args.keywords is not None:
        raw["keywords"] = args.keywords
    if args.max_budget_usd is not None:
        raw["max_budget_usd"] = args.max_budget_usd

    return RadarConfig.from_input(
        raw,
        env_max_charge_usd=os.environ.get("ACTOR_MAX_TOTAL_CHARGE_USD"),
    )


def run_cli(
    argv: Optional[Sequence[str]] = None,
    engine: Optional[RadarEngine] = None,
) -> int:
    """Execute the standalone CLI or MCP stdio server."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.mcp:
        return run_mcp_stdio(engine=engine)

    config = _config_from_cli_args(args)
    active_engine = engine or RadarEngine()
    result = active_engine.run(config)
    summary = result.to_summary_dict()

    if args.output_json:
        out_json = Path(args.output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(summary, indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )

    if args.output_md:
        out_md = Path(args.output_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(result.markdown_brief, encoding="utf-8")

    if args.format == "markdown":
        sys.stdout.write(result.markdown_brief)
    else:
        sys.stdout.write(json.dumps(summary, indent=2, ensure_ascii=True) + "\n")
    sys.stdout.flush()
    return 0


async def run_apify_actor() -> None:
    """Run inside the Apify platform runtime with PPE charging and Dataset/KV outputs."""
    from apify import Actor  # type: ignore[import-not-found]

    async with Actor:
        raw_input = await Actor.get_input() or {}
        config = RadarConfig.from_input(
            raw_input,
            env_max_charge_usd=os.environ.get("ACTOR_MAX_TOTAL_CHARGE_USD"),
        )
        engine = RadarEngine()
        result = await asyncio.to_thread(engine.run, config)

        charge_fn = getattr(Actor, "charge", None)
        if callable(charge_fn):
            for event_name, count in result.billing.get("events", {}).items():
                if count > 0:
                    try:
                        await charge_fn(event_name=event_name, count=int(count))
                    except Exception as exc:  # pragma: no cover - platform SDK fallback
                        Actor.log.warning(
                            f"PPE charge warning for {event_name} x{count}: {exc}"
                        )

        if result.opportunities:
            await Actor.push_data([item.to_dict() for item in result.opportunities])

        await Actor.set_value("OUTPUT", result.to_summary_dict())
        await Actor.set_value(
            "GRANTS_FUNDING_BRIEF.md",
            result.markdown_brief,
            content_type="text/markdown",
        )
        Actor.log.info(
            f"Completed Grants.gov & USASpending Radar run: scanned={result.total_scanned}, "
            f"returned={result.total_returned}, total_usd={result.billing.get('total_usd')}"
        )


def _should_use_apify_runtime(argv: Sequence[str]) -> bool:
    if argv:
        return False
    if os.environ.get("APIFY_IS_AT_HOME", "").strip().lower() in ("1", "true", "yes"):
        return True
    try:
        import apify  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        return False
    return bool(os.environ.get("APIFY_DEFAULT_KEY_VALUE_STORE_ID"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    if _should_use_apify_runtime(effective_argv):
        asyncio.run(run_apify_actor())
        return 0
    return run_cli(effective_argv)


if __name__ == "__main__":
    raise SystemExit(main())
