"""Data models, input normalization, and agency/eligibility mappings."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

DEFAULT_USER_AGENT: str = "grants-gov-funding-radar-mcp/0.1 (+https://apify.com/devpulse_labs)"

SUPPORTED_SOURCES: Tuple[str, ...] = ("grants_gov", "usaspending")
SUPPORTED_OPP_STATUSES: Tuple[str, ...] = ("posted", "forecasted", "closed", "archived")

SOURCE_LABELS: Dict[str, str] = {
    "grants_gov": "Grants.gov Federal Grant Opportunities API",
    "usaspending": "USASpending.gov Federal Grant Awards API v2",
}

# Maps friendly agency shortcuts -> Grants.gov agency codes.
AGENCY_TO_GRANTS_GOV_CODES: Dict[str, Tuple[str, ...]] = {
    "NIH": ("HHS-NIH11",),
    "NSF": ("NSF",),
    "DOE": ("DOE", "PAMS"),
    "DOD": ("DOD",),
    "NASA": ("NASA",),
    "EPA": ("EPA",),
    "HHS": ("HHS",),
    "USDA": ("USDA",),
    "DOC": ("DOC",),
    "DHS": ("DHS",),
    "ED": ("ED",),
    "DOT": ("DOT",),
    "DOI": ("DOI",),
    "DOL": ("DOL",),
    "USDOJ": ("USDOJ",),
    "DOJ": ("USDOJ",),
    "VA": ("VA",),
}

# Maps friendly agency shortcuts -> USASpending agency filter dicts.
AGENCY_TO_USASPENDING_SPEC: Dict[str, Tuple[str, str]] = {
    "NIH": ("subtier", "National Institutes of Health"),
    "HHS-NIH11": ("subtier", "National Institutes of Health"),
    "NSF": ("toptier", "National Science Foundation"),
    "DOE": ("toptier", "Department of Energy"),
    "PAMS": ("toptier", "Department of Energy"),
    "DOD": ("toptier", "Department of Defense"),
    "NASA": ("toptier", "National Aeronautics and Space Administration"),
    "EPA": ("toptier", "Environmental Protection Agency"),
    "HHS": ("toptier", "Department of Health and Human Services"),
    "USDA": ("toptier", "Department of Agriculture"),
    "DOC": ("toptier", "Department of Commerce"),
    "DHS": ("toptier", "Department of Homeland Security"),
    "ED": ("toptier", "Department of Education"),
    "DOT": ("toptier", "Department of Transportation"),
    "DOI": ("toptier", "Department of the Interior"),
    "DOL": ("toptier", "Department of Labor"),
    "USDOJ": ("toptier", "Department of Justice"),
    "DOJ": ("toptier", "Department of Justice"),
    "VA": ("toptier", "Department of Veterans Affairs"),
}

# Maps friendly eligibility aliases -> Grants.gov 2-digit applicantType codes.
ELIGIBILITY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "university": ("06", "20"),
    "universities": ("06", "20"),
    "higher_education": ("06", "20"),
    "higher-education": ("06", "20"),
    "academic": ("06", "20"),
    "public_university": ("06",),
    "private_university": ("20",),
    "nonprofit": ("12", "13"),
    "nonprofits": ("12", "13"),
    "non_profit": ("12", "13"),
    "501c3": ("12",),
    "small_business": ("23",),
    "small-business": ("23",),
    "startup": ("23", "22"),
    "for_profit": ("22",),
    "for-profit": ("22",),
    "state_local": ("00", "01", "02", "04", "05"),
    "government": ("00", "01", "02", "04"),
    "tribal": ("07", "11"),
    "individual": ("21",),
    "unrestricted": ("99",),
}

ELIGIBILITY_CODE_LABELS: Dict[str, str] = {
    "00": "State governments",
    "01": "County governments",
    "02": "City or township governments",
    "04": "Special district governments",
    "05": "Independent school districts",
    "06": "Public and State controlled institutions of higher education",
    "07": "Native American tribal governments (Federally recognized)",
    "08": "Public housing authorities/Indian housing authorities",
    "11": "Native American tribal organizations",
    "12": "Nonprofits having a 501(c)(3) status with the IRS",
    "13": "Nonprofits without 501(c)(3) status",
    "20": "Private institutions of higher education",
    "21": "Individuals",
    "22": "For profit organizations other than small businesses",
    "23": "Small businesses",
    "25": "Others",
    "99": "Unrestricted",
}


def _clean_string_list(value: Any) -> Tuple[str, ...]:
    """Normalize a list or comma-separated string into unique stripped strings."""
    if value is None:
        return ()
    items: Iterable[Any]
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        items = value
    else:
        return ()
    seen = set()
    cleaned: List[str] = []
    for raw in items:
        text = str(raw).strip()
        if not text:
            continue
        key = text.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    return tuple(cleaned)


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def _parse_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off"):
        return False
    return default


def parse_optional_budget_usd(value: Any) -> Optional[float]:
    """Parse an optional budget limit in USD safely.

    Returns ``None`` when unlimited, empty, non-finite (e.g., ``float('inf')``),
    or non-positive.
    """
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0.0:
        return None
    return parsed


def _parse_non_negative_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed) or parsed < 0.0:
        return default
    return parsed


@dataclass(frozen=True)
class RadarConfig:
    """Normalized execution configuration for a Grants.gov & USASpending radar run."""

    query: str = "artificial intelligence"
    keywords: Tuple[str, ...] = ("artificial intelligence", "clean energy", "biomedical")
    sources: Tuple[str, ...] = SUPPORTED_SOURCES
    agencies: Tuple[str, ...] = ()
    eligibilities: Tuple[str, ...] = ()
    opp_statuses: Tuple[str, ...] = ("posted", "forecasted")
    min_award_floor: float = 0.0
    max_award_ceiling: float = 0.0
    max_days_until_deadline: int = 0
    only_open: bool = True
    enrich_opportunity_details: bool = True
    max_detail_fetches: int = 15
    max_pages_per_source: int = 2
    usaspending_lookback_days: int = 365
    max_output_items: int = 20
    max_budget_usd: Optional[float] = None
    timeout_seconds: float = 20.0

    @property
    def search_terms(self) -> Tuple[str, ...]:
        """Deduplicated search terms combining query and keywords."""
        terms: List[str] = []
        seen = set()
        if self.query.strip():
            q = self.query.strip()
            seen.add(q.lower())
            terms.append(q)
        for kw in self.keywords:
            k = kw.strip()
            if k and k.lower() not in seen:
                seen.add(k.lower())
                terms.append(k)
        return tuple(terms)

    @property
    def resolved_grants_gov_agency_codes(self) -> Tuple[str, ...]:
        """Expand friendly agency shortcuts (NIH/NSF/DOE/DOD) into Grants.gov codes."""
        codes: List[str] = []
        seen = set()
        for raw in self.agencies:
            upper = raw.strip().upper()
            if not upper:
                continue
            mapped = AGENCY_TO_GRANTS_GOV_CODES.get(upper, (upper,))
            for code in mapped:
                if code not in seen:
                    seen.add(code)
                    codes.append(code)
        return tuple(codes)

    @property
    def resolved_eligibility_codes(self) -> Tuple[str, ...]:
        """Expand friendly eligibility aliases into Grants.gov 2-digit codes."""
        codes: List[str] = []
        seen = set()
        for raw in self.eligibilities:
            token = raw.strip().lower().replace(" ", "_")
            if not token:
                continue
            if token in ELIGIBILITY_ALIASES:
                mapped = ELIGIBILITY_ALIASES[token]
            elif token.isdigit() and len(token) == 2:
                mapped = (token,)
            else:
                # Try substring match on official labels
                matched_codes = [
                    code
                    for code, label in ELIGIBILITY_CODE_LABELS.items()
                    if token.replace("_", " ") in label.lower()
                ]
                mapped = tuple(matched_codes) if matched_codes else ()
            for code in mapped:
                if code not in seen:
                    seen.add(code)
                    codes.append(code)
        return tuple(codes)

    @classmethod
    def from_input(
        cls,
        raw: Optional[Mapping[str, Any]] = None,
        env_max_charge_usd: Optional[str] = None,
    ) -> "RadarConfig":
        """Build a validated RadarConfig from Apify camelCase or CLI snake_case dict."""
        data: Mapping[str, Any] = raw or {}

        has_query = "query" in data and data.get("query") is not None
        raw_query = str(data.get("query", "")).strip() if has_query else ""

        has_keywords = "keywords" in data and data.get("keywords") is not None
        raw_keywords = _clean_string_list(data.get("keywords")) if has_keywords else ()

        if not has_query and not has_keywords:
            query = "artificial intelligence"
            keywords: Tuple[str, ...] = ("artificial intelligence", "clean energy", "biomedical")
        elif has_query and not has_keywords:
            query = raw_query
            keywords = ()
        elif not has_query and has_keywords:
            query = raw_keywords[0] if raw_keywords else ""
            keywords = raw_keywords
        else:
            query = raw_query
            keywords = raw_keywords

        raw_sources = _clean_string_list(data.get("sources"))
        if raw_sources:
            sources = tuple(
                s.lower() for s in raw_sources if s.lower() in SUPPORTED_SOURCES
            )
            if not sources:
                sources = SUPPORTED_SOURCES
        else:
            sources = SUPPORTED_SOURCES

        agencies = _clean_string_list(data.get("agencies"))
        eligibilities = _clean_string_list(data.get("eligibilities"))

        raw_statuses = _clean_string_list(
            data.get("oppStatuses", data.get("opp_statuses"))
        )
        if raw_statuses:
            opp_statuses = tuple(
                s.lower() for s in raw_statuses if s.lower() in SUPPORTED_OPP_STATUSES
            )
            if not opp_statuses:
                opp_statuses = ("posted", "forecasted")
        else:
            opp_statuses = ("posted", "forecasted")

        min_award_floor = _parse_non_negative_float(
            data.get("minAwardFloor", data.get("min_award_floor", 0.0)),
            default=0.0,
        )
        max_award_ceiling = _parse_non_negative_float(
            data.get("maxAwardCeiling", data.get("max_award_ceiling", 0.0)),
            default=0.0,
        )
        max_days_until_deadline = _clamp_int(
            data.get("maxDaysUntilDeadline", data.get("max_days_until_deadline", 0)),
            default=0,
            minimum=0,
            maximum=3650,
        )
        only_open = _parse_bool(
            data.get("onlyOpen", data.get("only_open")),
            default=True,
        )
        enrich_opportunity_details = _parse_bool(
            data.get("enrichOpportunityDetails", data.get("enrich_opportunity_details")),
            default=True,
        )
        max_detail_fetches = _clamp_int(
            data.get("maxDetailFetches", data.get("max_detail_fetches", 15)),
            default=15,
            minimum=0,
            maximum=50,
        )
        max_pages_per_source = _clamp_int(
            data.get("maxPagesPerSource", data.get("max_pages_per_source", 2)),
            default=2,
            minimum=1,
            maximum=10,
        )
        usaspending_lookback_days = _clamp_int(
            data.get("usaspendingLookbackDays", data.get("usaspending_lookback_days", 365)),
            default=365,
            minimum=7,
            maximum=1825,
        )
        max_output_items = _clamp_int(
            data.get("maxOutputItems", data.get("max_output_items", 20)),
            default=20,
            minimum=1,
            maximum=200,
        )

        explicit_usd = parse_optional_budget_usd(
            data.get("maxBudgetUsd", data.get("max_budget_usd"))
        )
        if explicit_usd is None:
            raw_cents = data.get("maxBudgetCents", data.get("max_budget_cents"))
            try:
                cents_val = int(raw_cents) if raw_cents is not None else 0
            except (TypeError, ValueError):
                cents_val = 0
            if cents_val > 0:
                explicit_usd = cents_val / 100.0

        env_usd = parse_optional_budget_usd(env_max_charge_usd)
        if explicit_usd is not None and env_usd is not None:
            max_budget_usd: Optional[float] = min(explicit_usd, env_usd)
        elif explicit_usd is not None:
            max_budget_usd = explicit_usd
        else:
            max_budget_usd = env_usd

        raw_timeout = data.get("timeoutSeconds", data.get("timeout_seconds", 20.0))
        try:
            timeout_seconds = float(raw_timeout)
            if not math.isfinite(timeout_seconds):
                timeout_seconds = 20.0
        except (TypeError, ValueError):
            timeout_seconds = 20.0
        timeout_seconds = max(3.0, min(60.0, timeout_seconds))

        return cls(
            query=query,
            keywords=keywords,
            sources=sources,
            agencies=agencies,
            eligibilities=eligibilities,
            opp_statuses=opp_statuses,
            min_award_floor=min_award_floor,
            max_award_ceiling=max_award_ceiling,
            max_days_until_deadline=max_days_until_deadline,
            only_open=only_open,
            enrich_opportunity_details=enrich_opportunity_details,
            max_detail_fetches=max_detail_fetches,
            max_pages_per_source=max_pages_per_source,
            usaspending_lookback_days=usaspending_lookback_days,
            max_output_items=max_output_items,
            max_budget_usd=max_budget_usd,
            timeout_seconds=timeout_seconds,
        )


@dataclass
class FundingRecord:
    """Normalized, Zero-PII federal funding opportunity or historical grant award."""

    source: str
    source_name: str
    record_type: str  # "grant_opportunity" | "grant_award_benchmark"
    opportunity_id: str
    opportunity_number: str
    title: str
    summary: str
    agency_code: str
    agency_name: str
    sub_agency_name: str
    opp_status: str
    doc_type: str
    recipient_organization: Optional[str] = None
    cfda_numbers: List[str] = field(default_factory=list)
    funding_categories: List[str] = field(default_factory=list)
    funding_instruments: List[str] = field(default_factory=list)
    eligibility_codes: List[str] = field(default_factory=list)
    eligibility_categories: List[str] = field(default_factory=list)
    award_floor_usd: Optional[float] = None
    award_ceiling_usd: Optional[float] = None
    estimated_total_funding_usd: Optional[float] = None
    expected_awards_count: Optional[int] = None
    cost_sharing_required: Optional[bool] = None
    open_date: Optional[str] = None
    close_date: Optional[str] = None
    days_until_deadline: Optional[int] = None
    urgency_tier: str = "rolling"
    deadline_urgency_score: float = 0.0
    relevance_match_score: float = 0.0
    priority_score: float = 0.0
    matched_keywords: List[str] = field(default_factory=list)
    official_url: str = ""
    details_enriched: bool = False
    dedup_key: str = ""
    _search_corpus: str = field(default="", repr=False, compare=False)

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if not k.startswith("_")}


@dataclass
class SourceExecutionStat:
    """Per-source execution telemetry."""

    source: str
    source_name: str
    status: str
    pages_fetched: int = 0
    details_enriched: int = 0
    raw_records_scanned: int = 0
    matched_records: int = 0
    error: Optional[str] = None
    duration_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RadarRunResult:
    """Complete output of a Grants.gov & USASpending Funding Radar execution."""

    run_timestamp: str
    query_summary: Dict[str, Any]
    total_scanned: int
    total_matched_before_dedup: int
    duplicates_removed: int
    total_returned: int
    budget_stopped: bool
    source_stats: List[SourceExecutionStat]
    billing: Dict[str, Any]
    opportunities: List[FundingRecord]
    markdown_brief: str

    def to_summary_dict(self) -> Dict[str, Any]:
        return {
            "run_timestamp": self.run_timestamp,
            "query_summary": self.query_summary,
            "total_scanned": self.total_scanned,
            "total_matched_before_dedup": self.total_matched_before_dedup,
            "duplicates_removed": self.duplicates_removed,
            "total_returned": self.total_returned,
            "budget_stopped": self.budget_stopped,
            "source_stats": [s.to_dict() for s in self.source_stats],
            "billing": self.billing,
            "opportunities": [o.to_dict() for o in self.opportunities],
        }
