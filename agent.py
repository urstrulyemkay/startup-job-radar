"""Startup Job Radar

Finds recently-funded startups that are actively hiring for senior roles —
without burning any LLM credits. Pure data engineering:

  1. Pull funding news from free RSS feeds (Entrackr + YourStory for India;
     configurable for any market)
  2. Parse deal titles → extract company, stage, amount, date
  3. One Apify LinkedIn search for senior PM / product leadership roles
  4. Cross-reference: funded company × open role = ranked match
  5. Write a markdown report with fit rationale

Usage:
  python agent.py --location India --stages seed,series_a --window 14 --top 10

Environment variables:
  APIFY_TOKEN              — required
  APIFY_LINKEDIN_ACTOR_ID  — optional
  RSS_URLS                 — comma-separated feed URLs (overrides defaults)
  TARGET_ROLES             — comma-separated role keywords to search
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urlencode

import httpx

APIFY_ACTOR = os.getenv("APIFY_LINKEDIN_ACTOR_ID", "curious_coder~linkedin-jobs-scraper")
APIFY_BASE  = "https://api.apify.com/v2"

DEFAULT_RSS = [
    ("entrackr",  "https://entrackr.com/rss"),
    ("yourstory", "https://yourstory.com/category/funding/feed"),
]

DEFAULT_ROLES = [
    "Group Product Manager", "Product Lead", "Lead Product Manager",
    "Director of Product", "Head of Product", "Principal Product Manager",
]

STAGE_PATTERNS = [
    ("pre-seed", re.compile(r"\bpre[\s-]?seed\b", re.I)),
    ("series_a", re.compile(r"\bseries\s*a\b", re.I)),
    ("series_b", re.compile(r"\bseries\s*b\b", re.I)),
    ("series_c", re.compile(r"\bseries\s*c\b", re.I)),
    ("seed",     re.compile(r"\bseed\s*(round|funding)?\b", re.I)),
]

MONEY_RE = re.compile(
    r"(\$\s?\d+(?:\.\d+)?\s*(?:Mn|Million|M|Bn|Billion|B)\b|"
    r"Rs\.?\s?\d[\d,]*\s*(?:Cr|Crore|Lakh|Mn|Million)\b)", re.I
)

VC_NOISE_RE = re.compile(
    r"(\blaunch(?:es|ed)?\b.{0,40}\bfund\b|\bfinal\s+close\b|\bcorpus\b|\bVC\s+fund\b)", re.I
)


def fetch_rss(url: str) -> list[dict]:
    r = httpx.get(url, headers={"User-Agent": "StartupJobRadar/1.0"}, timeout=10, follow_redirects=True)
    items = []
    for raw in re.findall(r"<item\b[^>]*>(.*?)</item>", r.text, re.S | re.I):
        def field(tag):
            m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", raw, re.S | re.I)
            if not m: return ""
            s = m.group(1).strip()
            if s.startswith("<![CDATA["): s = s[9:-3].strip()
            return unescape(s)
        items.append({"title": field("title"), "link": field("link"),
                      "description": re.sub(r"<[^>]+>", " ", field("description"))[:300],
                      "pub_date": field("pubDate")})
    return items


def parse_stage(text: str) -> str:
    for stage, pat in STAGE_PATTERNS:
        if pat.search(text): return stage
    return ""


def parse_company(title: str) -> str:
    t = re.sub(r"^Exclusive:\s*", "", title.strip(), flags=re.I)
    m = re.match(r"^(.+?)\s+(?:raises|raised|secures|bags|closes|gets)\b", t, re.I)
    if m: return m.group(1).strip()[:60]
    return t.split(" raises")[0][:60]


def parse_pub_date(s: str):
    if not s: return None
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except Exception: return None


def scrape_jobs(roles: list[str], location: str, count: int, token: str) -> list[dict]:
    keywords = " OR ".join(f'"{r}"' for r in roles)
    params = {"keywords": keywords, "location": location, "f_TPR": "r2592000", "sortBy": "DD"}
    url = "https://www.linkedin.com/jobs/search/?" + urlencode(params)
    endpoint = f"{APIFY_BASE}/acts/{APIFY_ACTOR}/run-sync-get-dataset-items?token={token}"
    print(f"Searching LinkedIn for {len(roles)} role types in {location}...", file=sys.stderr)
    r = httpx.post(endpoint, json={"urls": [url], "count": min(count, 50)}, timeout=240)
    r.raise_for_status()
    raw = r.json()
    return raw if isinstance(raw, list) else []


def norm_name(s: str) -> str:
    s = s.lower()
    s = re.sub(r"\b(pvt|private|ltd|limited|inc|technologies|labs)\b\.?", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def run(location: str, stages: list[str], window: int, top: int, jobs_count: int) -> str:
    token = os.environ.get("APIFY_TOKEN", "")
    if not token: sys.exit("APIFY_TOKEN not set")

    rss_sources = DEFAULT_RSS
    if os.getenv("RSS_URLS"):
        rss_sources = [("custom", u.strip()) for u in os.getenv("RSS_URLS").split(",")]

    roles = DEFAULT_ROLES
    if os.getenv("TARGET_ROLES"):
        roles = [r.strip() for r in os.getenv("TARGET_ROLES").split(",")]

    # 1. Fetch RSS
    print("Fetching funding RSS feeds...", file=sys.stderr)
    cutoff = datetime.now(timezone.utc) - timedelta(days=window)
    deals = []
    for src_name, src_url in rss_sources:
        try:
            items = fetch_rss(src_url)
            print(f"  {src_name}: {len(items)} items", file=sys.stderr)
            for item in items:
                if VC_NOISE_RE.search(item["title"]): continue
                stage = parse_stage(item["title"] + " " + item["description"])
                if not stage or stage not in stages: continue
                pub = parse_pub_date(item["pub_date"])
                if pub and pub < cutoff: continue
                company = parse_company(item["title"])
                if not company: continue
                amount = ""
                m = MONEY_RE.search(item["title"])
                if m: amount = m.group(0).strip()
                deals.append({"company": company, "stage": stage, "amount": amount,
                               "link": item["link"], "pub_date": pub, "pub_date_raw": item["pub_date"][:25]})
        except Exception as e:
            print(f"  {src_name} failed: {e}", file=sys.stderr)

    # Dedupe by company+stage
    seen, deduped = set(), []
    for d in deals:
        k = (norm_name(d["company"]), d["stage"])
        if k not in seen: seen.add(k); deduped.append(d)
    deals = deduped
    print(f"Found {len(deals)} fresh funding deals", file=sys.stderr)

    # 2. Scrape LinkedIn
    raw_jobs = scrape_jobs(roles, location, jobs_count, token)
    jobs = []
    for j in raw_jobs:
        if not isinstance(j, dict): continue
        def first(*keys):
            for k in keys:
                v = j.get(k)
                if isinstance(v, str) and v.strip(): return v.strip()
                if isinstance(v, dict):
                    n = v.get("name") or v.get("title")
                    if isinstance(n, str): return n.strip()
            return ""
        jobs.append({"title": first("title","jobTitle"), "company": first("companyName","company"),
                     "location": first("location"), "link": first("link","jobUrl"), "posted": first("postedAt")})
    jobs = [j for j in jobs if j["title"]]
    print(f"Scraped {len(jobs)} jobs", file=sys.stderr)

    # 3. Cross-reference
    by_norm = {}
    for j in jobs:
        k = norm_name(j["company"])
        if k: by_norm.setdefault(k, []).append(j)

    matched = []
    for d in deals:
        k = norm_name(d["company"])
        if not k or len(k) < 3: continue
        hits = by_norm.get(k, [])
        if hits: matched.append({**d, "jobs": hits, "score": len(hits) * 10 + (10 if d["stage"] in ("series_a","series_b") else 5)})

    matched.sort(key=lambda m: m["score"], reverse=True)
    matched_keys = {norm_name(m["company"]) for m in matched}
    unmatched = [d for d in deals if norm_name(d["company"]) not in matched_keys]

    # 4. Render markdown
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    lines = [f"# Startup Job Radar — {ts}", "",
             f"- Window: last {window} days", f"- Deals found: {len(deals)}",
             f"- Jobs scanned: {len(jobs)}", f"- Funding × open role matches: {len(matched)}", ""]

    for i, m in enumerate(matched[:top], 1):
        stage_label = {"pre-seed":"Pre-Seed","seed":"Seed","series_a":"Series A","series_b":"Series B","series_c":"Series C"}.get(m["stage"], m["stage"])
        lines += [f"## {i}. {m['company']} — {stage_label}",
                  f"**Funding:** {m['amount'] or 'undisclosed'} · {m.get('pub_date_raw','')[:16]}",
                  f"**Source:** {m['link']}", "", "**Open roles:**"]
        for j in m["jobs"]:
            lines.append(f"- {j['title']} — {j['location']} [{j['link']}]({j['link']})")
        lines += ["", "---", ""]

    if unmatched:
        lines += ["## Other recent raises (no open senior role detected)", ""]
        for d in unmatched[:15]:
            lines.append(f"- **{d['company']}** · {d['stage']} · {d.get('amount','')} · {d.get('pub_date_raw','')[:16]}")

    result = "\n".join(lines)
    out_dir = Path(os.getenv("OUTPUTS_DIR", "./outputs"))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{ts}-startup-radar.md"
    out_path.write_text(result)
    print(f"Saved → {out_path}", file=sys.stderr)
    return result


def main():
    parser = argparse.ArgumentParser(description="Find funded startups hiring for senior PM roles")
    parser.add_argument("--location", default="India")
    parser.add_argument("--stages",   default="seed,series_a,series_b",
                        help="Comma-separated stages (pre-seed,seed,series_a,series_b,series_c)")
    parser.add_argument("--window",   type=int, default=14, help="Days to look back (default: 14)")
    parser.add_argument("--top",      type=int, default=10, help="Max matches to show (default: 10)")
    parser.add_argument("--jobs",     type=int, default=40, help="Jobs to scrape (default: 40)")
    args = parser.parse_args()
    print(run(args.location, args.stages.split(","), args.window, args.top, args.jobs))


if __name__ == "__main__":
    main()
