"""Official US federal funding API adapters (Grants.gov + USASpending.gov) and Zero-PII scrubbing."""

from __future__ import annotations

import html
import math
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from src.models import (
    AGENCY_TO_GRANTS_GOV_CODES,
    AGENCY_TO_USASPENDING_SPEC,
    ELIGIBILITY_CODE_LABELS,
    FundingRecord,
    RadarConfig,
    SOURCE_LABELS,
)

GRANTS_GOV_SEARCH_URL: str = "https://api.grants.gov/v1/api/search2"
GRANTS_GOV_FETCH_URL: str = "https://api.grants.gov/v1/api/fetchOpportunity"
GRANTS_GOV_PORTAL_PREFIX: str = "https://www.grants.gov/search-results-detail/"

USASPENDING_AWARD_SEARCH_URL: str = (
    "https://api.usaspending.gov/api/v2/search/spending_by_award/"
)
USASPENDING_AWARD_PORTAL_PREFIX: str = "https://www.usaspending.gov/award/"

_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)"
)
_CONTACT_PERSON_RE = re.compile(
    r"(?i)\b(?:program\s+officer|point\s+of\s+contact|grantor\s+contact|technical\s+contact|contact\s+person|poc)\s*[:\-]\s*(?:(?:dr|mr|ms|mrs|prof)\.?\s+)?[A-Z][a-z]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-z]+){1,2}"
)
_GRANTOR_LINE_RE = re.compile(r"(?im)^.*\bgrantor\b.*$")

_CLOSED_OPP_STATUSES = frozenset({"closed", "archived", "cancelled", "canceled"})

_ORG_INDICATOR_TOKENS = frozenset(
    {
        "university",
        "college",
        "institute",
        "institution",
        "foundation",
        "research",
        "hospital",
        "medical",
        "center",
        "centre",
        "laboratory",
        "laboratories",
        "lab",
        "labs",
        "corporation",
        "corp",
        "inc",
        "llc",
        "ltd",
        "llp",
        "association",
        "society",
        "council",
        "commission",
        "board",
        "authority",
        "department",
        "ministry",
        "agency",
        "city",
        "county",
        "state",
        "town",
        "village",
        "borough",
        "district",
        "government",
        "school",
        "academy",
        "trust",
        "system",
        "network",
        "partners",
        "group",
        "alliance",
        "consortium",
        "clinic",
        "health",
        "energy",
        "technologies",
        "technology",
        "tech",
        "bio",
        "biosciences",
        "therapeutics",
        "solutions",
        "services",
        "systems",
        "bank",
        "fund",
        "museum",
        "library",
        "regents",
        "trustees",
        "curators",
        "polytechnic",
        "enterprise",
        "enterprises",
        "company",
        "co.",
        "gmbh",
    }
)


def strip_html(raw: Optional[str]) -> str:
    """Convert raw HTML text into clean normalized plain text."""
    if not raw:
        return ""
    text = _SCRIPT_STYLE_RE.sub(" ", str(raw))
    text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def scrub_pii(text: str) -> str:
    """Redact personal email addresses, phone numbers, and contact-person attributions."""
    if not text:
        return ""
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = _CONTACT_PERSON_RE.sub("[REDACTED_CONTACT]", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def sanitize_recipient_organization(raw_name: Optional[str]) -> str:
    """Retain institutional recipient names and redact individual person names / PII."""
    if not raw_name:
        return "Undisclosed Institutional Recipient"
    cleaned = scrub_pii(strip_html(str(raw_name)))
    if not cleaned:
        return "Undisclosed Institutional Recipient"
    lower = cleaned.lower()
    if "redacted" in lower or "pii" in lower or "miscellaneous" in lower:
        return "[REDACTED_INDIVIDUAL_RECIPIENT]"

    tokens = [t.strip(".,;:()[]\"'") for t in re.split(r"[\s/&]+", lower) if t.strip(".,;:()[]\"'")]
    if any(tok in _ORG_INDICATOR_TOKENS for tok in tokens):
        return cleaned

    # Detect typical person-name patterns ("LAST, FIRST" or 2-3 word plain person names without org markers)
    if re.fullmatch(r"[A-Za-z\-']+,\s*[A-Za-z\-']+(?:\s+[A-Za-z]\.?)?", cleaned):
        return "[REDACTED_INDIVIDUAL_RECIPIENT]"
    if len(tokens) in (2, 3) and all(re.fullmatch(r"[a-z\-'.]+", tok) for tok in tokens):
        return "[REDACTED_INDIVIDUAL_RECIPIENT]"

    return cleaned


def _sanitize_official_agency_name(raw_name: Optional[str], fallback: str = "") -> str:
    """Extract an institutional agency name, rejecting Grants.gov grantor personal-name leaks."""
    if not raw_name:
        return fallback
    text = str(raw_name).strip()
    if not text:
        return fallback
    if "\ngrantor" in text.lower() or _GRANTOR_LINE_RE.match(text):
        return fallback
    cleaned = scrub_pii(strip_html(text))
    return cleaned or fallback


def truncate_text(text: str, max_len: int = 480) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."


def parse_date_utc(
    raw: Optional[str],
    end_of_day_if_date_only: bool = False,
) -> Optional[datetime]:
    """Parse Grants.gov (MM/DD/YYYY, Mon DD, YYYY ...), USASpending (YYYY-MM-DD), or ISO timestamps."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None

    # YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt.replace(hour=23, minute=59, second=59) if end_of_day_if_date_only else dt
        except ValueError:
            return None

    # MM/DD/YYYY (Grants.gov search2 openDate/closeDate)
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
        try:
            dt = datetime.strptime(text, "%m/%d/%Y").replace(tzinfo=timezone.utc)
            return dt.replace(hour=23, minute=59, second=59) if end_of_day_if_date_only else dt
        except ValueError:
            return None

    # ISO-8601 full timestamp
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt
    except ValueError:
        pass

    # Grants.gov verbose format: "Sep 02, 2026 12:00:00 AM EDT" / "Jan 28, 2027 12:00:00 AM EST"
    tz_stripped = re.sub(r"\s+(?:EST|EDT|CST|CDT|MST|MDT|PST|PDT|UTC|GMT)$", "", text).strip()
    for fmt in ("%b %d, %Y %I:%M:%S %p", "%B %d, %Y %I:%M:%S %p", "%b %d, %Y", "%B %d, %Y"):
        try:
            dt = datetime.strptime(tz_stripped, fmt).replace(tzinfo=timezone.utc)
            if fmt in ("%b %d, %Y", "%B %d, %Y") and end_of_day_if_date_only:
                return dt.replace(hour=23, minute=59, second=59)
            return dt
        except ValueError:
            continue

    return None


def format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_usd_amount(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in ("", "none", "null", "n/a", "na", "undisclosed"):
            return None
        cleaned = cleaned.replace("$", "").replace(",", "")
        try:
            num = float(cleaned)
        except ValueError:
            return None
    else:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
    if not math.isfinite(num) or num <= 0.0:
        return None
    return round(num, 2)


def _safe_positive_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        num = int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def build_grants_gov_search_payload(
    config: RadarConfig,
    page_index: int = 0,
    rows_per_page: int = 25,
) -> Dict[str, Any]:
    """Build a JSON POST body for https://api.grants.gov/v1/api/search2."""
    rows = max(1, min(100, int(rows_per_page)))
    primary_q = config.query.strip() or (config.keywords[0] if config.keywords else "")
    payload: Dict[str, Any] = {
        "keyword": primary_q,
        "oppStatuses": "|".join(config.opp_statuses) if config.opp_statuses else "posted|forecasted",
        "rows": rows,
        "startRecordNum": max(0, int(page_index) * rows),
    }
    agency_codes = config.resolved_grants_gov_agency_codes
    if agency_codes:
        payload["agencies"] = "|".join(agency_codes)
    elig_codes = config.resolved_eligibility_codes
    if elig_codes:
        payload["eligibilities"] = "|".join(elig_codes)
    return payload


def build_usaspending_search_payload(
    config: RadarConfig,
    now: datetime,
    page_index: int = 0,
    rows_per_page: int = 25,
) -> Dict[str, Any]:
    """Build a JSON POST body for https://api.usaspending.gov/api/v2/search/spending_by_award/."""
    start_date = (now - timedelta(days=config.usaspending_lookback_days)).astimezone(
        timezone.utc
    ).strftime("%Y-%m-%d")
    end_date = now.astimezone(timezone.utc).strftime("%Y-%m-%d")

    filters: Dict[str, Any] = {
        "award_type_codes": ["02", "03", "04", "05"],
        "time_period": [{"start_date": start_date, "end_date": end_date}],
    }
    terms = list(config.search_terms)
    if terms:
        filters["keywords"] = terms[:5]

    agency_specs: List[Dict[str, str]] = []
    seen_agencies = set()
    for raw_agency in config.agencies:
        key = raw_agency.strip().upper()
        spec = AGENCY_TO_USASPENDING_SPEC.get(key)
        if spec is None:
            # Handle subagency prefixes like DOE-ARPAE -> DOE, DOD-DARPA -> DOD
            prefix = key.split("-", 1)[0]
            spec = AGENCY_TO_USASPENDING_SPEC.get(prefix)
        if spec is not None and spec not in seen_agencies:
            seen_agencies.add(spec)
            agency_specs.append(
                {"type": "awarding", "tier": spec[0], "name": spec[1]}
            )
    if agency_specs:
        filters["agencies"] = agency_specs

    return {
        "fields": [
            "Award ID",
            "Recipient Name",
            "Award Amount",
            "Awarding Agency",
            "Awarding Sub Agency",
            "Start Date",
            "End Date",
            "Description",
            "Award Type",
            "CFDA Number",
        ],
        "filters": filters,
        "limit": max(1, min(100, int(rows_per_page))),
        "page": max(1, int(page_index) + 1),
        "sort": "Award Amount",
        "order": "desc",
    }


def parse_grants_gov_search_hit(hit: Mapping[str, Any]) -> Optional[FundingRecord]:
    """Parse a single Grants.gov search2 hit into a Zero-PII FundingRecord."""
    if not isinstance(hit, Mapping):
        return None
    opp_id = str(hit.get("id") or "").strip()
    if not opp_id:
        return None

    opp_num = str(hit.get("number") or opp_id).strip()
    title = scrub_pii(strip_html(str(hit.get("title") or ""))) or f"Grants.gov Opportunity {opp_id}"
    agency_code = str(hit.get("agencyCode") or "").strip()
    agency_name = _sanitize_official_agency_name(hit.get("agency"), fallback=agency_code or "Federal Agency")
    opp_status = str(hit.get("oppStatus") or "posted").strip().lower()
    doc_type = str(hit.get("docType") or "synopsis").strip().lower()

    cfda_raw = hit.get("cfdaList")
    cfda_numbers = (
        [str(c).strip() for c in cfda_raw if str(c).strip()]
        if isinstance(cfda_raw, list)
        else []
    )

    open_dt = parse_date_utc(hit.get("openDate"))
    close_dt = parse_date_utc(hit.get("closeDate"), end_of_day_if_date_only=True)
    official_url = f"{GRANTS_GOV_PORTAL_PREFIX}{urllib.parse.quote(opp_id, safe='')}"

    search_corpus = " ".join(
        part
        for part in (title, opp_num, agency_code, agency_name, " ".join(cfda_numbers))
        if part
    )

    return FundingRecord(
        source="grants_gov",
        source_name=SOURCE_LABELS["grants_gov"],
        record_type="grant_opportunity",
        opportunity_id=opp_id,
        opportunity_number=opp_num,
        title=truncate_text(title, max_len=240),
        summary=truncate_text(title, max_len=480),
        agency_code=agency_code,
        agency_name=agency_name,
        sub_agency_name=agency_name,
        opp_status=opp_status,
        doc_type=doc_type,
        cfda_numbers=cfda_numbers,
        open_date=format_utc_iso(open_dt),
        close_date=format_utc_iso(close_dt),
        official_url=official_url,
        details_enriched=False,
        _search_corpus=search_corpus,
    )


def merge_grants_gov_detail(
    record: FundingRecord,
    detail_payload: Mapping[str, Any],
) -> FundingRecord:
    """Enrich a Grants.gov FundingRecord with fetchOpportunity details while stripping all PII."""
    if not isinstance(detail_payload, Mapping):
        return record
    data = detail_payload.get("data")
    if not isinstance(data, Mapping):
        # Allow passing the inner `data` dict directly as well.
        data = detail_payload if "opportunityNumber" in detail_payload or "synopsis" in detail_payload or "forecast" in detail_payload else None
    if not isinstance(data, Mapping):
        return record

    synopsis = data.get("synopsis") if isinstance(data.get("synopsis"), Mapping) else None
    forecast = data.get("forecast") if isinstance(data.get("forecast"), Mapping) else None
    detail_block = synopsis or forecast or {}

    raw_title = str(data.get("opportunityTitle") or "").strip()
    if raw_title:
        record.title = truncate_text(scrub_pii(strip_html(raw_title)), max_len=240)

    opp_num = str(data.get("opportunityNumber") or "").strip()
    if opp_num:
        record.opportunity_number = opp_num

    # Always prefer official topAgencyDetails / agencyDetails; NEVER extract synopsis.agencyName or contact* fields.
    top_agency_obj = (
        data.get("topAgencyDetails")
        if isinstance(data.get("topAgencyDetails"), Mapping)
        else detail_block.get("topAgencyDetails")
    )
    sub_agency_obj = (
        data.get("agencyDetails")
        if isinstance(data.get("agencyDetails"), Mapping)
        else detail_block.get("agencyDetails")
    )
    top_agency_name = (
        _sanitize_official_agency_name(top_agency_obj.get("agencyName"))
        if isinstance(top_agency_obj, Mapping)
        else ""
    )
    sub_agency_name = (
        _sanitize_official_agency_name(sub_agency_obj.get("agencyName"))
        if isinstance(sub_agency_obj, Mapping)
        else ""
    )
    if top_agency_name:
        record.agency_name = top_agency_name
    elif sub_agency_name:
        record.agency_name = sub_agency_name
    if sub_agency_name:
        record.sub_agency_name = sub_agency_name

    owning_code = str(
        data.get("owningAgencyCode") or detail_block.get("agencyCode") or ""
    ).strip()
    if owning_code:
        record.agency_code = owning_code

    raw_desc = str(
        detail_block.get("synopsisDesc")
        or detail_block.get("forecastDesc")
        or ""
    )
    clean_desc = scrub_pii(strip_html(raw_desc))
    if clean_desc:
        record.summary = truncate_text(clean_desc, max_len=480)

    floor_val = _safe_usd_amount(detail_block.get("awardFloor"))
    ceiling_val = _safe_usd_amount(detail_block.get("awardCeiling"))
    est_total = _safe_usd_amount(detail_block.get("estimatedFunding"))
    if floor_val is not None:
        record.award_floor_usd = floor_val
    if ceiling_val is not None:
        record.award_ceiling_usd = ceiling_val
    if est_total is not None:
        record.estimated_total_funding_usd = est_total

    num_awards = _safe_positive_int(detail_block.get("numberOfAwards"))
    if num_awards is not None:
        record.expected_awards_count = num_awards

    cost_share_raw = str(detail_block.get("costSharing") or "").strip().lower()
    if cost_share_raw in ("true", "yes", "y", "1"):
        record.cost_sharing_required = True
    elif cost_share_raw in ("false", "no", "n", "0"):
        record.cost_sharing_required = False

    # Dates
    post_dt = parse_date_utc(detail_block.get("postingDate"))
    if post_dt is not None:
        record.open_date = format_utc_iso(post_dt)
    close_dt = parse_date_utc(
        detail_block.get("responseDate")
        or detail_block.get("estApplicationResponseDate")
        or detail_block.get("estSynopsisPostingDate"),
        end_of_day_if_date_only=True,
    )
    if close_dt is not None:
        record.close_date = format_utc_iso(close_dt)

    # CFDA numbers + titles
    cfda_objs = data.get("cfdas")
    if isinstance(cfda_objs, list) and cfda_objs:
        cfdas: List[str] = []
        seen_cfda = set()
        for entry in cfda_objs:
            if not isinstance(entry, Mapping):
                continue
            num = str(entry.get("cfdaNumber") or "").strip()
            prog = scrub_pii(str(entry.get("programTitle") or "").strip())
            label = f"{num} ({prog})" if num and prog else (num or prog)
            if label and label.lower() not in seen_cfda:
                seen_cfda.add(label.lower())
                cfdas.append(label)
        if cfdas:
            record.cfda_numbers = cfdas[:8]

    # Applicant eligibility
    app_types = detail_block.get("applicantTypes")
    if isinstance(app_types, list) and app_types:
        elig_codes: List[str] = []
        elig_labels: List[str] = []
        seen_codes = set()
        for entry in app_types:
            if not isinstance(entry, Mapping):
                continue
            cid = str(entry.get("id") or "").strip()
            desc = scrub_pii(str(entry.get("description") or "").strip())
            if cid and cid not in seen_codes:
                seen_codes.add(cid)
                elig_codes.append(cid)
            if desc and desc not in elig_labels:
                elig_labels.append(desc)
        record.eligibility_codes = elig_codes
        record.eligibility_categories = elig_labels

    # Funding categories & instruments
    cats = detail_block.get("fundingActivityCategories")
    if isinstance(cats, list):
        record.funding_categories = [
            scrub_pii(str(c.get("description") or c.get("id") or "").strip())
            for c in cats
            if isinstance(c, Mapping) and (c.get("description") or c.get("id"))
        ]

    instrs = detail_block.get("fundingInstruments")
    if isinstance(instrs, list):
        record.funding_instruments = [
            scrub_pii(str(i.get("description") or i.get("id") or "").strip())
            for i in instrs
            if isinstance(i, Mapping) and (i.get("description") or i.get("id"))
        ]

    elig_desc_clean = scrub_pii(strip_html(str(detail_block.get("applicantEligibilityDesc") or "")))
    record._search_corpus = " ".join(
        part
        for part in (
            record.title,
            clean_desc,
            elig_desc_clean,
            record.agency_code,
            record.agency_name,
            record.sub_agency_name,
            " ".join(record.cfda_numbers),
            " ".join(record.funding_categories),
            " ".join(record.eligibility_categories),
        )
        if part
    )
    record.details_enriched = True
    return record


def parse_usaspending_award(item: Mapping[str, Any]) -> Optional[FundingRecord]:
    """Parse a single USASpending spending_by_award record into a Zero-PII FundingRecord."""
    if not isinstance(item, Mapping):
        return None
    award_id = str(item.get("Award ID") or "").strip()
    gen_id = str(item.get("generated_internal_id") or "").strip()
    rec_id = gen_id or award_id
    if not rec_id:
        return None

    desc = scrub_pii(strip_html(str(item.get("Description") or "")))
    award_type = str(item.get("Award Type") or "Federal Grant").strip()
    recipient = sanitize_recipient_organization(item.get("Recipient Name"))
    agency_name = _sanitize_official_agency_name(
        item.get("Awarding Agency"), fallback="Federal Awarding Agency"
    )
    sub_agency = _sanitize_official_agency_name(
        item.get("Awarding Sub Agency"), fallback=agency_name
    )

    title_base = desc[:140].strip() if desc else f"{award_type} {award_id or rec_id}"
    if len(desc) > 140:
        title_base = title_base.rstrip(" .,:;") + "..."
    title = f"[{recipient}] {title_base}" if recipient else title_base

    amount = _safe_usd_amount(item.get("Award Amount"))
    start_dt = parse_date_utc(item.get("Start Date"))
    end_dt = parse_date_utc(item.get("End Date"), end_of_day_if_date_only=True)
    cfda = str(item.get("CFDA Number") or "").strip()

    official_url = (
        f"{USASPENDING_AWARD_PORTAL_PREFIX}{urllib.parse.quote(gen_id, safe='')}"
        if gen_id
        else "https://www.usaspending.gov/search"
    )

    agency_code = str(item.get("agency_slug") or agency_name).strip()
    summary = truncate_text(
        desc or f"Awarded {award_type} to {recipient} by {sub_agency}.",
        max_len=480,
    )

    search_corpus = " ".join(
        part
        for part in (
            title,
            desc,
            recipient,
            agency_name,
            sub_agency,
            award_type,
            cfda,
        )
        if part
    )

    return FundingRecord(
        source="usaspending",
        source_name=SOURCE_LABELS["usaspending"],
        record_type="grant_award_benchmark",
        opportunity_id=rec_id,
        opportunity_number=award_id or rec_id,
        title=truncate_text(title, max_len=240),
        summary=summary,
        agency_code=agency_code,
        agency_name=agency_name,
        sub_agency_name=sub_agency,
        opp_status="awarded_benchmark",
        doc_type=award_type.lower(),
        recipient_organization=recipient,
        cfda_numbers=[cfda] if cfda else [],
        funding_instruments=[award_type] if award_type else [],
        award_floor_usd=amount,
        award_ceiling_usd=amount,
        estimated_total_funding_usd=amount,
        open_date=format_utc_iso(start_dt),
        close_date=format_utc_iso(end_dt),
        official_url=official_url,
        details_enriched=True,
        _search_corpus=search_corpus,
    )


def _matches_agency_filter(record: FundingRecord, agencies: Sequence[str]) -> bool:
    if not agencies:
        return True
    haystack = " ".join(
        [record.agency_code, record.agency_name, record.sub_agency_name]
    ).lower()
    for raw in agencies:
        token = raw.strip().lower()
        if not token:
            continue
        if token in haystack:
            return True
        upper = token.upper()
        for code in AGENCY_TO_GRANTS_GOV_CODES.get(upper, ()):
            if code.lower() in haystack:
                return True
        spec = AGENCY_TO_USASPENDING_SPEC.get(upper)
        if spec and spec[1].lower() in haystack:
            return True
    return False


def _matches_eligibility_filter(
    record: FundingRecord,
    resolved_codes: Sequence[str],
) -> bool:
    if not resolved_codes or record.record_type != "grant_opportunity":
        return True
    if not record.eligibility_codes:
        # Unenriched search2 hits do not carry applicantTypes; keep unless detail-enriched.
        return not record.details_enriched
    rec_codes = set(record.eligibility_codes)
    if "99" in rec_codes:
        return True
    return any(code in rec_codes for code in resolved_codes)


def match_and_filter_record(
    record: FundingRecord,
    config: RadarConfig,
    now: datetime,
) -> Tuple[bool, List[str]]:
    """Apply status, deadline, agency, eligibility, award-amount, and keyword filters."""
    if record.record_type == "grant_opportunity":
        if config.opp_statuses and record.opp_status not in config.opp_statuses:
            return False, []
        if config.only_open:
            if record.opp_status in _CLOSED_OPP_STATUSES:
                return False, []
            if record.close_date:
                close_dt = parse_date_utc(record.close_date)
                if close_dt is not None and close_dt < now:
                    return False, []
        if config.max_days_until_deadline > 0 and record.close_date:
            close_dt = parse_date_utc(record.close_date)
            if close_dt is not None:
                days_left = (close_dt - now).total_seconds() / 86400.0
                if days_left < 0 or days_left > config.max_days_until_deadline:
                    return False, []

    if not _matches_agency_filter(record, config.agencies):
        return False, []

    if not _matches_eligibility_filter(record, config.resolved_eligibility_codes):
        return False, []

    # Award floor/ceiling bounds (when disclosed)
    if config.min_award_floor > 0.0:
        effective_ceiling = (
            record.award_ceiling_usd
            if record.award_ceiling_usd is not None
            else record.award_floor_usd
        )
        if effective_ceiling is not None and effective_ceiling < config.min_award_floor:
            return False, []
        if effective_ceiling is None and record.record_type == "grant_award_benchmark":
            return False, []

    if config.max_award_ceiling > 0.0:
        effective_floor = (
            record.award_floor_usd
            if record.award_floor_usd is not None
            else record.award_ceiling_usd
        )
        if effective_floor is not None and effective_floor > config.max_award_ceiling:
            return False, []

    terms = config.search_terms
    if not terms:
        return True, []

    searchable = " ".join(
        [
            record._search_corpus,
            record.title,
            record.summary,
            record.agency_code,
            record.agency_name,
            record.sub_agency_name,
            record.opportunity_number,
            " ".join(record.cfda_numbers),
            " ".join(record.funding_categories),
            " ".join(record.eligibility_categories),
        ]
    ).lower()

    matched = [term for term in terms if term.lower() in searchable]
    if not matched:
        return False, []
    return True, matched


def _is_candidate_for_detail_enrichment(
    record: FundingRecord,
    config: RadarConfig,
    now: datetime,
) -> bool:
    """Avoid spending fetchOpportunity calls on notices already excluded by status/deadline."""
    if config.opp_statuses and record.opp_status not in config.opp_statuses:
        return False
    if config.only_open:
        if record.opp_status in _CLOSED_OPP_STATUSES:
            return False
        if record.close_date:
            close_dt = parse_date_utc(record.close_date)
            if close_dt is not None and close_dt < now:
                return False
    return True


def fetch_grants_gov_pages(
    config: RadarConfig,
    now: datetime,
    post_json: Callable[[str, Mapping[str, Any]], Any],
    can_afford_page: Optional[Callable[[], bool]] = None,
    on_page_fetched: Optional[Callable[[], None]] = None,
    can_afford_detail: Optional[Callable[[], bool]] = None,
    on_detail_fetched: Optional[Callable[[], None]] = None,
    rows_per_page: int = 25,
) -> Tuple[List[FundingRecord], int, int, int, bool]:
    """Search Grants.gov search2 and optionally enrich top candidates via fetchOpportunity."""
    records: List[FundingRecord] = []
    pages_fetched = 0
    details_enriched = 0
    raw_scanned = 0
    budget_stopped = False

    for page_idx in range(config.max_pages_per_source):
        if can_afford_page is not None and not can_afford_page():
            budget_stopped = True
            break
        payload = build_grants_gov_search_payload(
            config, page_index=page_idx, rows_per_page=rows_per_page
        )
        resp = post_json(GRANTS_GOV_SEARCH_URL, payload)
        pages_fetched += 1
        if on_page_fetched is not None:
            on_page_fetched()

        if not isinstance(resp, Mapping):
            break
        data = resp.get("data")
        if not isinstance(data, Mapping):
            break
        hits = data.get("oppHits")
        if not isinstance(hits, list) or not hits:
            break

        raw_scanned += len(hits)
        for hit in hits:
            parsed = parse_grants_gov_search_hit(hit)
            if parsed is not None:
                records.append(parsed)

        hit_count = int(data.get("hitCount") or 0)
        if len(records) >= hit_count or len(hits) < rows_per_page:
            break

    if config.enrich_opportunity_details and config.max_detail_fetches > 0:
        enrich_candidates = [
            rec for rec in records if _is_candidate_for_detail_enrichment(rec, config, now)
        ]
        for rec in enrich_candidates[: config.max_detail_fetches]:
            if can_afford_detail is not None and not can_afford_detail():
                budget_stopped = True
                break
            opp_arg: Any = int(rec.opportunity_id) if rec.opportunity_id.isdigit() else rec.opportunity_id
            detail_resp = post_json(GRANTS_GOV_FETCH_URL, {"opportunityId": opp_arg})
            details_enriched += 1
            if on_detail_fetched is not None:
                on_detail_fetched()
            if isinstance(detail_resp, Mapping):
                merge_grants_gov_detail(rec, detail_resp)

    return records, pages_fetched, details_enriched, raw_scanned, budget_stopped


def fetch_usaspending_pages(
    config: RadarConfig,
    now: datetime,
    post_json: Callable[[str, Mapping[str, Any]], Any],
    can_afford_page: Optional[Callable[[], bool]] = None,
    on_page_fetched: Optional[Callable[[], None]] = None,
    rows_per_page: int = 25,
) -> Tuple[List[FundingRecord], int, int, bool]:
    """Fetch federal grant benchmark awards from USASpending spending_by_award API."""
    records: List[FundingRecord] = []
    pages_fetched = 0
    raw_scanned = 0
    budget_stopped = False

    for page_idx in range(config.max_pages_per_source):
        if can_afford_page is not None and not can_afford_page():
            budget_stopped = True
            break
        payload = build_usaspending_search_payload(
            config, now=now, page_index=page_idx, rows_per_page=rows_per_page
        )
        resp = post_json(USASPENDING_AWARD_SEARCH_URL, payload)
        pages_fetched += 1
        if on_page_fetched is not None:
            on_page_fetched()

        if not isinstance(resp, Mapping):
            break
        results = resp.get("results")
        if not isinstance(results, list) or not results:
            break

        raw_scanned += len(results)
        for item in results:
            parsed = parse_usaspending_award(item)
            if parsed is not None:
                records.append(parsed)

        if len(results) < rows_per_page:
            break

    return records, pages_fetched, raw_scanned, budget_stopped


def get_supported_sources_catalog() -> Dict[str, Any]:
    """Return static metadata about Grants.gov + USASpending APIs, agency/eligibility codes, and ecosystem CTA."""
    return {
        "sources": [
            {
                "source_id": "grants_gov",
                "name": SOURCE_LABELS["grants_gov"],
                "endpoints": [GRANTS_GOV_SEARCH_URL, GRANTS_GOV_FETCH_URL],
                "protocol": "HTTPS POST JSON",
                "auth_required": False,
                "coverage": "Live posted and forecasted US federal grants, cooperative agreements, and SBIR/STTR research solicitations across NIH, NSF, DOE, DOD, NASA, EPA, and all federal agencies.",
                "license": "US Government Public Domain Open Data",
            },
            {
                "source_id": "usaspending",
                "name": SOURCE_LABELS["usaspending"],
                "endpoints": [USASPENDING_AWARD_SEARCH_URL],
                "protocol": "HTTPS POST JSON",
                "auth_required": False,
                "coverage": "US federal grant & cooperative agreement award benchmarks (types 02-05) with obligated amounts, CFDA numbers, and institutional recipients.",
                "license": "USASpending.gov Open Data (DATA Act)",
            },
        ],
        "supported_agency_shortcuts": sorted(AGENCY_TO_GRANTS_GOV_CODES.keys()),
        "supported_eligibility_codes": ELIGIBILITY_CODE_LABELS,
        "compliance": {
            "zero_pii": (
                "Excludes agencyContactName, agencyContactEmail, agencyContactPhone, agencyPhone, agencyAddressDesc, "
                "and Grants.gov grantor personal-name leaks; redacts individual recipient names, emails, phones, and contact attributions."
            ),
            "ssrf_protection": (
                "Allowlisted HTTPS-only hosts (api.grants.gov, api.usaspending.gov), port 443 enforcement, "
                "public-IP DNS verification, redirect validation, and 10 MiB bounded response decompression."
            ),
        },
        "ecosystem": {
            "publisher": "DevPulse Labs",
            "apify_store": "https://apify.com/devpulse_labs",
            "starter_kit": {
                "name": "MCP Production Starter Kit ($29/$49)",
                "url": "https://havsoul.gumroad.com/l/mcp-production-starter-kit",
                "description": (
                    "5 production-ready Python & TypeScript MCP server templates with SSRF DNS/redirect defense, "
                    "token-bucket rate limiting, prompt-injection sanitization, and micro-USD budget circuit breakers."
                ),
            },
        },
    }
