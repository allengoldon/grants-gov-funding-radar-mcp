# US Grants.gov & USASpending Federal Funding Radar MCP

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-allengoldon-grants-gov-funding-radar-mcp-615ecae1/badge.svg)](https://www.tensorblock.co/mcp/servers/github-allengoldon-grants-gov-funding-radar-mcp-615ecae1)

Monitor live US federal R&D grant solicitations, SBIR/STTR opportunities, and historical federal grant award benchmarks via the official **Grants.gov** (`api.grants.gov/v1/api/search2`, `api.grants.gov/v1/api/fetchOpportunity`) and **USASpending.gov** (`api.usaspending.gov/api/v2/search/spending_by_award/`) JSON APIs from a single Apify Actor, standalone CLI, or **Model Context Protocol (MCP)** stdio server.

> **Run 24×7 Hosted or Upgrade Your Workflow:**
> - **Run Hosted on Apify Store / Cloud MCP:** [Apify Store (`devpulse_labs/grants-gov-funding-radar-mcp`)](https://apify.com/devpulse_labs/grants-gov-funding-radar-mcp) · [One-Click Hosted MCP (`mcp.apify.com`)](https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp) · [GitHub Source](https://github.com/allengoldon/grants-gov-funding-radar-mcp)
> - **Build Your Own Hardened Public-Sector & Grant MCP Servers?** → [**MCP Production Starter Kit ($29 Solo / $49 Team)**](https://havsoul.gumroad.com/l/mcp-production-starter-kit)
> - **Get All 10+ Engineering, GEO, DevSecOps & MCP Kits (Save 60%+):** → [**DevPulse All-Access Bundle ($99 Solo / $149 Team)**](https://havsoul.gumroad.com/l/devpulse-all-access-bundle)
> - **Enforce Automated GitHub CI/CD PR Blocking Gates:** → [**DevPulse AI-Ready PR Gate (GitHub Marketplace)**](https://github.com/marketplace/actions/devpulse-ai-ready-pr-gate)

Built for university research offices, nonprofit grant writers, biomedical & clean-energy startups, and AI proposal-research agents that need structured eligibility filtering, award floor/ceiling bounds, 0–100 deadline urgency & match scoring, and Zero-PII intelligence briefs without scraping or API keys.

---

## Live Sample Output (Real Engine JSON + `GRANTS_FUNDING_BRIEF.md`)

Running `grants-gov-funding-radar-mcp` ranks live Grants.gov solicitations and USASpending award benchmarks by deadline urgency and relevance match:

```json
{
  "source": "grants_gov",
  "opportunity_id": "354912",
  "opportunity_number": "NSF-26-518",
  "title": "Trustworthy AI Agents and Scientific Software Infrastructure",
  "agency_code": "NSF",
  "opp_status": "posted",
  "award_floor_usd": 250000.0,
  "award_ceiling_usd": 1200000.0,
  "close_date": "2027-01-05",
  "days_until_deadline": 18,
  "urgency_tier": "high",
  "deadline_urgency_score": 84.0,
  "relevance_match_score": 95.0,
  "priority_score": 89.5,
  "official_url": "https://www.grants.gov/search-results-detail/354912"
}
```

Sample `GRANTS_FUNDING_BRIEF.md` Opportunity Table:

| # | Priority | Urgency (0-100) | Match (0-100) | Source | Agency | Award Range | Deadline (UTC) | Title |
| ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |
| 1 | 89.5 | 84.0 (`high`) | 95.0 | `grants_gov` | NSF | $250K–$1.2M | 2027-01-05 (18d) | [Trustworthy AI Agents and Scientific Software Infrastructure](https://www.grants.gov/search-results-detail/354912) |

---

## Key Capabilities

- **100% Official US Government JSON APIs (Zero API Keys, Zero Scraping):**
  - **Grants.gov Search & Opportunity Detail API:** `https://api.grants.gov/v1/api/search2` and `https://api.grants.gov/v1/api/fetchOpportunity` for live `posted` and `forecasted` federal funding solicitations.
  - **USASpending.gov Awards API v2:** `https://api.usaspending.gov/api/v2/search/spending_by_award/` for historical federal grant & cooperative agreement benchmarks (`award_type_codes`: `02`, `03`, `04`, `05`).
- **Agency & Eligibility Intelligence:** Supports top federal research agency shortcuts (`NIH`, `NSF`, `DOE`, `DOD`, `NASA`, `EPA`, `HHS`, `USDA`, `DOC`, `DHS`) and applicant eligibility normalization (`university`, `nonprofit`, `small_business`, `for_profit`, `state_local`, `tribal`, plus Grants.gov 2-digit codes).
- **Dual 0–100 Scoring Engine:** Computes `deadline_urgency_score` (`0–100`, tiered as `critical` ≤7d, `high` ≤21d, `medium` ≤45d, `low` ≤90d, `long_horizon`, `rolling`, or `benchmark_award`), `relevance_match_score` (`0–100`), and combined `priority_score`.
- **Executive Markdown Brief (`GRANTS_FUNDING_BRIEF.md`):** Generates a ranked intelligence brief alongside the structured Apify Dataset and `OUTPUT` JSON report.
- **Zero-PII Compliance by Design:** Explicitly drops `agencyContactName`, `agencyContactEmail`, `agencyContactPhone`, `agencyPhone`, and `agencyAddressDesc`; avoids Grants.gov grantor personal-name fields in `synopsis.agencyName` in favor of official `topAgencyDetails`/`agencyDetails`; and redacts individual recipient names, emails, phone numbers, and contact attributions.
- **SSRF-Hardened Networking:** Enforces allowlisted HTTPS port 443 (`api.grants.gov`, `api.usaspending.gov`), blocks private/loopback/CGNAT/link-local/IMDS IPs and obfuscated IP literals, validates every HTTP redirect hop, and enforces bounded response decompression (`10 MiB`).
- **Exact Micro-USD PPE Ledger:** Supports Apify Pay-Per-Event (PPE) billing with `math.isfinite()` protection for Unlimited platform runs and graceful soft-stopping under finite budget caps.

---

## Pay-Per-Event (PPE) Pricing

| Event Name | Description | Unit Price (USD) |
| --- | --- | ---: |
| `apify-actor-start` | Charged once when a Funding Radar run initializes | `$0.005` |
| `funding-source-query` | Charged per Grants.gov `search2` or USASpending API page queried | `$0.010` |
| `opportunity-detail-enriched` | Charged per Grants.gov `fetchOpportunity` detail payload retrieved | `$0.004` |
| `funding-record-emitted` | Charged per deduplicated, scored, Zero-PII funding record emitted | `$0.003` |

Example run (1 Grants.gov search + 1 USASpending search + 10 detail enrichments + 15 emitted records): `$0.005 + 2 × $0.010 + 10 × $0.004 + 15 × $0.003 = $0.110`.

---

## Input Configuration

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `query` | string | `"artificial intelligence"` | Primary research/funding search query. |
| `keywords` | stringList | `["artificial intelligence", "clean energy", "biomedical"]` | Optional additional OR-matched keywords. |
| `sources` | stringList | `["grants_gov", "usaspending"]` | Official APIs to query (`grants_gov`, `usaspending`). |
| `agencies` | stringList | `[]` | Optional federal agencies (`NIH`, `NSF`, `DOE`, `DOD`, `NASA`, `EPA`, etc.). |
| `eligibilities` | stringList | `[]` | Optional applicant eligibility categories (`university`, `nonprofit`, `small_business`, `for_profit`, `state_local`, `tribal`). |
| `oppStatuses` | stringList | `["posted", "forecasted"]` | Grants.gov lifecycle statuses (`posted`, `forecasted`, `closed`, `archived`). |
| `minAwardFloor` | integer | `0` | Minimum award floor or benchmark award amount in USD (`0` disables). |
| `maxAwardCeiling` | integer | `0` | Maximum award ceiling in USD (`0` disables upper bound). |
| `maxDaysUntilDeadline` | integer | `0` | Deadline countdown cap in days (`0` disables cap). |
| `onlyOpen` | boolean | `true` | Excludes closed/archived Grants.gov notices and expired deadlines. |
| `enrichOpportunityDetails` | boolean | `true` | Retrieves Grants.gov `fetchOpportunity` floor/ceiling & eligibility details. |
| `maxDetailFetches` | integer | `15` | Maximum `fetchOpportunity` calls per run (`0`–`50`). |
| `maxPagesPerSource` | integer | `2` | Maximum paginated API calls per source (`1`–`10`). |
| `usaspendingLookbackDays` | integer | `365` | Lookback window in days for USASpending grant benchmarks (`7`–`1825`). |
| `maxOutputItems` | integer | `20` | Maximum ranked funding records emitted (`1`–`200`). |
| `maxBudgetCents` | integer | `0` | Optional soft budget cap in USD cents (`0` inherits Apify limits). |

---

## Output Artifacts

1. **Dataset (`items`):** Ranked, deduplicated Zero-PII funding records with `priority_score`, `deadline_urgency_score`, `relevance_match_score`, `urgency_tier`, `agency_code`, `agency_name`, `award_floor_usd`, `award_ceiling_usd`, `eligibility_categories`, `cfda_numbers`, `close_date`, `days_until_deadline`, and `official_url`.
2. **Key-Value Store `OUTPUT`:** Full JSON execution report with per-source telemetry, enrichment counts, deduplication metrics, PPE billing breakdown, and ranked records.
3. **Key-Value Store `GRANTS_FUNDING_BRIEF.md`:** Structured Markdown intelligence brief with urgency matrix and top-10 funding action cards.

---

## Local CLI Usage

No third-party dependencies are required for local CLI or MCP mode (Python 3.9+ standard library only).

```bash
# Search NIH & NSF AI/biomedical grants + USASpending benchmarks (JSON output)
python3 -B -m src.main --query "artificial intelligence" --agencies "NIH,NSF" --eligibilities "university,nonprofit" --max-output-items 10

# Emit GRANTS_FUNDING_BRIEF.md and JSON report
python3 -B -m src.main \
  --query "clean energy" \
  --keywords "battery,grid,hydrogen" \
  --agencies "DOE,NSF" \
  --min-award-floor 100000 \
  --format markdown \
  --output-json ./out/grants.json \
  --output-md ./out/GRANTS_FUNDING_BRIEF.md
```

---

## MCP Server Integration (JSON-RPC 2.0 over stdio)

Start the MCP server directly:

```bash
python3 -B -m src.main --mcp
```

Example MCP client configuration (Claude Desktop / Cursor / Windsurf):

```json
{
  "mcpServers": {
    "grants-gov-funding-radar": {
      "command": "python3",
      "args": ["-B", "-m", "src.main", "--mcp"],
      "cwd": "/path/to/grants-gov-funding-radar-mcp"
    }
  }
}
```

### Exposed MCP Tools

- `search_federal_grants`: Queries Grants.gov (`search2` + `fetchOpportunity`) and USASpending (`spending_by_award`) with agency/eligibility filtering, Zero-PII scrubbing, and 0–100 urgency/match scoring.
- `fetch_grant_opportunity_details`: Retrieves and scores full Zero-PII details for a specific Grants.gov `opportunity_id`.
- `get_grants_funding_brief`: Generates the `GRANTS_FUNDING_BRIEF.md` executive Markdown brief.
- `list_funding_sources`: Returns official endpoints, agency/eligibility codes, Zero-PII/SSRF compliance policy, and DevPulse Labs ecosystem links.

### Exposed MCP Resources

- `grants-radar://sources`: JSON catalog of supported Grants.gov & USASpending APIs and compliance policies.
- `grants-radar://pricing`: JSON Pay-Per-Event pricing schedule.

---

## Testing

```bash
python3 -B -m unittest discover -s tests -p "test_*.py" -v
```

---

## Upgrade to Production Automation, White-Label Packs & 24×7 Hosted MCP

- **Vertical Toolkit:** [**MCP Production Starter Kit ($29 Solo / $49 Team)**](https://havsoul.gumroad.com/l/mcp-production-starter-kit) — 5 Python stdlib & TypeScript MCP server templates (`stdio` + Streamable HTTP) with DNS-pinned SSRF defense, Zero-PII scrubbing, and PPE budget circuit breakers.
- **Full 10-in-1 Engineering, FinOps, GEO & DevSecOps Suite (Save 60%+):** Unlock the [**DevPulse All-Access Bundle ($99 Solo / $149 Team)**](https://havsoul.gumroad.com/l/devpulse-all-access-bundle).
- **Automated GitHub CI/CD PR Blocking Gate:** Enforce OpenAPI diffs, security headers, `llms.txt`, and SSRF checks on every PR with [**DevPulse AI-Ready PR Gate (GitHub Marketplace)**](https://github.com/marketplace/actions/devpulse-ai-ready-pr-gate).
- **24×7 Hosted Cloud MCP & Apify Store:** Run zero-config scheduled jobs on [Apify Store (`devpulse_labs/grants-gov-funding-radar-mcp`)](https://apify.com/devpulse_labs/grants-gov-funding-radar-mcp) or wire Claude Desktop, Cursor, and Windsurf directly to [`https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp`](https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp) · [GitHub Source](https://github.com/allengoldon/grants-gov-funding-radar-mcp).
