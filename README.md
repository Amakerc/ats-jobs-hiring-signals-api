# ATS Jobs & Hiring Signals API — Greenhouse, Lever & Ashby

**Extract structured open roles, compensation ranges, remote ratios, and AI/Security/Sales hiring velocity from 5 major ATS platforms — 100% official public JSON APIs, zero proxies, zero HTML breakage.**

Instead of scraping brittle career-page DOMs with slow headless browsers, **ATS Jobs & Hiring Signals API** queries the official unauthenticated JSON endpoints for **Greenhouse, Lever, Ashby, SmartRecruiters, and Workable** in milliseconds — returning both **normalized job postings** and **company-level B2B hiring velocity summaries** ready for **Clay, n8n, Make, VC sourcing, recruiting agencies, and AI agents via Apify MCP**.

---

## Supported ATS Platforms (5 Official Public JSON APIs)

| ATS Provider | Accepted Shorthand | Accepted Board URL Examples | Compensation & Remote Support |
| :--- | :--- | :--- | :---: |
| **Greenhouse** | `greenhouse:anthropic` | `https://boards.greenhouse.io/anthropic` / `https://job-boards.greenhouse.io/stripe` | ✅ Salary regex + Remote flag |
| **Lever** | `lever:mistral` | `https://jobs.lever.co/mistral` | ✅ Native `salaryRange` + `workplaceType` |
| **Ashby** | `ashby:linear` | `https://jobs.ashbyhq.com/linear` / `https://jobs.ashbyhq.com/polar` | ✅ Native `compensation` tiers + `isRemote` |
| **SmartRecruiters** | `smartrecruiters:visa` | `https://jobs.smartrecruiters.com/Visa` | ✅ Structured location & `remote` flag |
| **Workable** | `workable:acme` | `https://apply.workable.com/acme` | ✅ Auto v1 widget + v3 JSON fallback |

*(Also accepts structured dict targets like `{"provider": "greenhouse", "slug": "anthropic"}`.)*

---

## Beyond Job Scraping: B2B Hiring Velocity Signals

Every board returns a `company_hiring_summary` record plus normalized `job_posting` records tagged with high-signal buying indicators:

- **Role Signal Flags**: `isAiMlRole`, `isSecurityRole`, `isSalesGtmRole`, `isEngineeringRole`
- **Company-Wide Velocity**: `totalOpenRoles`, `remoteRatioPct`, `departmentBreakdown` (`engineering`, `aiMl`, `security`, `salesGtm`, `productDesign`, `other`), `salaryMinUsd` / `salaryMaxUsd`
- **Expansion Classification (`hiringGrowthSignal`)**: `hypergrowth_ai_expansion`, `active_ai_expansion`, `active_hiring`, `steady`, or `quiet`

---

## Transparent Pay-Per-Event (PPE) Pricing

Zero proxy surcharges, zero browser overhead, and **honest billing** — invalid, unreachable, or `404` ATS boards are **never charged**.

| Event (`event_name`) | Price (USD) | When Charged |
| :--- | :---: | :--- |
| `apify-actor-start` | **`$0.0001`** | Once per Actor startup |
| `company-board-fetched` | **`$0.015`** | Per successfully fetched company ATS board (includes full `company_hiring_summary` velocity report) |
| `job-posting-extracted` | **`$0.0015`** | Per normalized job posting extracted (`$1.50` per 1,000 jobs) |

> **Cost Example:** Monitoring **50 target companies** averaging 20 open roles each (1,000 structured jobs + 50 hiring velocity summaries) costs only **$2.25 total** — and runs in a few seconds!

---

## Input Example

```json
{
  "targets": [
    "https://boards.greenhouse.io/anthropic",
    "https://jobs.ashbyhq.com/linear",
    "https://jobs.ashbyhq.com/polar"
  ],
  "keywordFilter": "AI, Security, Engineer",
  "remoteOnly": false,
  "maxJobsPerCompany": 100,
  "includeDescriptionText": false,
  "maxConcurrency": 8,
  "timeoutSecs": 15
}
```

---

## Output Examples (Dataset JSON)

### 1. Company Hiring Velocity Summary (`recordType: "company_hiring_summary"`)

```json
{
  "recordType": "company_hiring_summary",
  "companySlug": "linear",
  "atsProvider": "ashby",
  "boardUrl": "https://jobs.ashbyhq.com/linear",
  "scrapedAt": "2026-12-02T12:00:00Z",
  "status": "ok",
  "httpStatus": 200,
  "responseTimeMs": 295,
  "totalOpenRoles": 24,
  "matchedRolesCount": 14,
  "remoteRolesCount": 19,
  "remoteRatioPct": 79.2,
  "departmentBreakdown": {
    "engineering": 13,
    "aiMl": 4,
    "security": 1,
    "salesGtm": 5,
    "productDesign": 2,
    "other": 0
  },
  "compensationDisclosedCount": 18,
  "salaryMinUsd": 180000,
  "salaryMaxUsd": 295000,
  "hiringGrowthSignal": "active_ai_expansion",
  "nextStepEnrichment": {
    "domainEnricherActor": "outstanding_people_bgp/domain-tech-contact-enricher",
    "geoAuditorActor": "outstanding_people_bgp/geo-ai-readiness-auditor"
  }
}
```

### 2. Normalized Job Posting (`recordType: "job_posting"`)

```json
{
  "recordType": "job_posting",
  "companySlug": "linear",
  "atsProvider": "ashby",
  "jobId": "ashby-90123",
  "title": "Senior AI Systems Engineer",
  "department": "Engineering",
  "location": "Remote (US/EU)",
  "isRemote": true,
  "employmentType": "FullTime",
  "compensation": {
    "summary": "$210K – $270K",
    "minUsd": 210000,
    "maxUsd": 270000,
    "currency": "USD"
  },
  "postedAt": "2026-11-28T15:00:00Z",
  "applyUrl": "https://jobs.ashbyhq.com/linear/90123",
  "hiringSignals": {
    "isAiMlRole": true,
    "isSecurityRole": false,
    "isSalesGtmRole": false,
    "isEngineeringRole": true,
    "companyTotalOpenRoles": 24,
    "remoteRatio": 79.2
  }
}
```

---

## Complete B2B Lead Generation Trio (Clay / n8n / Apify MCP)

Combine our 3 zero-proxy Apify Actors into a single automated prospecting pipeline:

1. **[Website Tech Stack, Emails & Contacts Enricher](https://apify.com/outstanding_people_bgp/domain-tech-contact-enricher)** — Enrich 500 company domains to extract `detectedAts` (Greenhouse / Lever / Ashby), `careersPageUrl`, verified business emails, tech stack, and MX/DMARC signals.
2. **ATS Jobs & Hiring Signals API (This Actor)** — Feed discovered ATS boards straight in to spot companies actively hiring AI, Security, or GTM roles with real salary budgets (`hypergrowth_ai_expansion`).
3. **[GEO & AI Search Readiness Auditor](https://apify.com/outstanding_people_bgp/geo-ai-readiness-auditor)** — Audit those high-budget prospects for ChatGPT/Claude/Perplexity visibility and auto-generate a personalized `llms.txt` outreach hook!

### Connect via Apify MCP (`mcp.apify.com`)

```json
{
  "mcpServers": {
    "apify-ats-jobs-signals": {
      "url": "https://mcp.apify.com?actors=outstanding_people_bgp/ats-jobs-hiring-signals-api",
      "headers": {
        "Authorization": "Bearer YOUR_APIFY_TOKEN"
      }
    }
  }
}
```

---

## Ecosystem & Support

- **B2B Domain & Tech Stack Enricher (Actor #2)**: [https://apify.com/outstanding_people_bgp/domain-tech-contact-enricher](https://apify.com/outstanding_people_bgp/domain-tech-contact-enricher)
- **GEO & AI Search Readiness Auditor (Actor #1)**: [https://apify.com/outstanding_people_bgp/geo-ai-readiness-auditor](https://apify.com/outstanding_people_bgp/geo-ai-readiness-auditor)
- **Open-Source MCP Security CLI**: [AgentGuard CLI (hengfudev.xyz)](https://hengfudev.xyz/)
- **Support & Custom Integrations**: [support@hengfudev.xyz](mailto:support@hengfudev.xyz)
