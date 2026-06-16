# startup-job-radar

Finds recently-funded startups that are **actively hiring** for senior roles — without any LLM cost.

Pure data engineering:
1. Pulls funding news from free RSS feeds (Entrackr + YourStory by default)
2. Parses deal titles → extracts company, stage, funding amount, date
3. Searches LinkedIn for open senior PM / product leadership roles via Apify
4. Cross-references: funded company × open role = ranked match list

The insight: a startup that just raised Series A is under pressure to ship. They're hiring senior product people now, not in 3 months. Getting in early matters.

## Quickstart

```bash
git clone https://github.com/urstrulyemkay/startup-job-radar
cd startup-job-radar
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set APIFY_TOKEN
```

```bash
python agent.py --location India --stages seed,series_a --window 14 --top 10
```

## Output

A markdown report with matches ranked by signal strength:

```markdown
# Startup Job Radar — 20240615-143022

- Window: last 14 days
- Deals found: 23
- Jobs scanned: 40
- Funding × open role matches: 5

## 1. Mintifi — Series B
**Funding:** $50Mn · 2024-06-12
**Source:** https://entrackr.com/...

**Open roles:**
- Group Product Manager — Bengaluru [link]
- Lead Product Manager — Remote [link]
```

## Configuration

| Variable | Required | Description |
|----------|----------|-------------|
| `APIFY_TOKEN` | Yes | Apify API key (free tier: $5/month) |
| `RSS_URLS` | No | Comma-separated RSS feeds to override defaults |
| `TARGET_ROLES` | No | Comma-separated role keywords to search |
| `OUTPUTS_DIR` | No | Default: `./outputs` |

## CLI options

```
--location    Location for LinkedIn search (default: India)
--stages      Comma-separated: pre-seed,seed,series_a,series_b,series_c
--window      Days to look back for funding news (default: 14)
--top         Max matches to show (default: 10)
--jobs        LinkedIn jobs to scrape (default: 40)
```

## Adapting for other markets

Set `RSS_URLS` to point at funding feeds for your market (TechCrunch, Sifted, etc.) and `TARGET_ROLES` to adjust seniority or function.

## License

MIT
