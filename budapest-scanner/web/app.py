"""
Flask web application for the Budapest Property Scanner.

Provides a dashboard UI for the property scouting team.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template, request

# Ensure project root is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis.market_baseline import compute_baselines, compute_discount, get_baseline_for_listing
from analysis.renovation import estimate_all_levels, compute_uplift, FINISH_LEVELS
from analysis.image_analyzer import classify_condition, CONDITION_UNKNOWN
from analysis.scoring import score_listings
from storage.database import Database

logger = logging.getLogger(__name__)

app = Flask(__name__, template_folder="templates", static_folder="static")

# Global state for scan status
_scan_lock = threading.Lock()
_scan_status = {"running": False, "last_run": None, "message": ""}

# ---------------------------------------------------------------------------
# Database helper
# ---------------------------------------------------------------------------

def get_db() -> Database:
    db = Database()
    db.open()
    return db


# ---------------------------------------------------------------------------
# Routes — Pages
# ---------------------------------------------------------------------------

@app.route("/")
def dashboard():
    return render_template("dashboard.html")


# ---------------------------------------------------------------------------
# Routes — API
# ---------------------------------------------------------------------------

@app.route("/api/stats")
def api_stats():
    """Return summary statistics for the dashboard header."""
    db = get_db()
    try:
        total = db.get_listing_count()
        by_source = db.get_listing_count_by_source()
        by_district = {}
        for d in config.TARGET_DISTRICTS:
            rows = db.get_listings_for_district(d)
            by_district[str(d)] = len(rows)

        baselines = compute_baselines(db)
        bl_data = {}
        for d, bl in baselines.items():
            bl_data[str(d)] = {
                "count": bl.count,
                "median": round(bl.median_price_per_sqm),
                "p25": round(bl.p25_price_per_sqm),
                "p75": round(bl.p75_price_per_sqm),
                "min": round(bl.min_price_per_sqm),
                "max": round(bl.max_price_per_sqm),
            }

        return jsonify({
            "total_listings": total,
            "by_source": by_source,
            "by_district": by_district,
            "baselines": bl_data,
            "scan_status": _scan_status,
        })
    finally:
        db.close()


@app.route("/api/deals")
def api_deals():
    """Return scored and ranked listings."""
    db = get_db()
    try:
        baselines = compute_baselines(db)
        scored = score_listings(db, baselines, analyze_images=False)

        # Filters from query params
        district = request.args.get("district", type=int)
        min_score = request.args.get("min_score", type=float, default=0)
        min_discount = request.args.get("min_discount", type=float)
        max_price = request.args.get("max_price", type=int)
        min_area = request.args.get("min_area", type=float)
        condition = request.args.get("condition")
        starred_only = request.args.get("starred") == "true"
        sort_by = request.args.get("sort", default="score")

        # Load scout data (stars, dismissed, notes)
        scout_data = _load_scout_data()

        results = []
        for s in scored:
            # Apply filters
            if district and s.district != district:
                continue
            if s.deal_score < min_score:
                continue
            if min_discount and (s.discount_pct or 0) < min_discount:
                continue
            if max_price and s.price_huf and s.price_huf > max_price:
                continue
            if min_area and s.area_sqm and s.area_sqm < min_area:
                continue
            if condition and s.condition_class != condition:
                continue

            lid = str(s.id)
            sd = scout_data.get(lid, {})

            if sd.get("dismissed"):
                continue
            if starred_only and not sd.get("starred"):
                continue

            results.append({
                "id": s.id,
                "source": s.source,
                "native_id": s.native_id,
                "url": s.url,
                "title": s.title,
                "district": s.district,
                "address": s.address,
                "area_sqm": s.area_sqm,
                "rooms": s.rooms,
                "price_huf": s.price_huf,
                "price_per_sqm": s.price_per_sqm,
                "building_type": s.building_type,
                "condition_text": s.condition_text,
                "condition_class": s.condition_class,
                "condition_confidence": round(s.condition_confidence, 2),
                "baseline_per_sqm": round(s.baseline_price_per_sqm),
                "discount_pct": s.discount_pct,
                "reno": {
                    "basic": {"cost": s.reno_basic_cost, "weeks": s.reno_basic_weeks},
                    "mid": {"cost": s.reno_mid_cost, "weeks": s.reno_mid_weeks},
                    "high": {"cost": s.reno_high_cost, "weeks": s.reno_high_weeks},
                },
                "uplift": {
                    "basic": s.uplift_basic,
                    "mid": s.uplift_mid,
                    "high": s.uplift_high,
                },
                "best_uplift": s.best_uplift,
                "best_uplift_level": s.best_uplift_level,
                "deal_score": s.deal_score,
                "is_new": s.is_new,
                "has_price_drop": s.has_price_drop,
                "starred": sd.get("starred", False),
                "notes": sd.get("notes", ""),
            })

        # Sort
        if sort_by == "price":
            results.sort(key=lambda x: x["price_huf"] or 0)
        elif sort_by == "price_sqm":
            results.sort(key=lambda x: x["price_per_sqm"] or 0)
        elif sort_by == "discount":
            results.sort(key=lambda x: -(x["discount_pct"] or 0))
        elif sort_by == "area":
            results.sort(key=lambda x: -(x["area_sqm"] or 0))
        elif sort_by == "uplift":
            results.sort(key=lambda x: -(x["best_uplift"] or 0))
        # default: already sorted by score desc

        return jsonify({"deals": results, "total": len(results)})
    finally:
        db.close()


@app.route("/api/property/<int:listing_id>")
def api_property(listing_id: int):
    """Return full detail for a single property."""
    db = get_db()
    try:
        row = db.conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404

        history = db.get_price_history(listing_id)
        scout_data = _load_scout_data()
        sd = scout_data.get(str(listing_id), {})

        image_urls = json.loads(row["image_urls"]) if row["image_urls"] else []

        return jsonify({
            "id": row["id"],
            "source": row["source"],
            "native_id": row["native_id"],
            "url": row["url"],
            "title": row["title"],
            "description": row["description"],
            "district": row["district"],
            "address": row["address"],
            "sub_area": row["sub_area"],
            "price_huf": row["price_huf"],
            "area_sqm": row["area_sqm"],
            "rooms": row["rooms"],
            "price_per_sqm": row["price_per_sqm"],
            "building_type": row["building_type"],
            "floor": row["floor"],
            "year_built": row["year_built"],
            "condition_text": row["condition_text"],
            "heating": row["heating"],
            "balcony": bool(row["balcony"]),
            "elevator": bool(row["elevator"]),
            "image_urls": image_urls,
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
            "condition_class": row["condition_class"],
            "price_history": [{"price": h["price_huf"], "date": h["recorded_at"]} for h in history],
            "starred": sd.get("starred", False),
            "notes": sd.get("notes", ""),
        })
    finally:
        db.close()


@app.route("/api/scout/<int:listing_id>", methods=["POST"])
def api_scout_action(listing_id: int):
    """Save scout actions: star, dismiss, notes."""
    data = request.get_json() or {}
    scout_data = _load_scout_data()
    lid = str(listing_id)

    if lid not in scout_data:
        scout_data[lid] = {}

    if "starred" in data:
        scout_data[lid]["starred"] = bool(data["starred"])
    if "dismissed" in data:
        scout_data[lid]["dismissed"] = bool(data["dismissed"])
    if "notes" in data:
        scout_data[lid]["notes"] = str(data["notes"])

    _save_scout_data(scout_data)
    return jsonify({"ok": True})


@app.route("/api/scan", methods=["POST"])
def api_trigger_scan():
    """Trigger a new scan in the background."""
    if _scan_status["running"]:
        return jsonify({"error": "Scan already in progress"}), 409

    def _run_scan():
        _scan_status["running"] = True
        _scan_status["message"] = "Scanning..."
        try:
            result = subprocess.run(
                [sys.executable, "main.py", "--no-images"],
                capture_output=True, text=True, timeout=600,
                cwd=str(Path(__file__).resolve().parent.parent),
            )
            _scan_status["message"] = f"Scan complete (exit {result.returncode})"
            _scan_status["last_run"] = datetime.now(timezone.utc).isoformat()
        except subprocess.TimeoutExpired:
            _scan_status["message"] = "Scan timed out after 10 minutes"
        except Exception as e:
            _scan_status["message"] = f"Scan error: {e}"
        finally:
            _scan_status["running"] = False

    threading.Thread(target=_run_scan, daemon=True).start()
    return jsonify({"ok": True, "message": "Scan started"})


@app.route("/api/scan/status")
def api_scan_status():
    return jsonify(_scan_status)


# ---------------------------------------------------------------------------
# Scout data persistence (simple JSON file)
# ---------------------------------------------------------------------------

_SCOUT_FILE = config.DATA_DIR / "scout_data.json"


def _load_scout_data() -> dict:
    if _SCOUT_FILE.exists():
        try:
            return json.loads(_SCOUT_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_scout_data(data: dict) -> None:
    _SCOUT_FILE.write_text(json.dumps(data, indent=2))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Budapest Scanner Web UI")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format=config.LOG_FORMAT)
    print(f"\n  Budapest Property Scanner UI")
    print(f"  http://localhost:{args.port}\n")
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
