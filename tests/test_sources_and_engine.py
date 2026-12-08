"""Unit tests for Grants.gov & USASpending parsing, Zero-PII scrubbing, scoring, and engine."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.engine import RadarEngine, score_and_classify_record
from src.models import RadarConfig
from src.sources import (
    GRANTS_GOV_FETCH_URL,
    GRANTS_GOV_SEARCH_URL,
    USASPENDING_AWARD_SEARCH_URL,
    merge_grants_gov_detail,
    parse_grants_gov_search_hit,
    parse_usaspending_award,
    sanitize_recipient_organization,
    scrub_pii,
)

FIXED_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)


class _MockPostFetcher:
    def __init__(self) -> None:
        self.calls = []

    def post_json(self, url: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
        self.calls.append((url, dict(payload)))
        if url == GRANTS_GOV_SEARCH_URL:
            return {
                "errorcode": 0,
                "data": {
                    "hitCount": 3,
                    "oppHits": [
                        {
                            "id": "363001",
                            "number": "NIH-AI-26-001",
                            "title": "Clinical AI Diagnostics for Biomedical Research",
                            "agencyCode": "HHS-NIH11",
                            "agency": "National Institutes of Health",
                            "openDate": "11/15/2026",
                            "closeDate": "12/14/2026",
                            "oppStatus": "posted",
                            "docType": "synopsis",
                            "cfdaList": ["93.310"],
                        },
                        {
                            "id": "363002",
                            "number": "NSF-ENG-26-009",
                            "title": "Clean Energy Grid Optimization with AI",
                            "agencyCode": "NSF",
                            "agency": "U.S. National Science Foundation",
                            "openDate": "11/20/2026",
                            "closeDate": "01/20/2027",
                            "oppStatus": "posted",
                            "docType": "synopsis",
                            "cfdaList": ["47.041"],
                        },
                        {
                            "id": "363003",
                            "number": "NIH-OLD-25-001",
                            "title": "Expired AI Grant",
                            "agencyCode": "HHS-NIH11",
                            "agency": "National Institutes of Health",
                            "openDate": "01/01/2025",
                            "closeDate": "11/01/2026",
                            "oppStatus": "closed",
                            "docType": "synopsis",
                            "cfdaList": ["93.310"],
                        },
                    ],
                },
            }

        if url == GRANTS_GOV_FETCH_URL:
            opp_id = str(payload.get("opportunityId"))
            if opp_id == "363001":
                return {
                    "data": {
                        "id": 363001,
                        "opportunityNumber": "NIH-AI-26-001",
                        "opportunityTitle": "Clinical AI Diagnostics for Biomedical Research",
                        "owningAgencyCode": "HHS-NIH11",
                        "topAgencyDetails": {
                            "agencyName": "Department of Health and Human Services"
                        },
                        "agencyDetails": {
                            "agencyName": "National Institutes of Health"
                        },
                        "cfdas": [
                            {"cfdaNumber": "93.310", "programTitle": "Trans-NIH Research Support"}
                        ],
                        "synopsis": {
                            "agencyName": "Caleb  Schuler\nGrantor",
                            "agencyContactName": "Dr. Alice Grantor",
                            "agencyContactEmail": "alice.grantor@nih.gov",
                            "agencyContactPhone": "301-555-0199",
                            "awardFloor": "250000",
                            "awardCeiling": "1500000",
                            "estimatedFunding": "15000000",
                            "numberOfAwards": "10",
                            "costSharing": "false",
                            "postingDate": "Nov 15, 2026 12:00:00 AM EST",
                            "responseDate": "Dec 14, 2026 11:59:59 PM EST",
                            "synopsisDesc": (
                                "<p>Supports AI biomedical diagnostics. "
                                "Contact: Dr. Jane Doe at jane.doe@nih.gov or (301) 555-1234.</p>"
                            ),
                            "applicantTypes": [
                                {"id": "06", "description": "Public and State controlled institutions of higher education"},
                                {"id": "12", "description": "Nonprofits having a 501(c)(3) status with the IRS"},
                            ],
                            "fundingActivityCategories": [
                                {"id": "HL", "description": "Health"},
                                {"id": "ST", "description": "Science and Technology and other Research and Development"},
                            ],
                            "fundingInstruments": [{"id": "G", "description": "Grant"}],
                        },
                    }
                }
            return {
                "data": {
                    "id": 363002,
                    "opportunityNumber": "NSF-ENG-26-009",
                    "opportunityTitle": "Clean Energy Grid Optimization with AI",
                    "owningAgencyCode": "NSF",
                    "topAgencyDetails": {"agencyName": "U.S. National Science Foundation"},
                    "agencyDetails": {"agencyName": "U.S. National Science Foundation"},
                    "cfdas": [{"cfdaNumber": "47.041", "programTitle": "Engineering"}],
                    "synopsis": {
                        "awardFloor": "100000",
                        "awardCeiling": "750000",
                        "postingDate": "Nov 20, 2026 12:00:00 AM EST",
                        "responseDate": "Jan 20, 2027 12:00:00 AM EST",
                        "synopsisDesc": "<p>Grid resilience and AI optimization for clean energy.</p>",
                        "applicantTypes": [
                            {"id": "23", "description": "Small businesses"},
                            {"id": "20", "description": "Private institutions of higher education"},
                        ],
                    },
                }
            }

        if url == USASPENDING_AWARD_SEARCH_URL:
            return {
                "results": [
                    {
                        "Award ID": "R01AI999001",
                        "Recipient Name": "STANFORD UNIVERSITY",
                        "Award Amount": 2400000.0,
                        "Awarding Agency": "Department of Health and Human Services",
                        "Awarding Sub Agency": "National Institutes of Health",
                        "Start Date": "2026-03-01",
                        "End Date": "2029-02-28",
                        "Description": "AI biomedical imaging center; inquiries info@stanford.edu",
                        "Award Type": "Project Grant",
                        "CFDA Number": "93.310",
                        "generated_internal_id": "ASST_NON_R01AI999001_075",
                    },
                    {
                        "Award ID": "F31AI888002",
                        "Recipient Name": "SMITH, JOHN",
                        "Award Amount": 95000.0,
                        "Awarding Agency": "Department of Health and Human Services",
                        "Awarding Sub Agency": "National Institutes of Health",
                        "Start Date": "2026-05-01",
                        "End Date": "2027-04-30",
                        "Description": "Individual fellowship award",
                        "Award Type": "Project Grant",
                        "CFDA Number": "93.855",
                        "generated_internal_id": "ASST_NON_F31AI888002_075",
                    },
                ]
            }
        return {}


class TestSourcesAndEngine(unittest.TestCase):
    def test_zero_pii_redaction_and_grantor_leak_defense(self) -> None:
        raw_text = "Program Officer: Dr. Jane Doe email test.user@nih.gov phone (301) 555-8899."
        scrubbed = scrub_pii(raw_text)
        self.assertNotIn("test.user@nih.gov", scrubbed)
        self.assertNotIn("555-8899", scrubbed)
        self.assertNotIn("Jane Doe", scrubbed)
        self.assertIn("[REDACTED_EMAIL]", scrubbed)
        self.assertIn("[REDACTED_PHONE]", scrubbed)
        self.assertIn("[REDACTED_CONTACT]", scrubbed)

        self.assertEqual(
            sanitize_recipient_organization("STANFORD UNIVERSITY"),
            "STANFORD UNIVERSITY",
        )
        self.assertEqual(
            sanitize_recipient_organization("SMITH, JOHN"),
            "[REDACTED_INDIVIDUAL_RECIPIENT]",
        )
        self.assertEqual(
            sanitize_recipient_organization("Jane Doe"),
            "[REDACTED_INDIVIDUAL_RECIPIENT]",
        )

    def test_engine_end_to_end_scoring_filtering_and_brief(self) -> None:
        fetcher = _MockPostFetcher()
        engine = RadarEngine(fetcher=fetcher, now_provider=lambda: FIXED_NOW)
        cfg = RadarConfig.from_input(
            {
                "query": "AI",
                "keywords": ["AI", "biomedical", "clean energy"],
                "agencies": ["NIH", "NSF"],
                "eligibilities": ["university", "nonprofit"],
                "minAwardFloor": 100000,
                "onlyOpen": True,
                "maxOutputItems": 10,
            }
        )
        result = engine.run(cfg)

        # Should exclude 363003 (closed), exclude 363002 (only small_business/private_uni? Wait: private_uni is code 20 which matches university!),
        # and exclude F31AI888002 ($95,000 < $100,000 minAwardFloor).
        ids = [r.opportunity_id for r in result.opportunities]
        self.assertIn("363001", ids)
        self.assertIn("363002", ids)
        self.assertIn("ASST_NON_R01AI999001_075", ids)
        self.assertNotIn("363003", ids)
        self.assertNotIn("ASST_NON_F31AI888002_075", ids)

        # Verify Zero-PII across entire serialized summary and brief
        serialized = json.dumps(result.to_summary_dict())
        for leaked_token in (
            "Caleb",
            "Schuler",
            "Alice Grantor",
            "alice.grantor@nih.gov",
            "jane.doe@nih.gov",
            "301-555-0199",
            "555-1234",
            "info@stanford.edu",
        ):
            self.assertNotIn(leaked_token, serialized)
            self.assertNotIn(leaked_token, result.markdown_brief)

        # Check 363001 urgency (closes Dec 14 vs Dec 8 = 6 days -> critical)
        top_opp = next(r for r in result.opportunities if r.opportunity_id == "363001")
        self.assertEqual(top_opp.urgency_tier, "critical")
        self.assertGreaterEqual(top_opp.deadline_urgency_score, 90.0)
        self.assertGreaterEqual(top_opp.relevance_match_score, 70.0)
        self.assertEqual(top_opp.agency_name, "Department of Health and Human Services")

        # Brief contains required headings and DevPulse CTA
        self.assertIn("GRANTS_FUNDING_BRIEF.md", result.markdown_brief)
        self.assertIn("https://apify.com/devpulse_labs", result.markdown_brief)
        self.assertIn("https://havsoul.gumroad.com/l/mcp-production-starter-kit", result.markdown_brief)

        # PPE billing: 1 start ($0.005) + 2 search queries ($0.020) + 2 detail fetches ($0.008) + 3 emitted ($0.009) = $0.042
        self.assertEqual(result.billing["total_micro_usd"], 42_000)

    def test_forecast_and_budget_stop(self) -> None:
        hit = parse_grants_gov_search_hit(
            {
                "id": "355824",
                "number": "DOE-FC-27",
                "title": "Grid Storage Forecast",
                "agencyCode": "DOE-ARPAE",
                "agency": "ARPA-E",
                "oppStatus": "forecasted",
                "docType": "forecast",
            }
        )
        assert hit is not None
        merge_grants_gov_detail(
            hit,
            {
                "data": {
                    "opportunityNumber": "DOE-FC-27",
                    "topAgencyDetails": {"agencyName": "Department of Energy"},
                    "agencyDetails": {"agencyName": "ARPA-E"},
                    "forecast": {
                        "awardFloor": "500000",
                        "awardCeiling": "2000000",
                        "forecastDesc": "Anticipated battery storage R&D FOA.",
                        "estApplicationResponseDate": "Feb 01, 2027 12:00:00 AM EST",
                    },
                }
            },
        )
        cfg = RadarConfig.from_input({"query": "storage"})
        hit.matched_keywords = ["storage"]
        score_and_classify_record(hit, cfg, FIXED_NOW)
        self.assertEqual(hit.award_floor_usd, 500000.0)
        self.assertEqual(hit.award_ceiling_usd, 2000000.0)
        self.assertEqual(hit.urgency_tier, "low")

        # Finite budget stop ($0.015 allows start $0.005 + 1 query $0.010, stops before 2nd query/details)
        fetcher = _MockPostFetcher()
        engine = RadarEngine(fetcher=fetcher, now_provider=lambda: FIXED_NOW)
        tight_cfg = RadarConfig.from_input({"query": "AI", "maxBudgetUsd": 0.015})
        res = engine.run(tight_cfg)
        self.assertTrue(res.budget_stopped)
        self.assertEqual(res.billing["total_micro_usd"], 15_000)


if __name__ == "__main__":
    unittest.main()
