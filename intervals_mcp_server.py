"""
intervals.icu MCP Server
========================
Exposes intervals.icu data as MCP tools for use in Claude / Cowork.

Installation:
  pip install mcp requests python-dotenv

Starting (manual testing):
  python intervals_mcp_server.py

Claude Desktop config (claude_desktop_config.json):
  {
    "mcpServers": {
      "intervals": {
        "command": "python",
        "args": ["C:/Tools/intervals/intervals_mcp_server.py"],
        "env": {
          "ICU_ATHLETE_ID": "...",
          "ICU_API_KEY": "..."
        }
      }
    }
  }
"""

import os
import sys
import json

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

# Import all existing logic from intervals_icu.py
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from intervals_icu import (
    get_athlete,
    get_activities,
    get_activity_detail,
    get_activity_streams,
    get_wellness,
    get_all_activity_details,
    generate_coach_report,
    fmt_dist, fmt_time, fmt_date, fmt_watts, fmt_pace,
    RUN_TYPES, RIDE_TYPES,
    ATHLETE_ID,
)

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("intervals-icu")


# ── Tool 1: Profile ──────────────────────────────────────────────────────────────

@mcp.tool()
def get_profile() -> str:
    """Get the athlete profile: name, FTP, weight, W/kg, max HR."""
    a = get_athlete()
    ftp    = a.get("ftp")
    weight = a.get("weight")
    wkg    = f"{ftp/weight:.2f}" if ftp and weight else "—"
    return json.dumps({
        "name":      a.get("name"),
        "ftp_w":     ftp,
        "weight_kg": weight,
        "wkg":       wkg,
        "hr_max":    a.get("max_hr"),
    }, ensure_ascii=False)


# ── Tool 2: Recent activities ────────────────────────────────────────────────────

@mcp.tool()
def get_recent_activities(days: int = 30, limit: int = 20) -> str:
    """
    Get a list of recent activities.
    days: number of days back (default 30)
    limit: maximum number of activities (default 20)
    For each activity returns: date, name, type, distance, time, HR, power, load.
    """
    activities = get_activities(days=days, limit=limit)
    result = []
    for a in activities:
        avg_w = a.get("icu_average_watts") or a.get("average_watts")
        result.append({
            "id":       a.get("id"),
            "date":     fmt_date(a.get("start_date_local")),
            "name":     a.get("name"),
            "type":     a.get("type"),
            "distance": fmt_dist(a.get("distance")),
            "time":     fmt_time(a.get("moving_time")),
            "avg_hr":   a.get("average_heartrate"),
            "power":    fmt_watts(avg_w) if avg_w else None,
            "load":     a.get("icu_training_load"),
            "elevation_gain_m": round(a.get("total_elevation_gain", 0)) or None,
        })
    return json.dumps(result, ensure_ascii=False)


# ── Tool 3: Activity detail ──────────────────────────────────────────────────────

@mcp.tool()
def get_activity(activity_id: str) -> str:
    """
    Get full detail for one activity, including zones, intervals and stream stats.
    activity_id: the activity ID (found via get_recent_activities)
    """
    from intervals_icu import compute_stream_stats

    detail  = get_activity_detail(activity_id)
    streams = []
    try:
        streams = get_activity_streams(activity_id)
        detail["_stream_stats"] = compute_stream_stats(streams, detail.get("type", ""))
    except Exception:
        detail["_stream_stats"] = {}

    atype = detail.get("type", "")
    avg_w = detail.get("icu_average_watts") or detail.get("average_watts")

    out = {
        "id":       activity_id,
        "date":     fmt_date(detail.get("start_date_local")),
        "name":     detail.get("name"),
        "type":     atype,
        "distance": fmt_dist(detail.get("distance")),
        "time":     fmt_time(detail.get("moving_time")),
        "elevation_gain_m": round(detail.get("total_elevation_gain", 0)) or None,
        "avg_hr":   detail.get("average_heartrate"),
        "hr_max":   detail.get("max_heartrate"),
        "load":     detail.get("icu_training_load"),
        "trimp":    detail.get("trimp"),
        "intensity_pct": detail.get("icu_intensity"),
        "calories": detail.get("calories"),
        "decoupling_pct": detail.get("decoupling"),
        "rpe":      detail.get("session_rpe"),
    }

    if atype in ("Run", "VirtualRun", "TrailRun"):
        out["pace"] = fmt_pace(detail.get("average_speed"))
        out["gap"]  = fmt_pace(detail.get("gap"))

    if avg_w:
        out["avg_power"] = fmt_watts(avg_w)
        out["np"]        = fmt_watts(detail.get("icu_weighted_avg_watts"))
        out["vi"]        = detail.get("icu_variability_index")
        out["ef"]        = detail.get("icu_efficiency_factor")

    hr_zones = detail.get("icu_hr_zone_times")
    if hr_zones:
        out["hr_zones"] = hr_zones

    p_zones = detail.get("icu_zone_times")
    if p_zones:
        out["power_zones"] = p_zones

    ss = detail.get("_stream_stats") or {}
    if ss:
        out["stream_stats"] = ss

    intervals = detail.get("icu_intervals") or []
    work = [iv for iv in intervals if iv.get("type") == "WORK"]
    if work:
        is_run = atype in RUN_TYPES
        out["intervals"] = []
        for iv in work:
            raw_cad = iv.get("average_cadence")
            cad = round(raw_cad * 2) if (raw_cad and is_run) else (round(raw_cad) if raw_cad else None)
            out["intervals"].append({
                "time":     fmt_time(iv.get("moving_time")),
                "distance": fmt_dist(iv.get("distance")),
                "avg_hr":   iv.get("average_heartrate"),
                "power":    fmt_watts(iv.get("average_watts")) if iv.get("average_watts") else None,
                "cadence_spm": cad,
                "zone":     iv.get("zone"),
                "label":    iv.get("label"),
            })

    return json.dumps(out, ensure_ascii=False)


# ── Tool 4: Wellness trend ───────────────────────────────────────────────────────

@mcp.tool()
def get_wellness_trend(days: int = 90) -> str:
    """
    Get wellness data: CTL/ATL/TSB (fitness/fatigue/form), HRV, resting HR, sleep, weight.
    days: number of days back (default 90)
    Returns the latest entries + current form.
    """
    wellness = get_wellness(days=days)

    # Current form (latest entry with CTL)
    fit_entries = [w for w in wellness if w and w.get("ctl")]
    current = {}
    if fit_entries:
        lat = fit_entries[-1]
        ctl = lat["ctl"]
        atl = lat.get("atl", 0)
        current = {
            "date": fmt_date(lat.get("id")),
            "ctl":  round(ctl, 1),
            "atl":  round(atl, 1),
            "tsb":  round(ctl - atl, 1),
        }

    # VO2max trend
    vo2_entries = [(w["id"][:10], w["vo2max"]) for w in wellness if w and w.get("vo2max")]
    vo2_trend = [{"date": d, "vo2max": v} for d, v in vo2_entries[-10:]]

    # Recent wellness (last 14 days)
    recent = []
    for w in [x for x in wellness if x][-14:]:
        recent.append({
            "date":      fmt_date(w.get("id")),
            "hrv":       w.get("hrv"),
            "resting_hr": w.get("restingHR"),
            "sleep_min": round(w["sleepSecs"] / 60) if w.get("sleepSecs") else None,
            "weight_kg": w.get("weight"),
            "ctl":       round(w["ctl"], 1) if w.get("ctl") else None,
            "atl":       round(w["atl"], 1) if w.get("atl") else None,
            "tsb":       round(w["ctl"] - w["atl"], 1) if w.get("ctl") and w.get("atl") else None,
        })

    return json.dumps({
        "current_form": current,
        "vo2max_trend": vo2_trend,
        "recent_wellness": recent,
    }, ensure_ascii=False)


# ── Tool 5: Coach report ─────────────────────────────────────────────────────────

@mcp.tool()
def get_coach_report(days: int = 30, sport: str = "all") -> str:
    """
    Generate a detailed coach report with per-session metrics.
    days: number of days back (default 30)
    sport: 'run', 'ride', or 'all' (default 'all')
    Includes cadence blocks, HR recovery, efficiency factor, wellness linking and CTL/TSB per session.
    """
    if sport == "run":
        type_filter = list(RUN_TYPES)
    elif sport == "ride":
        type_filter = list(RIDE_TYPES)
    else:
        type_filter = list(RUN_TYPES | RIDE_TYPES)

    activities = get_activities(days=days, limit=50)
    # Only fetch detail + streams for activity types the report actually
    # uses — skips strength/swim/etc. sessions that would be discarded anyway.
    activities = [a for a in activities if a.get("type") in type_filter]
    activities = get_all_activity_details(activities)
    wellness   = get_wellness(days=days + 14)

    report = generate_coach_report(activities, type_filter=type_filter, wellness=wellness)
    if not report:
        return json.dumps({"error": "Could not generate coach report (pandas not installed?)"})
    return json.dumps(report, ensure_ascii=False)


# ── Tool 6: Quick overview (summary) ─────────────────────────────────────────────

@mcp.tool()
def get_summary(days: int = 30) -> str:
    """
    Give a compact overview: profile + current form + activity list.
    Handy as a starting point for a conversation about your training.
    days: period in days (default 30)
    """
    athlete   = get_athlete()
    activities = get_activities(days=days, limit=30)
    wellness  = get_wellness(days=90)

    ftp    = athlete.get("ftp")
    weight = athlete.get("weight")

    fit_entries = [w for w in wellness if w and w.get("ctl")]
    form = {}
    if fit_entries:
        lat = fit_entries[-1]
        ctl = lat["ctl"]
        atl = lat.get("atl", 0)
        form = {"ctl": round(ctl, 1), "atl": round(atl, 1), "tsb": round(ctl - atl, 1)}

    acts = []
    for a in activities:
        avg_w = a.get("icu_average_watts") or a.get("average_watts")
        acts.append({
            "date":     fmt_date(a.get("start_date_local")),
            "name":     a.get("name"),
            "type":     a.get("type"),
            "distance": fmt_dist(a.get("distance")),
            "time":     fmt_time(a.get("moving_time")),
            "load":     a.get("icu_training_load"),
            "avg_hr":   a.get("average_heartrate"),
            "power":    fmt_watts(avg_w) if avg_w else None,
        })

    return json.dumps({
        "athlete": {
            "name":   athlete.get("name"),
            "ftp_w":  ftp,
            "wkg":    round(ftp / weight, 2) if ftp and weight else None,
            "hr_max": athlete.get("max_hr"),
        },
        "current_form": form,
        "activities": acts,
    }, ensure_ascii=False)


# ── Entrypoint ───────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run()
