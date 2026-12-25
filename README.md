# US Grants.gov & USASpending Federal Funding Radar MCP

**Monitor live US federal R&D grants, SBIR/STTR solicitations, and historical award benchmarks across official Grants.gov (`search2` + `fetchOpportunity`) and USASpending.gov JSON APIs with `0–100` deadline urgency & match scoring — zero scraping, zero API keys.**

| ☁️ Try Hosted Cloud MCP (24×7) | ⚡ Run Zero-Install via `uvx` | 📄 White-Label Preview & Starter Kit |
| --- | --- | --- |
| [**Launch on Apify Cloud MCP →**](https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp)<br>[Apify Store (`devpulse_labs`)](https://apify.com/devpulse_labs/grants-gov-funding-radar-mcp) | [**Copy `.vscode/mcp.json` & `uvx` →**](#quick-start-zero-install-uvx--ide-mcp-setup)<br>[GitHub Source](https://github.com/allengoldon/grants-gov-funding-radar-mcp) | [**Preview White-Label RegTech PDF (`Cmd/Ctrl+P`) →**](https://allengoldon.github.io/previews/us-regulatory-sec-federal-register-dossier.html)<br>[**Buy MCP Starter Kit ($29/$49)**](https://havsoul.gumroad.com/l/mcp-production-starter-kit) · [**All-Access ($99/$149)**](https://havsoul.gumroad.com/l/devpulse-all-access-bundle) |

> **Free Browser Sandboxes, Playbook & CI Gate:** [**Free MCP Client Sandbox Tester**](https://allengoldon.github.io/mcp-client-sandbox-tester/) · [**Free MCP Config Studio**](https://allengoldon.github.io/mcp-config-studio/) · [**MCP Server SSRF & DNS-Pinning Production Guide**](https://allengoldon.github.io/guides/mcp-server-ssrf-dns-pinning-production-guide.html) · [**DevPulse AI-Ready PR Gate (GitHub Marketplace)**](https://github.com/marketplace/actions/devpulse-ai-ready-pr-gate)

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

## Quick Start: Zero-Install `uvx` & IDE MCP Setup

No third-party dependencies required for local CLI or MCP mode (Python 3.9+ standard library only).

### 1. Run Immediately via `uvx` (Zero Clone)

```bash
# Search NIH & NSF AI/biomedical grants + USASpending benchmarks via uvx
uvx --from git+https://github.com/allengoldon/grants-gov-funding-radar-mcp \
  grants-gov-funding-radar-mcp \
  --query "artificial intelligence" \
  --agencies "NIH,NSF" \
  --eligibilities "university,nonprofit" \
  --format markdown

# Local CLI run exporting JSON + GRANTS_FUNDING_BRIEF.md
python3 -B -m src.main \
  --query "clean energy" \
  --keywords "battery,grid,hydrogen" \
  --agencies "DOE,NSF" \
  --min-award-floor 100000 \
  --format markdown \
  --output-json ./out/grants.json \
  --output-md ./out/GRANTS_FUNDING_BRIEF.md
```

### 2. VS Code (`.vscode/mcp.json`)

```json
{
  "servers": {
    "grants-gov-funding-radar": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/allengoldon/grants-gov-funding-radar-mcp",
        "grants-gov-funding-radar-mcp",
        "--mcp"
      ]
    }
  }
}
```

### 3. Claude Desktop / Cursor / Windsurf (`mcp.json`)

```json
{
  "mcpServers": {
    "grants-gov-funding-radar": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/allengoldon/grants-gov-funding-radar-mcp",
        "grants-gov-funding-radar-mcp",
        "--mcp"
      ]
    }
  }
}
```

### 4. Hosted Cloud MCP (24×7 Zero-Maintenance)

- **One-Click Cloud MCP:** [`https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp`](https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp)
- **Apify Store Actor:** [`https://apify.com/devpulse_labs/grants-gov-funding-radar-mcp`](https://apify.com/devpulse_labs/grants-gov-funding-radar-mcp)

---

## Free CLI/MCP vs. Commercial Production Kits ($29–$49 / $99–$149 Bundle)

| Capability | Free Open-Source CLI & MCP (MIT) | [MCP Production Starter Kit ($29 Starter / $49 Pro)](https://havsoul.gumroad.com/l/mcp-production-starter-kit) | [DevPulse All-Access Bundle ($99 Solo / $149 Team)](https://havsoul.gumroad.com/l/devpulse-all-access-bundle) |
| --- | :---: | :---: | :---: |
| Live Grants.gov + USASpending solicitation & award benchmark JSON + MD | ✅ | ✅ | ✅ |
| `uvx` Stdio MCP Server + Apify Cloud MCP integration | ✅ | ✅ | ✅ |
| **5 Hardened Python & TypeScript MCP Server Templates (DNS-Pinned SSRF + PPE Guards)** | — | ✅ | ✅ |
| **White-label Print/PDF Compliance Dossiers & Federal Regulatory Kits** ([Live Preview](https://allengoldon.github.io/previews/us-regulatory-sec-federal-register-dossier.html)) | — | — | ✅ |
| **All 10+ RegTech, DevSecOps, AI FinOps, GEO/SEO & MCP Starter Kits (Save 60%+)** | — | — | ✅ |
| **Pricing Model** | Free (MIT) / Pay-Per-Event on Apify | **One-time purchase (Commercial source license)** | **One-time purchase (All future v1.x updates)** |

---

## Key Capabilities

- **100% Official US Government JSON APIs (Zero API Keys, Zero Scraping):**
  - **Grants.gov Search & Opportunity Detail API:** `https://api.grants.gov/v1/api/search2` and `https://api.grants.gov/v1/api/fetchOpportunity` for live `posted` and `forecasted` solicitations.
  - **USASpending.gov Awards API v2:** `https://api.usaspending.gov/api/v2/search/spending_by_award/` for historical grant & cooperative agreement benchmarks.
- **Agency, Eligibility & Dual 0–100 Scoring:** Supports agency shortcuts (`NIH`, `NSF`, `DOE`, `DOD`, `NASA`, `EPA`, `HHS`, `USDA`), applicant categories (`university`, `nonprofit`, `small_business`, `for_profit`, `state_local`, `tribal`), `deadline_urgency_score` (`critical` ≤7d, `high` ≤21d), and `relevance_match_score`.
- **Zero-PII & SSRF Hardening:** Drops `agencyContactName`/`Email`/`Phone` and personal recipient fields; restricts HTTPS port `443` strictly to `api.grants.gov` and `api.usaspending.gov` with `10 MiB` bounded decompression.

---

## Pay-Per-Event (PPE) Pricing & Input Configuration

| Event Name | Description | Unit Price (USD) |
| --- | --- | ---: |
| `apify-actor-start` | Charged once when a Funding Radar run initializes | `$0.005` |
| `funding-source-query` | Charged per Grants.gov `search2` or USASpending API page queried | `$0.010` |
| `opportunity-detail-enriched` | Charged per Grants.gov `fetchOpportunity` detail payload retrieved | `$0.004` |
| `funding-record-emitted` | Charged per deduplicated, scored, Zero-PII funding record emitted | `$0.003` |

Example run (2 searches + 10 detail enrichments + 15 records): `$0.005 + 2 × $0.010 + 10 × $0.004 + 15 × $0.003 = $0.110`.

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `query` / `keywords` | string / stringList | `"artificial intelligence"` / `["artificial intelligence","clean energy","biomedical"]` | Primary funding query and OR-matched keywords. |
| `sources` / `agencies` | stringList | `["grants_gov","usaspending"]` / `[]` | Official feeds and federal agencies (`NIH`, `NSF`, `DOE`). |
| `eligibilities` / `oppStatuses` | stringList | `[]` / `["posted","forecasted"]` | Applicant eligibility categories and lifecycle statuses. |
| `minAwardFloor` / `maxAwardCeiling` | integer | `0` / `0` | Award bounds in USD (`0` disables). |
| `onlyOpen` / `maxOutputItems` | boolean / integer | `true` / `20` | Open solicitations filter and max ranked records (`1–200`). |
| `maxBudgetCents` | integer | `0` | Optional soft budget cap in USD cents. |

### Exposed MCP Tools & Resources

- **Tools:** `search_federal_grants`, `fetch_grant_opportunity_details`, `get_grants_funding_brief`, `list_funding_sources`
- **Resources:** `grants-radar://sources`, `grants-radar://pricing`
- **Output Artifacts:** Apify Dataset (`items`), Key-Value Store `OUTPUT`, Key-Value Store `GRANTS_FUNDING_BRIEF.md`.

---

## Testing

```bash
python3 -B -m unittest discover -s tests -p "test_*.py" -v
```

---

## Upgrade to Production Automation, White-Label Packs & 24×7 Hosted MCP

- **Vertical Toolkit:** [**MCP Production Starter Kit ($29 Starter / $49 Pro)**](https://havsoul.gumroad.com/l/mcp-production-starter-kit) — 5 Python stdlib & TypeScript MCP server templates (`stdio` + Streamable HTTP) with DNS-pinned SSRF defense, Zero-PII scrubbing, and PPE budget circuit breakers ([**White-Label PDF Preview**](https://allengoldon.github.io/previews/us-regulatory-sec-federal-register-dossier.html) — `Cmd/Ctrl+P`).
- **Full 10-in-1 Engineering, FinOps, GEO & DevSecOps Suite (Save 60%+):** Unlock [**DevPulse All-Access Bundle ($99 Solo / $149 Team)**](https://havsoul.gumroad.com/l/devpulse-all-access-bundle).
- **Automated GitHub CI/CD PR Blocking Gate:** Install [**DevPulse AI-Ready PR Gate (GitHub Marketplace)**](https://github.com/marketplace/actions/devpulse-ai-ready-pr-gate) ([Source](https://github.com/allengoldon/devpulse-ai-ready-pr-gate)).
- **24×7 Hosted Cloud MCP & Apify Store:** Run zero-config scheduled jobs on [Apify Store (`devpulse_labs/grants-gov-funding-radar-mcp`)](https://apify.com/devpulse_labs/grants-gov-funding-radar-mcp) or wire Claude Desktop, Cursor, and Windsurf directly to [`https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp`](https://mcp.apify.com/?actors=devpulse_labs/grants-gov-funding-radar-mcp) · [GitHub Source](https://github.com/allengoldon/grants-gov-funding-radar-mcp).
