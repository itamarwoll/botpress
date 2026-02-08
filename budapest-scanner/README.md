# Budapest Property Scanner

A multi-source property scouting system for Budapest districts V, VI and VII. Designed to help an acquisition team find residential properties priced below market with high potential for value-add renovation.

## What It Does

1. **Crawls** Hungarian real estate portals for sale listings in Budapest's inner districts
2. **Normalizes** listing data (price, area, rooms, location) into a local SQLite database
3. **Computes market baselines** per district using median price/m² from collected data
4. **Classifies property condition** via listing photos (Pillow-based image heuristics) and text keywords
5. **Estimates renovation cost and duration** for three finish levels (basic, mid, high)
6. **Scores and ranks** all listings by a composite deal score combining discount, uplift potential, condition and freshness
7. **Outputs reports** to console, CSV and JSON

## Supported Portals

| Portal | Status | Notes |
|--------|--------|-------|
| **otthonterkep.hu** | Active | Server-rendered HTML, fully functional |
| **ingatlan.com** | Ready (blocked) | Cloudflare 403 from server IPs; works from residential IPs |
| **realestatehungary.hu** | Ready (blocked) | Cloudflare 403 from server IPs; works from residential IPs |
| **ingatlanbazar.hu** | Ready (SPA) | Client-side Angular app; needs headless browser |

The architecture is modular: each portal is a separate scraper class inheriting from `BaseSource`. Adding a new source requires implementing a single `_fetch_page` method.

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Full run (crawl + analyze + report)
python main.py

# Skip image analysis (faster)
python main.py --no-images

# Only re-score existing data (no crawling)
python main.py --report-only

# Crawl a specific source only
python main.py --sources otthonterkep

# Show top 50 deals
python main.py --top 50
```

## Configuration

All parameters are in `config.py` and can be overridden via environment variables:

| Parameter | Env Var | Default | Description |
|-----------|---------|---------|-------------|
| Target districts | — | 5, 6, 7 | Budapest districts to scan |
| Min area | `BP_MIN_AREA` | 20 m² | Minimum apartment size |
| Max area | `BP_MAX_AREA` | 300 m² | Maximum apartment size |
| Min price | `BP_MIN_PRICE` | 10M HUF | Minimum asking price |
| Max price | `BP_MAX_PRICE` | 250M HUF | Maximum asking price |
| Request delay | `BP_DELAY` | 2.0s | Politeness delay between requests |
| Max pages | `BP_MAX_PAGES` | 50 | Max pages to crawl per source |
| Baseline min | `BP_BASELINE_MIN` | 3 | Min listings for a valid baseline |
| Discount threshold | `BP_DISCOUNT_THRESH` | 15% | Flag listings below this discount |
| Log level | `BP_LOG_LEVEL` | INFO | Python logging level |

## Web Dashboard

The scanner includes a Flask-based web dashboard for property scouts.

```bash
# Start the web UI
python web/app.py

# The dashboard opens at http://localhost:3000
```

### Features

- **Market overview** — stats cards showing total listings, per-district counts, and median price/m² baselines
- **Deals table** — all scored listings with color-coded score pills, discount percentages, condition indicators, NEW/PRICE DROP badges
- **Filtering** — filter by district, minimum score, maximum price, minimum area, condition; sort by score, discount, price, or area
- **Property detail** — modal view with full property info, renovation cost estimates for all three finish levels, price history
- **Scout workflow** — star promising properties, dismiss irrelevant ones, add notes per listing; all persisted across sessions
- **Scan trigger** — launch a new crawl directly from the dashboard with real-time status polling

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/stats` | Market overview (totals, baselines, scan status) |
| `GET` | `/api/deals` | Scored listings with query-param filters |
| `GET` | `/api/property/<id>` | Full property detail with price history |
| `POST` | `/api/scout/<id>` | Save star/dismiss/notes for a listing |
| `POST` | `/api/scan` | Trigger a background crawl |
| `GET` | `/api/scan/status` | Poll scan progress |

## Project Structure

```
budapest-scanner/
├── main.py                 # CLI entry point – runs the full pipeline
├── config.py               # Central configuration (filters, costs, weights)
├── requirements.txt        # Python dependencies
├── sources/                # Portal scrapers
│   ├── base.py             # Abstract base class with shared logic
│   ├── registry.py         # Source discovery and instantiation
│   ├── otthonterkep.py     # otthonterkep.hu scraper (active)
│   ├── ingatlan.py         # ingatlan.com scraper (Cloudflare-blocked)
│   ├── realestate_hungary.py  # realestatehungary.hu scraper (blocked)
│   └── ingatlanbazar.py    # ingatlanbazar.hu scraper (SPA, needs browser)
├── storage/                # Data persistence
│   ├── database.py         # SQLite operations, upsert, price history
│   └── models.py           # RawListing and StoredListing dataclasses
├── analysis/               # Market analysis modules
│   ├── market_baseline.py  # District-level price/m² baselines
│   ├── image_analyzer.py   # Image-based condition classification
│   ├── renovation.py       # Renovation cost and duration model
│   └── scoring.py          # Composite deal scoring
├── reporting/              # Output generation
│   └── reporter.py         # Console, CSV and JSON reports
├── web/                    # Web dashboard
│   ├── app.py              # Flask backend with API endpoints
│   └── templates/
│       └── dashboard.html  # Single-page scout dashboard
└── data/                   # Runtime data (created automatically)
    ├── listings.db          # SQLite database
    ├── scout_data.json      # Scout workflow data (stars, notes)
    ├── reports/             # Generated CSV and JSON reports
    └── images/              # Cached listing images
```

## Renovation Cost Model

Costs are per-square-metre estimates for Budapest (2024–2025 rates) depending on current condition and target finish:

| Target \ Current | Poor | Basic | Mid | High |
|------------------|------|-------|-----|------|
| **Basic finish** | 180K | 60K | 20K | 0 |
| **Mid finish** | 280K | 160K | 80K | 20K |
| **High finish** | 450K | 320K | 200K | 80K |

Duration scales with area. Base weeks range from 4–18 depending on scope, with ~0.5 extra weeks per 10 m² above 50 m².

## Deal Score

The composite score (0–100) combines five weighted signals:

| Signal | Weight | Description |
|--------|--------|-------------|
| Discount vs. baseline | 30% | How far below the district median price/m² |
| Expected uplift | 35% | (Target value after reno) − purchase − reno cost |
| Condition signal | 15% | Better condition or deep-discount gut reno plays |
| Freshness | 10% | Bonus for listings first seen within 48 hours |
| Price drop | 10% | Bonus for recent price reductions |

## Scheduled Operation

The scanner is designed for periodic runs. Each run:
- Discovers new listings and updates existing ones
- Tracks price changes over time
- Detects cross-source duplicates via address/area fingerprinting
- Accumulates data to improve baseline accuracy

To run on a schedule (e.g. every 2 hours via cron):
```
0 */2 * * * cd /path/to/budapest-scanner && python main.py --no-images >> /var/log/scanner.log 2>&1
```

## Extending

**Adding a new portal:**
1. Create `sources/your_portal.py` with a class inheriting `BaseSource`
2. Implement `_fetch_page(district, page)` yielding `RawListing` objects
3. Register it in `sources/registry.py`

**Adjusting renovation costs:** Edit the cost tables in `config.py`

**Adjusting scoring weights:** Modify `SCORE_WEIGHT_*` in `config.py` or via env vars
