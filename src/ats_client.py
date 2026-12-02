"""Official Public JSON API Client for 5 Major ATS Providers + Hiring Signals Aggregator.

Supported ATS providers (100% public unauthenticated JSON APIs, zero proxies):
  1. Greenhouse     : https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
  2. Lever          : https://api.lever.co/v0/postings/{slug}?mode=json
  3. Ashby          : https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true
  4. SmartRecruiters: https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100
  5. Workable       : https://apply.workable.com/api/v1/widget/accounts/{slug}
                      (automatic fallback to POST /api/v3/accounts/{slug}/jobs)

Zero mandatory third-party dependencies: uses `httpx` if installed, else stdlib `urllib.request`.
"""

from __future__ import annotations

import dataclasses
import datetime
import gzip
import html as html_lib
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import httpx  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    httpx = None  # type: ignore[assignment]

DEFAULT_USER_AGENT = "SelfLoop-ATS-Signals-API/1.0 (+https://apify.com)"
SUPPORTED_PROVIDERS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable")

NEXT_STEP_ENRICHMENT = {
    "domainEnricherActor": "outstanding_people_bgp/domain-tech-contact-enricher",
    "domainEnricherUrl": "https://apify.com/outstanding_people_bgp/domain-tech-contact-enricher",
    "geoAuditorActor": "outstanding_people_bgp/geo-ai-readiness-auditor",
    "geoAuditorUrl": "https://apify.com/outstanding_people_bgp/geo-ai-readiness-auditor",
}

AI_ML_RE = re.compile(
    r"\b(?:ai|ml|machine learning|llm|llms|nlp|deep learning|generative|agentic|mcp|inference|"
    r"foundation model|research scientist|computer vision|pytorch|rag|reinforcement learning)\b",
    re.IGNORECASE,
)
SECURITY_RE = re.compile(
    r"\b(?:security|appsec|infosec|devsecops|secops|pentest|vulnerability|red team|"
    r"cryptography|cybersecurity|trust\s*&\s*safety|threat intelligence)\b",
    re.IGNORECASE,
)
SALES_GTM_RE = re.compile(
    r"\b(?:sales|account executive|sdr|bdr|gtm|go-to-market|revenue|partnerships|"
    r"solutions engineer|customer success|marketing|growth|business development)\b",
    re.IGNORECASE,
)
ENGINEERING_RE = re.compile(
    r"\b(?:engineer|developer|software|backend|frontend|full[\-\s]?stack|devops|sre|"
    r"infrastructure|platform|systems|architect|ios|android|embedded|data eng)\b",
    re.IGNORECASE,
)
PRODUCT_DESIGN_RE = re.compile(
    r"\b(?:product manager|product design|ux|ui|designer|brand design|researcher)\b",
    re.IGNORECASE,
)
REMOTE_RE = re.compile(r"\b(?:remote|distributed|anywhere|work from home|wfh)\b", re.IGNORECASE)
SALARY_RANGE_RE = re.compile(
    r"\$\s?(\d{2,3}(?:,\d{3})+|\d{2,3}k)\s*(?:-|–|—|to)\s*\$\s?(\d{2,3}(?:,\d{3})+|\d{2,3}k)",
    re.IGNORECASE,
)


@dataclasses.dataclass
class JsonResp:
    url: str
    status: int
    data: Any
    ttfb_ms: int
    error: Optional[str] = None


JsonFetchFn = Callable[[str, str, Optional[Dict[str, Any]], int, str], JsonResp]


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    unescaped = html_lib.unescape(raw_html)
    # Remove script/style contents
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", unescaped, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<br\s*/?>|</p>|</li>|</h[1-6]>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def _parse_money_token(tok: str) -> Optional[int]:
    s = tok.strip().lower().replace(",", "")
    try:
        if s.endswith("k"):
            return int(float(s[:-1]) * 1000)
        val = int(float(s))
        return val if 15_000 <= val <= 2_000_000 else None
    except ValueError:
        return None


def extract_salary_from_text(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    m = SALARY_RANGE_RE.search(text)
    if not m:
        return None
    lo = _parse_money_token(m.group(1))
    hi = _parse_money_token(m.group(2))
    if lo and hi and hi >= lo:
        return {
            "summary": f"${lo:,} - ${hi:,} USD",
            "minUsd": lo,
            "maxUsd": hi,
            "currency": "USD",
        }
    return None


def default_json_fetch(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout_secs: int = 15,
    user_agent: str = DEFAULT_USER_AGENT,
) -> JsonResp:
    headers = {
        "User-Agent": user_agent,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"

    t0 = time.perf_counter()
    if httpx is not None:
        try:
            with httpx.Client(follow_redirects=True, timeout=float(timeout_secs)) as client:
                if method.upper() == "POST":
                    r = client.post(url, headers=headers, json=payload or {})
                else:
                    r = client.get(url, headers=headers)
            ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
            if 200 <= r.status_code < 300:
                try:
                    return JsonResp(url=url, status=r.status_code, data=r.json(), ttfb_ms=ttfb_ms, error=None)
                except ValueError as exc:
                    return JsonResp(url=url, status=r.status_code, data=None, ttfb_ms=ttfb_ms, error=f"Invalid JSON: {exc}")
            return JsonResp(url=url, status=r.status_code, data=None, ttfb_ms=ttfb_ms, error=f"HTTP {r.status_code}")
        except Exception as exc:  # noqa: BLE001
            ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
            return JsonResp(url=url, status=0, data=None, ttfb_ms=ttfb_ms, error=f"{type(exc).__name__}: {exc}")

    body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method.upper())
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_secs), context=ctx) as resp:
            raw = resp.read(8_000_000)
            ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
            enc = (resp.headers.get("Content-Encoding") or "").lower()
            if "gzip" in enc:
                raw = gzip.decompress(raw)
            elif "deflate" in enc:
                raw = zlib.decompress(raw)
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
            return JsonResp(url=url, status=int(getattr(resp, "status", 200)), data=parsed, ttfb_ms=ttfb_ms, error=None)
    except urllib.error.HTTPError as exc:
        ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
        return JsonResp(url=url, status=int(exc.code), data=None, ttfb_ms=ttfb_ms, error=f"HTTP {exc.code}: {exc.reason}")
    except Exception as exc:  # noqa: BLE001
        ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
        return JsonResp(url=url, status=0, data=None, ttfb_ms=ttfb_ms, error=f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# Smart Target Parser (URLs, shorthand provider:slug, or dict)
# ---------------------------------------------------------------------------

def parse_ats_target(raw_target: Any) -> Optional[Tuple[str, str, str]]:
    """Parse target into (provider, slug, canonical_board_url), or None if invalid."""
    if isinstance(raw_target, dict):
        if raw_target.get("provider") and raw_target.get("slug"):
            prov = str(raw_target["provider"]).strip().lower()
            slug = str(raw_target["slug"]).strip().strip("/")
            if prov in SUPPORTED_PROVIDERS and slug:
                return prov, slug, canonical_board_url(prov, slug)
        if raw_target.get("url"):
            raw_target = str(raw_target["url"])
        else:
            return None

    s = str(raw_target or "").strip()
    if not s:
        return None

    # Shorthand format: provider:slug
    m_short = re.match(r"^(greenhouse|lever|ashby|smartrecruiters|workable):([A-Za-z0-9_\-\.]+)$", s, re.IGNORECASE)
    if m_short:
        prov = m_short.group(1).lower()
        slug = m_short.group(2)
        return prov, slug, canonical_board_url(prov, slug)

    # URL format
    if not re.match(r"^https?://", s, re.IGNORECASE):
        s = "https://" + s
    parsed = urllib.parse.urlsplit(s)
    host = parsed.netloc.lower()
    segments = [seg for seg in parsed.path.split("/") if seg]
    if not segments:
        return None

    if "greenhouse.io" in host:
        # handles boards.greenhouse.io/{slug}, job-boards.greenhouse.io/{slug}, boards-api.greenhouse.io/v1/boards/{slug}/jobs
        if "boards" in segments:
            idx = segments.index("boards")
            slug = segments[idx + 1] if idx + 1 < len(segments) else segments[0]
        else:
            slug = segments[0]
        return "greenhouse", slug, canonical_board_url("greenhouse", slug)

    if "lever.co" in host:
        if "postings" in segments:
            idx = segments.index("postings")
            slug = segments[idx + 1] if idx + 1 < len(segments) else segments[0]
        else:
            slug = segments[0]
        return "lever", slug, canonical_board_url("lever", slug)

    if "ashbyhq.com" in host:
        if "job-board" in segments:
            idx = segments.index("job-board")
            slug = segments[idx + 1] if idx + 1 < len(segments) else segments[0]
        else:
            slug = segments[0]
        return "ashby", slug, canonical_board_url("ashby", slug)

    if "smartrecruiters.com" in host:
        if "companies" in segments:
            idx = segments.index("companies")
            slug = segments[idx + 1] if idx + 1 < len(segments) else segments[0]
        else:
            slug = segments[0]
        return "smartrecruiters", slug, canonical_board_url("smartrecruiters", slug)

    if "workable.com" in host:
        if "accounts" in segments:
            idx = segments.index("accounts")
            slug = segments[idx + 1] if idx + 1 < len(segments) else segments[0]
        else:
            slug = segments[0]
        return "workable", slug, canonical_board_url("workable", slug)

    return None


def canonical_board_url(provider: str, slug: str) -> str:
    mapping = {
        "greenhouse": f"https://boards.greenhouse.io/{slug}",
        "lever": f"https://jobs.lever.co/{slug}",
        "ashby": f"https://jobs.ashbyhq.com/{slug}",
        "smartrecruiters": f"https://jobs.smartrecruiters.com/{slug}",
        "workable": f"https://apply.workable.com/{slug}",
    }
    return mapping.get(provider, f"https://{provider}.com/{slug}")


# ---------------------------------------------------------------------------
# 5 Provider Normalizers
# ---------------------------------------------------------------------------

def _normalize_greenhouse(slug: str, board_url: str, data: Any, include_desc: bool) -> List[Dict[str, Any]]:
    raw_jobs = data.get("jobs", []) if isinstance(data, dict) else []
    out: List[Dict[str, Any]] = []
    for j in raw_jobs:
        if not isinstance(j, dict):
            continue
        title = str(j.get("title") or "").strip()
        depts = j.get("departments") or []
        dept = str(depts[0].get("name", "")).strip() if depts and isinstance(depts[0], dict) else None
        loc_obj = j.get("location") or {}
        location = str(loc_obj.get("name", "")).strip() if isinstance(loc_obj, dict) else str(loc_obj or "").strip()
        desc_plain = strip_html(str(j.get("content") or ""))
        is_remote = bool(REMOTE_RE.search(f"{location} {title}"))
        comp = extract_salary_from_text(desc_plain)
        out.append(
            {
                "jobId": f"greenhouse-{j.get('id', '')}",
                "title": title,
                "department": dept or None,
                "location": location or None,
                "isRemote": is_remote,
                "employmentType": None,
                "compensation": comp,
                "postedAt": j.get("updated_at") or j.get("first_published") or None,
                "applyUrl": j.get("absolute_url") or board_url,
                "descriptionText": desc_plain if include_desc else None,
                "_searchBlob": f"{title} {dept or ''} {location} {desc_plain[:1500]}",
            }
        )
    return out


def _normalize_lever(slug: str, board_url: str, data: Any, include_desc: bool) -> List[Dict[str, Any]]:
    raw_jobs = data if isinstance(data, list) else []
    out: List[Dict[str, Any]] = []
    for j in raw_jobs:
        if not isinstance(j, dict):
            continue
        title = str(j.get("text") or "").strip()
        cats = j.get("categories") if isinstance(j.get("categories"), dict) else {}
        dept = str(cats.get("department") or cats.get("team") or "").strip() or None
        location = str(cats.get("location") or "").strip() or None
        workplace = str(j.get("workplaceType") or "").lower()
        is_remote = workplace == "remote" or bool(REMOTE_RE.search(f"{location or ''} {title}"))
        emp_type = str(cats.get("commitment") or "").strip() or None
        desc_plain = str(j.get("descriptionPlain") or "").strip() or strip_html(str(j.get("description") or ""))

        comp: Optional[Dict[str, Any]] = None
        sr = j.get("salaryRange")
        if isinstance(sr, dict) and (sr.get("min") or sr.get("max")):
            cur = str(sr.get("currency") or "USD").upper()
            lo = int(sr["min"]) if sr.get("min") else None
            hi = int(sr["max"]) if sr.get("max") else None
            comp = {
                "summary": f"{lo:,} - {hi:,} {cur}" if (lo and hi) else f"{lo or hi:,} {cur}",
                "minUsd": lo if cur == "USD" else None,
                "maxUsd": hi if cur == "USD" else None,
                "currency": cur,
            }
        if comp is None:
            comp = extract_salary_from_text(desc_plain)

        posted_at = None
        if isinstance(j.get("createdAt"), (int, float)) and j["createdAt"] > 0:
            dt = datetime.datetime.fromtimestamp(j["createdAt"] / 1000.0, tz=datetime.timezone.utc)
            posted_at = dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")

        out.append(
            {
                "jobId": f"lever-{j.get('id', '')}",
                "title": title,
                "department": dept,
                "location": location,
                "isRemote": is_remote,
                "employmentType": emp_type,
                "compensation": comp,
                "postedAt": posted_at,
                "applyUrl": j.get("hostedUrl") or j.get("applyUrl") or board_url,
                "descriptionText": desc_plain if include_desc else None,
                "_searchBlob": f"{title} {dept or ''} {location or ''} {desc_plain[:1500]}",
            }
        )
    return out


def _normalize_ashby(slug: str, board_url: str, data: Any, include_desc: bool) -> List[Dict[str, Any]]:
    raw_jobs = data.get("jobs", []) if isinstance(data, dict) else []
    out: List[Dict[str, Any]] = []
    for j in raw_jobs:
        if not isinstance(j, dict):
            continue
        title = str(j.get("title") or "").strip()
        dept = str(j.get("department") or j.get("team") or "").strip() or None
        location = str(j.get("location") or "").strip() or None
        is_remote = bool(j.get("isRemote")) or bool(REMOTE_RE.search(f"{location or ''} {title}"))
        emp_type = str(j.get("employmentType") or "").strip() or None
        desc_plain = str(j.get("descriptionPlain") or "").strip() or strip_html(str(j.get("descriptionHtml") or ""))

        comp: Optional[Dict[str, Any]] = None
        cobj = j.get("compensation")
        if isinstance(cobj, dict):
            summary = str(cobj.get("compensationTierSummary") or cobj.get("scrapeableCompensationSalarySummary") or "").strip()
            lo_usd: Optional[int] = None
            hi_usd: Optional[int] = None
            cur = "USD"
            for item in cobj.get("summaryComponents") or []:
                if isinstance(item, dict) and str(item.get("compensationType", "")).lower() == "salary":
                    cur = str(item.get("currencyCode") or "USD").upper()
                    if cur == "USD":
                        if item.get("minValue"):
                            lo_usd = int(float(item["minValue"]))
                        if item.get("maxValue"):
                            hi_usd = int(float(item["maxValue"]))
                    break
            if summary or lo_usd or hi_usd:
                comp = {
                    "summary": summary or (f"${lo_usd:,} - ${hi_usd:,} {cur}" if (lo_usd and hi_usd) else None),
                    "minUsd": lo_usd,
                    "maxUsd": hi_usd,
                    "currency": cur,
                }
        if comp is None:
            comp = extract_salary_from_text(desc_plain)

        out.append(
            {
                "jobId": f"ashby-{j.get('id', '')}",
                "title": title,
                "department": dept,
                "location": location,
                "isRemote": is_remote,
                "employmentType": emp_type,
                "compensation": comp,
                "postedAt": j.get("publishedAt") or None,
                "applyUrl": j.get("jobUrl") or j.get("applyUrl") or board_url,
                "descriptionText": desc_plain if include_desc else None,
                "_searchBlob": f"{title} {dept or ''} {location or ''} {desc_plain[:1500]}",
            }
        )
    return out


def _normalize_smartrecruiters(slug: str, board_url: str, data: Any, include_desc: bool) -> List[Dict[str, Any]]:
    raw_jobs = data.get("content", []) if isinstance(data, dict) else []
    out: List[Dict[str, Any]] = []
    for j in raw_jobs:
        if not isinstance(j, dict):
            continue
        jid = str(j.get("id") or "")
        title = str(j.get("name") or "").strip()
        dept_obj = j.get("department") if isinstance(j.get("department"), dict) else {}
        dept = str(dept_obj.get("label") or "").strip() or None
        loc_obj = j.get("location") if isinstance(j.get("location"), dict) else {}
        loc_parts = [str(loc_obj.get(k) or "").strip() for k in ("city", "region", "country")]
        location = ", ".join(p for p in loc_parts if p) or None
        is_remote = bool(loc_obj.get("remote")) or bool(REMOTE_RE.search(f"{location or ''} {title}"))
        emp_obj = j.get("typeOfEmployment") if isinstance(j.get("typeOfEmployment"), dict) else {}
        emp_type = str(emp_obj.get("label") or "").strip() or None
        apply_url = f"https://jobs.smartrecruiters.com/{slug}/{jid}" if jid else board_url

        out.append(
            {
                "jobId": f"smartrecruiters-{jid}",
                "title": title,
                "department": dept,
                "location": location,
                "isRemote": is_remote,
                "employmentType": emp_type,
                "compensation": None,
                "postedAt": j.get("releasedDate") or None,
                "applyUrl": apply_url,
                "descriptionText": None,
                "_searchBlob": f"{title} {dept or ''} {location or ''}",
            }
        )
    return out


def _normalize_workable(slug: str, board_url: str, data: Any, include_desc: bool) -> List[Dict[str, Any]]:
    if isinstance(data, dict):
        raw_jobs = data.get("jobs") if isinstance(data.get("jobs"), list) else data.get("results", [])
    else:
        raw_jobs = []
    out: List[Dict[str, Any]] = []
    for j in raw_jobs:
        if not isinstance(j, dict):
            continue
        code = str(j.get("shortcode") or j.get("id") or "")
        title = str(j.get("title") or "").strip()
        dept_val = j.get("department")
        if isinstance(dept_val, list):
            dept = ", ".join(str(x) for x in dept_val if x) or None
        else:
            dept = str(dept_val or "").strip() or None

        loc_val = j.get("location")
        is_remote = bool(j.get("telecommuting") or j.get("remote"))
        if isinstance(loc_val, dict):
            parts = [str(loc_val.get(k) or "").strip() for k in ("city", "region", "country")]
            location = ", ".join(p for p in parts if p) or None
            if loc_val.get("telecommuting") or loc_val.get("remote"):
                is_remote = True
        else:
            parts = [str(j.get(k) or "").strip() for k in ("city", "state", "country")]
            location = ", ".join(p for p in parts if p) or (str(loc_val).strip() if loc_val else None)
        is_remote = is_remote or bool(REMOTE_RE.search(f"{location or ''} {title}"))
        emp_type = str(j.get("employment_type") or j.get("type") or "").strip() or None
        apply_url = j.get("url") or j.get("shortlink") or (f"https://apply.workable.com/{slug}/j/{code}/" if code else board_url)
        desc_plain = strip_html(str(j.get("description") or "")) if include_desc else None

        out.append(
            {
                "jobId": f"workable-{code}",
                "title": title,
                "department": dept,
                "location": location,
                "isRemote": is_remote,
                "employmentType": emp_type,
                "compensation": extract_salary_from_text(desc_plain or ""),
                "postedAt": j.get("published_on") or j.get("published") or None,
                "applyUrl": apply_url,
                "descriptionText": desc_plain,
                "_searchBlob": f"{title} {dept or ''} {location or ''}",
            }
        )
    return out


# ---------------------------------------------------------------------------
# End-to-End Company Board Fetch + Signal Classification
# ---------------------------------------------------------------------------

def _classify_role_flags(title: str, department: Optional[str]) -> Dict[str, bool]:
    blob = f"{title} {department or ''}"
    return {
        "isAiMlRole": bool(AI_ML_RE.search(blob)),
        "isSecurityRole": bool(SECURITY_RE.search(blob)),
        "isSalesGtmRole": bool(SALES_GTM_RE.search(blob)),
        "isEngineeringRole": bool(ENGINEERING_RE.search(blob)),
        "isProductDesignRole": bool(PRODUCT_DESIGN_RE.search(blob)),
    }


def fetch_company_board(
    raw_target: Any,
    *,
    keyword_filter: str = "",
    remote_only: bool = False,
    max_jobs_per_company: int = 100,
    include_description_text: bool = False,
    timeout_secs: int = 15,
    user_agent: str = DEFAULT_USER_AGENT,
    fetcher: Optional[JsonFetchFn] = None,
) -> Dict[str, Any]:
    """Fetch a company's ATS board via official JSON API and return summary + normalized jobs."""
    fetch = fetcher or default_json_fetch
    scraped_at = utc_now_iso()

    parsed = parse_ats_target(raw_target)
    if parsed is None:
        return {
            "success": False,
            "billable": False,
            "error": f"Unsupported or unparseable ATS target: {raw_target!r}",
            "summary": {
                "recordType": "company_hiring_summary",
                "rawTarget": str(raw_target),
                "scrapedAt": scraped_at,
                "status": "invalid_target",
                "error": f"Could not detect provider/slug from {raw_target!r}. Use provider:slug or a Greenhouse/Lever/Ashby/SmartRecruiters/Workable board URL.",
            },
            "jobs": [],
        }

    provider, slug, board_url = parsed

    if provider == "greenhouse":
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(slug)}/jobs?content=true"
        resp = fetch(api_url, "GET", None, timeout_secs, user_agent)
        norm_fn = _normalize_greenhouse
    elif provider == "lever":
        api_url = f"https://api.lever.co/v0/postings/{urllib.parse.quote(slug)}?mode=json"
        resp = fetch(api_url, "GET", None, timeout_secs, user_agent)
        norm_fn = _normalize_lever
    elif provider == "ashby":
        api_url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(slug)}?includeCompensation=true"
        resp = fetch(api_url, "GET", None, timeout_secs, user_agent)
        norm_fn = _normalize_ashby
    elif provider == "smartrecruiters":
        api_url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(slug)}/postings?limit=100"
        resp = fetch(api_url, "GET", None, timeout_secs, user_agent)
        norm_fn = _normalize_smartrecruiters
    else:  # workable
        api_url = f"https://apply.workable.com/api/v1/widget/accounts/{urllib.parse.quote(slug)}"
        resp = fetch(api_url, "GET", None, timeout_secs, user_agent)
        if resp.status != 200 or resp.data is None:
            v3_url = f"https://apply.workable.com/api/v3/accounts/{urllib.parse.quote(slug)}/jobs"
            resp = fetch(
                v3_url,
                "POST",
                {"query": "", "location": [], "department": [], "worktype": [], "remote": []},
                timeout_secs,
                user_agent,
            )
            api_url = v3_url
        norm_fn = _normalize_workable

    if resp.status != 200 or resp.data is None:
        return {
            "success": False,
            "billable": False,
            "error": resp.error or f"HTTP {resp.status}",
            "summary": {
                "recordType": "company_hiring_summary",
                "companySlug": slug,
                "atsProvider": provider,
                "boardUrl": board_url,
                "apiUrl": api_url,
                "scrapedAt": scraped_at,
                "status": "error",
                "httpStatus": resp.status,
                "responseTimeMs": resp.ttfb_ms,
                "totalOpenRoles": 0,
                "error": resp.error or f"HTTP {resp.status}",
            },
            "jobs": [],
        }

    all_raw_jobs = norm_fn(slug, board_url, resp.data, include_description_text)
    total_open = len(all_raw_jobs)

    # Company-wide hiring velocity metrics (computed across ALL open roles)
    remote_count = 0
    dept_counts = {"engineering": 0, "aiMl": 0, "security": 0, "salesGtm": 0, "productDesign": 0, "other": 0}
    comp_disclosed = 0
    usd_mins: List[int] = []
    usd_maxs: List[int] = []

    role_flags_list: List[Dict[str, bool]] = []
    for item in all_raw_jobs:
        if item["isRemote"]:
            remote_count += 1
        flags = _classify_role_flags(item["title"], item["department"])
        role_flags_list.append(flags)
        matched_any = False
        if flags["isAiMlRole"]:
            dept_counts["aiMl"] += 1
            matched_any = True
        if flags["isSecurityRole"]:
            dept_counts["security"] += 1
            matched_any = True
        if flags["isEngineeringRole"]:
            dept_counts["engineering"] += 1
            matched_any = True
        if flags["isSalesGtmRole"]:
            dept_counts["salesGtm"] += 1
            matched_any = True
        if flags["isProductDesignRole"]:
            dept_counts["productDesign"] += 1
            matched_any = True
        if not matched_any:
            dept_counts["other"] += 1

        comp = item.get("compensation")
        if isinstance(comp, dict) and (comp.get("summary") or comp.get("minUsd") or comp.get("maxUsd")):
            comp_disclosed += 1
            if isinstance(comp.get("minUsd"), int):
                usd_mins.append(comp["minUsd"])
            if isinstance(comp.get("maxUsd"), int):
                usd_maxs.append(comp["maxUsd"])

    remote_ratio = round((remote_count / total_open) * 100.0, 1) if total_open > 0 else 0.0

    if total_open >= 30 and dept_counts["aiMl"] >= 3:
        growth_signal = "hypergrowth_ai_expansion"
    elif dept_counts["aiMl"] >= 2:
        growth_signal = "active_ai_expansion"
    elif total_open >= 15:
        growth_signal = "active_hiring"
    elif total_open >= 1:
        growth_signal = "steady"
    else:
        growth_signal = "quiet"

    # Apply keyword & remote filters
    keywords = [k.strip().lower() for k in (keyword_filter or "").split(",") if k.strip()]
    filtered_jobs: List[Dict[str, Any]] = []
    for item, flags in zip(all_raw_jobs, role_flags_list):
        if remote_only and not item["isRemote"]:
            continue
        blob = item.pop("_searchBlob", "").lower()
        if keywords and not any(kw in blob for kw in keywords):
            continue

        job_rec: Dict[str, Any] = {
            "recordType": "job_posting",
            "companySlug": slug,
            "atsProvider": provider,
            "boardUrl": board_url,
            "scrapedAt": scraped_at,
            "jobId": item["jobId"],
            "title": item["title"],
            "department": item["department"],
            "location": item["location"],
            "isRemote": item["isRemote"],
            "employmentType": item["employmentType"],
            "compensation": item["compensation"],
            "postedAt": item["postedAt"],
            "applyUrl": item["applyUrl"],
            "hiringSignals": {
                "isAiMlRole": flags["isAiMlRole"],
                "isSecurityRole": flags["isSecurityRole"],
                "isSalesGtmRole": flags["isSalesGtmRole"],
                "isEngineeringRole": flags["isEngineeringRole"],
                "companyTotalOpenRoles": total_open,
                "remoteRatio": remote_ratio,
            },
            "nextStepEnrichment": NEXT_STEP_ENRICHMENT,
        }
        if include_description_text:
            job_rec["descriptionText"] = item["descriptionText"]
        filtered_jobs.append(job_rec)

    if max_jobs_per_company > 0:
        filtered_jobs = filtered_jobs[:max_jobs_per_company]

    summary = {
        "recordType": "company_hiring_summary",
        "companySlug": slug,
        "atsProvider": provider,
        "boardUrl": board_url,
        "apiUrl": api_url,
        "scrapedAt": scraped_at,
        "status": "ok",
        "httpStatus": resp.status,
        "responseTimeMs": resp.ttfb_ms,
        "totalOpenRoles": total_open,
        "matchedRolesCount": len(filtered_jobs),
        "remoteRolesCount": remote_count,
        "remoteRatioPct": remote_ratio,
        "departmentBreakdown": dept_counts,
        "compensationDisclosedCount": comp_disclosed,
        "salaryMinUsd": min(usd_mins) if usd_mins else None,
        "salaryMaxUsd": max(usd_maxs) if usd_maxs else None,
        "hiringGrowthSignal": growth_signal,
        "nextStepEnrichment": NEXT_STEP_ENRICHMENT,
        "error": None,
    }

    return {
        "success": True,
        "billable": True,
        "error": None,
        "summary": summary,
        "jobs": filtered_jobs,
    }


def main_cli(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    targets = args if args else ["greenhouse:anthropic", "ashby:linear"]
    output = []
    for t in targets:
        res = fetch_company_board(t, max_jobs_per_company=5)
        output.append({"summary": res["summary"], "sampleJobsCount": len(res["jobs"]), "sampleJobs": res["jobs"][:3]})
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0 if any(o["summary"].get("status") == "ok" for o in output) else 1


if __name__ == "__main__":
    raise SystemExit(main_cli())
