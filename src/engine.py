"""Core orchestration, deduplication, 0-100 urgency/match scoring, and GRANTS_FUNDING_BRIEF.md generator."""

from __future__ import annotations

import math
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from src.billing import (
    BillingLedger,
    EVENT_ACTOR_START,
    EVENT_OPPORTUNITY_ENRICHED,
    EVENT_RECORD_EMITTED,
    EVENT_SOURCE_QUERY,
)
from src.fetcher import FetchError, SafeHttpFetcher
from src.models import (
    FundingRecord,
    RadarConfig,
    RadarRunResult,
    SOURCE_LABELS,
    SourceExecutionStat,
)
from src.sources import (
    GRANTS_GOV_FETCH_URL,
    fetch_grants_gov_pages,
    fetch_usaspending_pages,
    format_utc_iso,
    match_and_filter_record,
    merge_grants_gov_detail,
    parse_date_utc,
)

_NORM_RE = re.compile(r"[^a-z0-9]+")


def _normalize_fingerprint(text: str) -> str:
    return _NORM_RE.sub(" ", text.lower()).strip()


def compute_dedup_key(record: FundingRecord) -> str:
    """Compute a deterministic fingerprint to collapse duplicate re-publications."""
    close_day = record.close_date[:10] if record.close_date else ""
    agency_norm = _normalize_fingerprint(record.agency_name)[:60]
    title_norm = _normalize_fingerprint(record.title)[:120]
    return f"{record.source}|{agency_norm}|{title_norm}|{close_day}"


def score_and_classify_record(
    record: FundingRecord,
    config: RadarConfig,
    now: datetime,
) -> FundingRecord:
    """Compute 0-100 deadline_urgency_score, relevance_match_score, and priority_score."""
    days_left: Optional[int] = None
    if record.close_date:
        close_dt = parse_date_utc(record.close_date)
        if close_dt is not None:
            delta_seconds = (close_dt - now).total_seconds()
            if delta_seconds < 0:
                days_left = -int(math.ceil(abs(delta_seconds) / 86400.0))
            else:
                days_left = int(delta_seconds // 86400)
    record.days_until_deadline = days_left

    # 1. Deadline Urgency Score (0-100)
    if record.record_type == "grant_award_benchmark":
        urgency_tier = "benchmark_award"
        urgency_score = 20.0
    elif record.opp_status in ("closed", "archived") or (
        days_left is not None and days_left < 0
    ):
        urgency_tier = "closed"
        urgency_score = 0.0
    elif days_left is None:
        urgency_tier = "rolling"
        urgency_score = 45.0
    elif days_left <= 7:
        urgency_tier = "critical"
        urgency_score = round(min(100.0, 98.0 - days_left * 1.0), 1)
    elif days_left <= 21:
        urgency_tier = "high"
        urgency_score = round(88.0 - (days_left - 8) * 0.8, 1)
    elif days_left <= 45:
        urgency_tier = "medium"
        urgency_score = round(72.0 - (days_left - 22) * 0.6, 1)
    elif days_left <= 90:
        urgency_tier = "low"
        urgency_score = round(54.0 - (days_left - 46) * 0.3, 1)
    else:
        urgency_tier = "long_horizon"
        urgency_score = 35.0

    record.urgency_tier = urgency_tier
    record.deadline_urgency_score = max(0.0, min(100.0, round(urgency_score, 1)))

    # 2. Relevance & Fit Match Score (0-100)
    terms = config.search_terms
    title_lower = record.title.lower()
    if terms:
        matched_count = len(record.matched_keywords)
        coverage = min(1.0, matched_count / max(1, min(len(terms), 3)))
        title_hits = sum(
            1 for kw in record.matched_keywords if kw.lower() in title_lower
        )
        keyword_pts = min(55.0, 32.0 * coverage + min(23.0, 14.0 * title_hits))
    else:
        keyword_pts = 35.0

    # Agency alignment bonus (up to 15 pts)
    agency_pts = 15.0 if config.agencies else 8.0

    # Eligibility match bonus (up to 15 pts)
    resolved_elig = config.resolved_eligibility_codes
    if resolved_elig:
        if record.eligibility_codes and any(
            c in record.eligibility_codes or c == "99" for c in resolved_elig
        ):
            elig_pts = 15.0
        elif record.eligibility_codes:
            elig_pts = 12.0
        else:
            elig_pts = 8.0
    else:
        elig_pts = 10.0 if record.eligibility_categories else 6.0

    # Metadata & CFDA completeness (up to 15 pts)
    completeness_pts = 0.0
    if record.agency_name:
        completeness_pts += 3.0
    if record.cfda_numbers:
        completeness_pts += 4.0
    if record.award_ceiling_usd is not None or record.award_floor_usd is not None:
        completeness_pts += 4.0
    if record.close_date:
        completeness_pts += 2.0
    if record.official_url:
        completeness_pts += 2.0

    match_score = min(
        100.0,
        round(keyword_pts + agency_pts + elig_pts + completeness_pts, 1),
    )
    record.relevance_match_score = match_score

    # 3. Funding magnitude component (0-100)
    ceiling = record.award_ceiling_usd or record.award_floor_usd or record.estimated_total_funding_usd
    if ceiling is None:
        mag_score = 45.0
    elif ceiling >= 5_000_000:
        mag_score = 100.0
    elif ceiling >= 1_000_000:
        mag_score = 85.0
    elif ceiling >= 250_000:
        mag_score = 70.0
    elif ceiling >= 50_000:
        mag_score = 55.0
    else:
        mag_score = 40.0

    # Combined priority score (active solicitations favored over historical benchmarks)
    base_priority = (
        0.55 * record.relevance_match_score
        + 0.30 * record.deadline_urgency_score
        + 0.15 * mag_score
    )
    if record.record_type == "grant_opportunity" and urgency_tier != "closed":
        base_priority += 6.0
    record.priority_score = max(0.0, min(100.0, round(base_priority, 1)))
    record.dedup_key = compute_dedup_key(record)
    return record


def deduplicate_records(
    records: Sequence[FundingRecord],
) -> Tuple[List[FundingRecord], int]:
    """Collapse duplicate (source, opportunity_id) and identical agency+title+close_date records."""
    by_exact: Dict[Tuple[str, str], FundingRecord] = {}
    removed = 0

    for rec in records:
        exact_key = (rec.source, rec.opportunity_id)
        existing = by_exact.get(exact_key)
        if existing is None:
            by_exact[exact_key] = rec
        else:
            removed += 1
            if rec.priority_score > existing.priority_score:
                by_exact[exact_key] = rec

    by_fp: Dict[str, FundingRecord] = {}
    for rec in by_exact.values():
        fp = rec.dedup_key or compute_dedup_key(rec)
        existing = by_fp.get(fp)
        if existing is None:
            by_fp[fp] = rec
        else:
            removed += 1
            if (rec.priority_score, len(rec.summary)) > (
                existing.priority_score,
                len(existing.summary),
            ):
                by_fp[fp] = rec

    return list(by_fp.values()), removed


def _format_usd(amount: Optional[float]) -> str:
    if amount is None:
        return "Undisclosed"
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:.2f}M"
    if amount >= 1_000:
        return f"${amount / 1_000:.1f}K"
    return f"${amount:,.0f}"


def _format_award_range(record: FundingRecord) -> str:
    if record.record_type == "grant_award_benchmark":
        return f"{_format_usd(record.award_ceiling_usd)} (Award)"
    floor_s = _format_usd(record.award_floor_usd) if record.award_floor_usd is not None else None
    ceil_s = _format_usd(record.award_ceiling_usd) if record.award_ceiling_usd is not None else None
    if floor_s and ceil_s:
        return f"{floor_s} – {ceil_s}"
    if ceil_s:
        return f"Up to {ceil_s}"
    if floor_s:
        return f"From {floor_s}"
    if record.estimated_total_funding_usd is not None:
        return f"Pool {_format_usd(record.estimated_total_funding_usd)}"
    return "Undisclosed"


def build_markdown_brief(
    run_timestamp: str,
    config: RadarConfig,
    source_stats: Sequence[SourceExecutionStat],
    opportunities: Sequence[FundingRecord],
    billing: Dict[str, Any],
    duplicates_removed: int,
) -> str:
    """Render GRANTS_FUNDING_BRIEF.md executive Markdown intelligence brief."""
    lines: List[str] = [
        "# US Federal R&D Grants & Award Intelligence Brief (`GRANTS_FUNDING_BRIEF.md`)",
        "",
        f"- **Generated (UTC):** `{run_timestamp}`",
        f"- **Search Terms:** `{', '.join(config.search_terms) or 'ALL'}`",
        f"- **Sources:** `{', '.join(config.sources)}` | **Agencies:** `{', '.join(config.agencies) or 'ALL'}`",
        f"- **Eligibility Filter:** `{', '.join(config.eligibilities) or 'ALL'}` | **Only Open (Grants.gov):** `{config.only_open}`",
        f"- **Records Returned:** `{len(opportunities)}` (duplicates removed: `{duplicates_removed}`)",
        f"- **PPE Billing Summary:** `${billing.get('total_usd', 0.0):.6f} USD` (budget stopped: `{billing.get('budget_stopped', False)}`)",
        "",
        "## Source Coverage & Enrichment",
        "",
        "| Source | Status | Pages | Details Enriched | Scanned | Matched | Duration (ms) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]

    for stat in source_stats:
        err_suffix = f" ({stat.error[:60]})" if stat.error else ""
        lines.append(
            f"| {stat.source_name} | {stat.status}{err_suffix} | {stat.pages_fetched} | "
            f"{stat.details_enriched} | {stat.raw_records_scanned} | {stat.matched_records} | {stat.duration_ms} |"
        )

    lines.extend(["", "## Ranked Federal Opportunities & Award Benchmarks", ""])
    if not opportunities:
        lines.extend(
            [
                "_No matching federal funding records found for the current filters. "
                "Try broadening keywords, clearing agency/eligibility filters, or disabling `minAwardFloor`._",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "| # | Priority | Urgency (0-100) | Match (0-100) | Source | Agency | Award Range | Deadline (UTC) | Title |",
                "| ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |",
            ]
        )
        for idx, rec in enumerate(opportunities, start=1):
            safe_title = rec.title.replace("|", "/").strip()
            range_str = _format_award_range(rec)
            dl_str = rec.close_date[:10] if rec.close_date else "Rolling / TBD"
            if rec.days_until_deadline is not None and rec.record_type == "grant_opportunity":
                dl_str = f"{dl_str} ({rec.days_until_deadline}d)"
            lines.append(
                f"| {idx} | {rec.priority_score:.1f} | {rec.deadline_urgency_score:.1f} (`{rec.urgency_tier}`) | "
                f"{rec.relevance_match_score:.1f} | `{rec.source}` | {rec.agency_code or rec.agency_name} | "
                f"{range_str} | {dl_str} | [{safe_title}]({rec.official_url}) |"
            )

        lines.extend(["", "## Top-10 Funding Action Cards", ""])
        for idx, rec in enumerate(opportunities[:10], start=1):
            range_str = _format_award_range(rec)
            cfda_str = ", ".join(rec.cfda_numbers) if rec.cfda_numbers else "n/a"
            elig_str = (
                ", ".join(rec.eligibility_categories[:4])
                if rec.eligibility_categories
                else "See official NOFO"
            )
            kw_str = ", ".join(rec.matched_keywords) if rec.matched_keywords else "n/a"
            lines.extend(
                [
                    f"### {idx}. {rec.title}",
                    f"- **Source / ID:** `{rec.source}` / `{rec.opportunity_id}` (`{rec.opportunity_number}`)",
                    f"- **Federal Agency:** {rec.agency_name} (`{rec.agency_code or 'N/A'}`) — {rec.sub_agency_name}",
                    f"- **Status / Type:** `{rec.opp_status}` ({rec.doc_type}) | **CFDA:** `{cfda_str}`",
                    f"- **Award Range:** {range_str} | **Deadline:** `{rec.close_date or 'Not specified'}` | **Urgency:** `{rec.deadline_urgency_score:.1f}/100 ({rec.urgency_tier})` | **Match:** `{rec.relevance_match_score:.1f}/100` | **Priority:** `{rec.priority_score:.1f}/100`",
                    f"- **Eligibility:** {elig_str}",
                    f"- **Matched Keywords:** `{kw_str}`",
                    f"- **Official Portal:** {rec.official_url}",
                    f"- **Summary:** {rec.summary}",
                    "",
                ]
            )

    lines.extend(
        [
            "## Compliance & Security Governance",
            "",
            "- **Zero-PII Enforcement:** Excludes `agencyContactName`, `agencyContactEmail`, `agencyContactPhone`, `agencyPhone`, and `agencyAddressDesc`; avoids Grants.gov grantor personal-name leaks; redacts individual recipient names, emails, phones, and contact attributions.",
            "- **SSRF Hardening:** Strictly allowlists HTTPS port 443 to `api.grants.gov` and `api.usaspending.gov` with public-IP DNS verification, redirect validation, and bounded response decompression.",
            "",
            "## DevPulse Labs MCP & Apify Ecosystem",
            "",
            "- **Hosted Apify Store & Cloud MCP Actors:** Explore our full suite of zero-PII public intelligence Actors at [https://apify.com/devpulse_labs](https://apify.com/devpulse_labs).",
            "- **Ship Production MCP Servers Faster:** Grab the [**MCP Production Starter Kit ($29/$49)**](https://havsoul.gumroad.com/l/mcp-production-starter-kit) — 5 battle-tested Python & TypeScript MCP server templates (`stdio` + Streamable HTTP) with SSRF DNS/redirect defense, token-bucket rate limiting, prompt-injection sanitization, and micro-USD budget circuit breakers.",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


class RadarEngine:
    """Coordinates Grants.gov & USASpending API queries, enrichment, PPE billing, and brief rendering."""

    def __init__(
        self,
        fetcher: Optional[SafeHttpFetcher] = None,
        now_provider: Optional[Callable[[], datetime]] = None,
        charge_callback: Optional[Callable[[str, int], None]] = None,
    ) -> None:
        self._fetcher = fetcher
        self._now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        self._charge_callback = charge_callback

    def inspect_opportunity(
        self,
        opportunity_id: str,
        keywords: Sequence[str] = (),
        max_budget_usd: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Fetch and score a single Grants.gov opportunity via fetchOpportunity."""
        now = self._now_provider().astimezone(timezone.utc)
        fetcher = self._fetcher or SafeHttpFetcher(timeout_seconds=20.0)
        ledger = BillingLedger(
            max_budget_usd=max_budget_usd,
            charge_callback=self._charge_callback,
        )
        opp_clean = str(opportunity_id).strip()
        if not opp_clean:
            raise ValueError("opportunity_id must be a non-empty string or integer.")

        if not ledger.charge(EVENT_ACTOR_START, 1):
            return {
                "run_timestamp": format_utc_iso(now),
                "budget_stopped": True,
                "billing": ledger.to_dict(),
                "opportunity": None,
            }
        if not ledger.charge(EVENT_OPPORTUNITY_ENRICHED, 1):
            return {
                "run_timestamp": format_utc_iso(now),
                "budget_stopped": True,
                "billing": ledger.to_dict(),
                "opportunity": None,
            }

        opp_arg: Any = int(opp_clean) if opp_clean.isdigit() else opp_clean
        payload = fetcher.post_json(GRANTS_GOV_FETCH_URL, {"opportunityId": opp_arg})
        base = FundingRecord(
            source="grants_gov",
            source_name=SOURCE_LABELS["grants_gov"],
            record_type="grant_opportunity",
            opportunity_id=opp_clean,
            opportunity_number=opp_clean,
            title=f"Grants.gov Opportunity {opp_clean}",
            summary="",
            agency_code="",
            agency_name="Federal Agency",
            sub_agency_name="Federal Agency",
            opp_status="posted",
            doc_type="synopsis",
            official_url=f"https://www.grants.gov/search-results-detail/{opp_clean}",
        )
        if isinstance(payload, Mapping):
            merge_grants_gov_detail(base, payload)
        config = RadarConfig.from_input({"keywords": list(keywords)} if keywords else {})
        ok, matched = match_and_filter_record(base, config, now)
        base.matched_keywords = matched if ok else []
        score_and_classify_record(base, config, now)

        emitted: Optional[Dict[str, Any]] = None
        if ledger.charge(EVENT_RECORD_EMITTED, 1):
            emitted = base.to_dict()

        return {
            "run_timestamp": format_utc_iso(now),
            "budget_stopped": ledger.budget_stopped,
            "billing": ledger.to_dict(),
            "opportunity": emitted,
        }

    def run(self, config: RadarConfig) -> RadarRunResult:
        now = self._now_provider().astimezone(timezone.utc)
        run_timestamp = format_utc_iso(now) or ""
        fetcher = self._fetcher or SafeHttpFetcher(timeout_seconds=config.timeout_seconds)
        ledger = BillingLedger(
            max_budget_usd=config.max_budget_usd,
            charge_callback=self._charge_callback,
        )

        source_stats: List[SourceExecutionStat] = []
        matched_records: List[FundingRecord] = []
        total_scanned = 0

        if not ledger.charge(EVENT_ACTOR_START, 1):
            for src in config.sources:
                source_stats.append(
                    SourceExecutionStat(
                        source=src,
                        source_name=SOURCE_LABELS.get(src, src),
                        status="budget_stopped",
                        error="Budget exhausted before actor start.",
                    )
                )
            billing_dict = ledger.to_dict()
            brief = build_markdown_brief(
                run_timestamp, config, source_stats, [], billing_dict, 0
            )
            return RadarRunResult(
                run_timestamp=run_timestamp,
                query_summary=self._query_summary(config),
                total_scanned=0,
                total_matched_before_dedup=0,
                duplicates_removed=0,
                total_returned=0,
                budget_stopped=True,
                source_stats=source_stats,
                billing=billing_dict,
                opportunities=[],
                markdown_brief=brief,
            )

        for source_id in config.sources:
            t0 = time.monotonic()
            stat = SourceExecutionStat(
                source=source_id,
                source_name=SOURCE_LABELS.get(source_id, source_id),
                status="ok",
            )

            def _can_afford_page() -> bool:
                if ledger.can_afford(EVENT_SOURCE_QUERY, 1):
                    return True
                ledger.charge(EVENT_SOURCE_QUERY, 1)
                return False

            def _record_page_charge() -> None:
                ledger.charge(EVENT_SOURCE_QUERY, 1)

            def _can_afford_detail() -> bool:
                if ledger.can_afford(EVENT_OPPORTUNITY_ENRICHED, 1):
                    return True
                ledger.charge(EVENT_OPPORTUNITY_ENRICHED, 1)
                return False

            def _record_detail_charge() -> None:
                ledger.charge(EVENT_OPPORTUNITY_ENRICHED, 1)

            try:
                if source_id == "grants_gov":
                    raw_records, pages, enriched_cnt, scanned, b_stopped = fetch_grants_gov_pages(
                        config=config,
                        now=now,
                        post_json=fetcher.post_json,
                        can_afford_page=_can_afford_page,
                        on_page_fetched=_record_page_charge,
                        can_afford_detail=_can_afford_detail,
                        on_detail_fetched=_record_detail_charge,
                    )
                    stat.details_enriched = enriched_cnt
                elif source_id == "usaspending":
                    raw_records, pages, scanned, b_stopped = fetch_usaspending_pages(
                        config=config,
                        now=now,
                        post_json=fetcher.post_json,
                        can_afford_page=_can_afford_page,
                        on_page_fetched=_record_page_charge,
                    )
                else:
                    stat.status = "error"
                    stat.error = f"Unsupported source: {source_id}"
                    source_stats.append(stat)
                    continue

                stat.pages_fetched = pages
                stat.raw_records_scanned = scanned
                total_scanned += scanned

                for rec in raw_records:
                    ok, kws = match_and_filter_record(rec, config, now)
                    if ok:
                        rec.matched_keywords = kws
                        score_and_classify_record(rec, config, now)
                        matched_records.append(rec)
                        stat.matched_records += 1

                if b_stopped:
                    stat.status = "budget_stopped"
            except FetchError as exc:
                stat.status = "error"
                stat.error = str(exc)
            except Exception as exc:  # pragma: no cover - defensive degradation
                stat.status = "error"
                stat.error = f"Unexpected parser error: {exc}"

            stat.duration_ms = int((time.monotonic() - t0) * 1000)
            source_stats.append(stat)

        total_matched_before_dedup = len(matched_records)
        deduped, duplicates_removed = deduplicate_records(matched_records)

        deduped.sort(
            key=lambda r: (
                -r.priority_score,
                -r.deadline_urgency_score,
                r.days_until_deadline
                if (r.days_until_deadline is not None and r.days_until_deadline >= 0)
                else 999999,
                r.opportunity_id,
            )
        )

        emitted: List[FundingRecord] = []
        for rec in deduped[: config.max_output_items]:
            if not ledger.charge(EVENT_RECORD_EMITTED, 1):
                break
            emitted.append(rec)

        billing_dict = ledger.to_dict()
        brief = build_markdown_brief(
            run_timestamp=run_timestamp,
            config=config,
            source_stats=source_stats,
            opportunities=emitted,
            billing=billing_dict,
            duplicates_removed=duplicates_removed,
        )

        return RadarRunResult(
            run_timestamp=run_timestamp,
            query_summary=self._query_summary(config),
            total_scanned=total_scanned,
            total_matched_before_dedup=total_matched_before_dedup,
            duplicates_removed=duplicates_removed,
            total_returned=len(emitted),
            budget_stopped=ledger.budget_stopped,
            source_stats=source_stats,
            billing=billing_dict,
            opportunities=emitted,
            markdown_brief=brief,
        )

    @staticmethod
    def _query_summary(config: RadarConfig) -> Dict[str, Any]:
        return {
            "query": config.query,
            "keywords": list(config.keywords),
            "search_terms": list(config.search_terms),
            "sources": list(config.sources),
            "agencies": list(config.agencies),
            "eligibilities": list(config.eligibilities),
            "opp_statuses": list(config.opp_statuses),
            "min_award_floor": config.min_award_floor,
            "max_award_ceiling": config.max_award_ceiling,
            "max_days_until_deadline": config.max_days_until_deadline,
            "only_open": config.only_open,
            "enrich_opportunity_details": config.enrich_opportunity_details,
            "max_detail_fetches": config.max_detail_fetches,
            "max_pages_per_source": config.max_pages_per_source,
            "usaspending_lookback_days": config.usaspending_lookback_days,
            "max_output_items": config.max_output_items,
            "max_budget_usd": config.max_budget_usd,
        }
