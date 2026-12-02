"""Apify Actor async entrypoint for ATS Jobs & Hiring Signals API with honest PPE billing."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Dict, List

from .ats_client import fetch_company_board

try:
    from apify import Actor  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    Actor = None  # type: ignore[assignment]


def _extract_targets(actor_input: Dict[str, Any]) -> List[Any]:
    raw_list: List[Any] = []
    for key in ("targets", "urls", "startUrls"):
        vals = actor_input.get(key)
        if isinstance(vals, list):
            raw_list.extend(vals)
    if not raw_list:
        raw_list = [
            "https://boards.greenhouse.io/anthropic",
            "https://jobs.ashbyhq.com/linear",
            "https://jobs.ashbyhq.com/polar",
        ]
    return raw_list[:500]


async def _safe_charge(event_name: str, count: int = 1) -> bool:
    """Charge PPE event cleanly; returns False only if user reached max charge limit."""
    if Actor is None or count <= 0:
        return True
    try:
        res = await Actor.charge(event_name=event_name, count=count)
        if getattr(res, "event_charge_limit_reached", False):
            Actor.log.warning(f"Charge limit reached while charging '{event_name}'. Stopping remaining boards gracefully.")
            return False
    except Exception as exc:  # noqa: BLE001
        Actor.log.debug(f"PPE charge skipped for '{event_name}' in local/non-PPE mode: {exc}")
    return True


async def main() -> None:
    # Standalone local CLI fallback when `apify` SDK is not installed
    if Actor is None:
        targets = sys.argv[1:] if len(sys.argv) > 1 else ["greenhouse:anthropic", "ashby:linear"]
        results = []
        for t in targets:
            res = fetch_company_board(t, max_jobs_per_company=10, include_description_text=False)
            results.append({"summary": res["summary"], "jobsCount": len(res["jobs"]), "jobs": res["jobs"][:3]})
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return

    async with Actor:
        actor_input = await Actor.get_input() or {}
        targets = _extract_targets(actor_input)
        keyword_filter = str(actor_input.get("keywordFilter") or "").strip()
        remote_only = bool(actor_input.get("remoteOnly", False))
        max_jobs = max(0, min(2000, int(actor_input.get("maxJobsPerCompany", 100))))
        include_desc = bool(actor_input.get("includeDescriptionText", False))
        max_concurrency = max(1, min(20, int(actor_input.get("maxConcurrency", 8))))
        timeout_secs = max(5, min(45, int(actor_input.get("timeoutSecs", 15))))

        Actor.log.info(
            f"Starting ATS Jobs & Hiring Signals API for {len(targets)} board(s) "
            f"(keywordFilter={keyword_filter!r}, remoteOnly={remote_only}, maxJobsPerCompany={max_jobs})"
        )

        sem = asyncio.Semaphore(max_concurrency)
        limit_reached = False

        async def _process_board(target: Any) -> None:
            nonlocal limit_reached
            if limit_reached:
                return
            async with sem:
                if limit_reached:
                    return
                Actor.log.info(f"Querying ATS target: {target}")
                res = await asyncio.to_thread(
                    fetch_company_board,
                    target,
                    keyword_filter=keyword_filter,
                    remote_only=remote_only,
                    max_jobs_per_company=max_jobs,
                    include_description_text=include_desc,
                    timeout_secs=timeout_secs,
                )

                summary = res["summary"]
                jobs = res["jobs"]

                # Honest PPE billing: zero charge for 404 / invalid / unreachable boards
                if res.get("billable"):
                    if not await _safe_charge("company-board-fetched", 1):
                        limit_reached = True

                    if jobs and not limit_reached:
                        if not await _safe_charge("job-posting-extracted", len(jobs)):
                            limit_reached = True

                    await Actor.push_data(summary)
                    if jobs:
                        await Actor.push_data(jobs)
                else:
                    Actor.log.warning(f"Skipped billing for failed/invalid board {target}: {res.get('error')}")
                    await Actor.push_data(summary)

        await asyncio.gather(*(_process_board(t) for t in targets))
        Actor.log.info("ATS Jobs & Hiring Signals run completed.")
