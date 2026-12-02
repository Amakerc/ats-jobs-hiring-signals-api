"""Unit & Mock-Actor PPE billing tests for ats-jobs-hiring-signals-api (stdlib unittest only)."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

ACTOR_ROOT = Path(__file__).resolve().parent.parent
if str(ACTOR_ROOT) not in sys.path:
    sys.path.insert(0, str(ACTOR_ROOT))

import src.main as main_mod  # noqa: E402
from src.ats_client import (  # noqa: E402
    JsonResp,
    fetch_company_board,
    parse_ats_target,
)


def _ok(url: str, data: Any) -> JsonResp:
    return JsonResp(url=url, status=200, data=data, ttfb_ms=95, error=None)


def _err(url: str, status: int = 404, msg: str = "HTTP 404") -> JsonResp:
    return JsonResp(url=url, status=status, data=None, ttfb_ms=60, error=msg)


class TestAtsClient(unittest.TestCase):
    def test_parse_ats_target_all_5_providers_and_formats(self) -> None:
        cases = [
            ("greenhouse:anthropic", ("greenhouse", "anthropic")),
            ("https://boards.greenhouse.io/stripe", ("greenhouse", "stripe")),
            ("https://job-boards.greenhouse.io/openai/jobs/123", ("greenhouse", "openai")),
            ("https://jobs.lever.co/mistral", ("lever", "mistral")),
            ("lever:netflix", ("lever", "netflix")),
            ("https://jobs.ashbyhq.com/linear", ("ashby", "linear")),
            ({"provider": "ashby", "slug": "polar"}, ("ashby", "polar")),
            ("https://jobs.smartrecruiters.com/Visa", ("smartrecruiters", "Visa")),
            ("https://apply.workable.com/acme-corp/", ("workable", "acme-corp")),
        ]
        for raw, (exp_prov, exp_slug) in cases:
            parsed = parse_ats_target(raw)
            self.assertIsNotNone(parsed, f"Failed to parse {raw!r}")
            self.assertEqual(parsed[0], exp_prov)
            self.assertEqual(parsed[1], exp_slug)

        self.assertIsNone(parse_ats_target("https://example.com/careers"))
        self.assertIsNone(parse_ats_target(""))

    def test_greenhouse_normalization_signals_and_filtering(self) -> None:
        gh_payload = {
            "jobs": [
                {
                    "id": 101,
                    "title": "Staff AI Security Engineer",
                    "departments": [{"name": "Security"}],
                    "location": {"name": "Remote - US"},
                    "updated_at": "2026-12-01T10:00:00Z",
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/101",
                    "content": "<p>Build LLM guardrails. Salary $200,000 - $260,000.</p>",
                },
                {
                    "id": 102,
                    "title": "Enterprise Account Executive",
                    "departments": [{"name": "Sales"}],
                    "location": {"name": "New York, NY"},
                    "updated_at": "2026-12-01T09:00:00Z",
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/102",
                    "content": "<p>Close enterprise SaaS deals.</p>",
                },
                {
                    "id": 103,
                    "title": "Applied ML Research Scientist",
                    "departments": [{"name": "AI Research"}],
                    "location": {"name": "Remote"},
                    "updated_at": "2026-12-01T08:00:00Z",
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/103",
                    "content": "<p>Train foundation models.</p>",
                },
            ]
        }

        def fake_fetch(url: str, method: str, payload: Any, timeout: int, ua: str) -> JsonResp:
            self.assertIn("boards-api.greenhouse.io/v1/boards/acme/jobs", url)
            return _ok(url, gh_payload)

        res = fetch_company_board(
            "greenhouse:acme",
            keyword_filter="Security, ML",
            remote_only=True,
            include_description_text=True,
            fetcher=fake_fetch,
        )
        self.assertTrue(res["success"])
        self.assertTrue(res["billable"])
        s = res["summary"]
        self.assertEqual(s["totalOpenRoles"], 3)
        self.assertEqual(s["matchedRolesCount"], 2)
        self.assertEqual(s["departmentBreakdown"]["aiMl"], 2)
        self.assertEqual(s["departmentBreakdown"]["security"], 1)
        self.assertEqual(s["departmentBreakdown"]["salesGtm"], 1)
        self.assertEqual(s["hiringGrowthSignal"], "active_ai_expansion")
        self.assertEqual(s["salaryMinUsd"], 200000)
        self.assertEqual(s["salaryMaxUsd"], 260000)

        j0 = res["jobs"][0]
        self.assertTrue(j0["isRemote"])
        self.assertTrue(j0["hiringSignals"]["isAiMlRole"])
        self.assertTrue(j0["hiringSignals"]["isSecurityRole"])
        self.assertEqual(j0["compensation"]["minUsd"], 200000)
        self.assertIn("Build LLM guardrails", j0["descriptionText"])

    def test_lever_ashby_smartrecruiters_and_workable_normalization(self) -> None:
        # 1. Lever
        lever_data = [
            {
                "id": "lv-1",
                "text": "Senior Backend Engineer",
                "categories": {"department": "Engineering", "location": "Remote", "commitment": "Full-time"},
                "workplaceType": "remote",
                "salaryRange": {"min": 170000, "max": 210000, "currency": "USD"},
                "createdAt": 1764633600000,
                "hostedUrl": "https://jobs.lever.co/demo/lv-1",
                "descriptionPlain": "Python backend services.",
            }
        ]
        r_lever = fetch_company_board("lever:demo", fetcher=lambda u, m, p, t, ua: _ok(u, lever_data))
        self.assertTrue(r_lever["success"])
        self.assertEqual(r_lever["jobs"][0]["compensation"]["minUsd"], 170000)
        self.assertTrue(r_lever["jobs"][0]["isRemote"])

        # 2. Ashby
        ashby_data = {
            "jobs": [
                {
                    "id": "ab-1",
                    "title": "LLM Inference Engineer",
                    "department": "AI",
                    "location": "San Francisco / Remote",
                    "isRemote": True,
                    "employmentType": "FullTime",
                    "compensation": {
                        "compensationTierSummary": "$220K - $280K",
                        "summaryComponents": [{"compensationType": "Salary", "currencyCode": "USD", "minValue": 220000, "maxValue": 280000}],
                    },
                    "publishedAt": "2026-11-30T00:00:00Z",
                    "jobUrl": "https://jobs.ashbyhq.com/demo/ab-1",
                }
            ]
        }
        r_ashby = fetch_company_board("https://jobs.ashbyhq.com/demo", fetcher=lambda u, m, p, t, ua: _ok(u, ashby_data))
        self.assertTrue(r_ashby["success"])
        self.assertEqual(r_ashby["jobs"][0]["compensation"]["maxUsd"], 280000)
        self.assertTrue(r_ashby["jobs"][0]["hiringSignals"]["isAiMlRole"])

        # 3. SmartRecruiters
        sr_data = {
            "content": [
                {
                    "id": "sr-99",
                    "name": "Cloud Security Architect",
                    "department": {"label": "InfoSec"},
                    "location": {"city": "Austin", "country": "US", "remote": True},
                    "typeOfEmployment": {"label": "Full-time"},
                    "releasedDate": "2026-11-25T12:00:00Z",
                }
            ]
        }
        r_sr = fetch_company_board("smartrecruiters:DemoCo", fetcher=lambda u, m, p, t, ua: _ok(u, sr_data))
        self.assertTrue(r_sr["success"])
        self.assertEqual(r_sr["jobs"][0]["applyUrl"], "https://jobs.smartrecruiters.com/DemoCo/sr-99")
        self.assertTrue(r_sr["jobs"][0]["hiringSignals"]["isSecurityRole"])

        # 4. Workable (v1 404 -> v3 POST fallback!)
        calls: List[tuple[str, str]] = []

        def workable_fetch(url: str, method: str, payload: Any, timeout: int, ua: str) -> JsonResp:
            calls.append((method, url))
            if "/api/v1/" in url:
                return _err(url, 404, "HTTP 404")
            return _ok(
                url,
                {
                    "results": [
                        {
                            "shortcode": "WK123",
                            "title": "Growth Marketing Manager",
                            "department": ["Marketing"],
                            "location": {"city": "London", "country": "UK"},
                            "remote": True,
                            "type": "full",
                            "published": "2026-11-29",
                        }
                    ]
                },
            )

        r_wk = fetch_company_board("workable:acme", fetcher=workable_fetch)
        self.assertTrue(r_wk["success"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(r_wk["jobs"][0]["applyUrl"], "https://apply.workable.com/acme/j/WK123/")
        self.assertTrue(r_wk["jobs"][0]["hiringSignals"]["isSalesGtmRole"])

    def test_mock_apify_actor_ppe_billing_and_zero_charge_on_404(self) -> None:
        charges: List[tuple[str, int]] = []
        pushed: List[Any] = []

        class _ChargeRes:
            event_charge_limit_reached = False

        class _FakeLog:
            def info(self, msg: str) -> None:
                pass

            def warning(self, msg: str) -> None:
                pass

            def debug(self, msg: str) -> None:
                pass

        class _FakeActor:
            log = _FakeLog()

            async def __aenter__(self) -> "_FakeActor":
                return self

            async def __aexit__(self, *args: Any) -> None:
                pass

            async def get_input(self) -> Dict[str, Any]:
                return {
                    "targets": ["greenhouse:goodco", "ashby:missing404"],
                    "maxJobsPerCompany": 50,
                }

            async def charge(self, event_name: str, count: int = 1) -> _ChargeRes:
                charges.append((event_name, count))
                return _ChargeRes()

            async def push_data(self, item: Any) -> None:
                pushed.append(item)

        def fake_board(target: Any, **kwargs: Any) -> Dict[str, Any]:
            if "goodco" in str(target):
                return {
                    "success": True,
                    "billable": True,
                    "error": None,
                    "summary": {"recordType": "company_hiring_summary", "companySlug": "goodco", "status": "ok"},
                    "jobs": [
                        {"recordType": "job_posting", "jobId": "1"},
                        {"recordType": "job_posting", "jobId": "2"},
                        {"recordType": "job_posting", "jobId": "3"},
                    ],
                }
            return {
                "success": False,
                "billable": False,
                "error": "HTTP 404",
                "summary": {"recordType": "company_hiring_summary", "companySlug": "missing404", "status": "error"},
                "jobs": [],
            }

        with mock.patch.object(main_mod, "Actor", _FakeActor()), mock.patch.object(main_mod, "fetch_company_board", side_effect=fake_board):
            asyncio.run(main_mod.main())

        self.assertEqual(charges, [("company-board-fetched", 1), ("job-posting-extracted", 3)])
        self.assertEqual(len(pushed), 3)  # goodco summary + goodco jobs batch + missing404 error summary


if __name__ == "__main__":
    unittest.main()
