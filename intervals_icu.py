"""
intervals.icu — local Python connector
=======================================
Usage:
  1. pip install requests python-dotenv
  2. Create a .env file (see below) or fill in the constants directly
  3. python intervals_icu.py

.env contents:
  ICU_ATHLETE_ID=iXXXXX
  ICU_API_KEY=your_api_key
"""

import os
import sys
import requests
from datetime import datetime, timedelta
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass  # dotenv optional

try:
    import pandas as pd
except ImportError:
    pd = None

# ── Configuration ────────────────────────────────────────────────────────────────
ATHLETE_ID  = os.getenv("ICU_ATHLETE_ID", "")   # e.g. i12345
API_KEY     = os.getenv("ICU_API_KEY", "")
BASE_URL    = "https://intervals.icu/api/v1"

# ── Auth helpers ────────────────────────────────────────────────────────────────
def _auth_header(api_key: str) -> dict:
    token = b64encode(f"API_KEY:{api_key}".encode()).decode()
    return {"Authorization": f"Basic {token}"}

def _get(endpoint: str, params: dict = None, timeout: int = 20):
    url = f"{BASE_URL}/{endpoint}"
    resp = requests.get(url, headers=_auth_header(API_KEY), params=params or {}, timeout=timeout)
    if not resp.ok:
        raise requests.HTTPError(
            f"{resp.status_code} {resp.reason} — URL: {resp.url}",
            response=resp,
        )
    return resp.json()

# ── Fetching data ────────────────────────────────────────────────────────────────
def get_athlete() -> dict:
    """Basic athlete info."""
    return _get(f"athlete/{ATHLETE_ID}")

def get_activities(days: int = 30, limit: int = 20) -> list:
    """Recent activities, defaults to the last 30 days."""
    oldest = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    return _get(f"athlete/{ATHLETE_ID}/activities", {
        "oldest": oldest,
        "limit": limit,
    })

def get_activity_detail(activity_id: str) -> dict:
    """Full activity data including detected intervals."""
    return _get(f"activity/{activity_id}", {"intervals": "true"})

def get_activity_streams(activity_id: str) -> list:
    """Per-second time-series data: cadence, HR, power, speed, altitude."""
    return _get(f"activity/{activity_id}/streams")

def compute_stream_stats(streams_list: list, activity_type: str) -> dict:
    """Computes cadence distribution, pace variation and power stats from time-series data."""
    raw = {s["type"]: [v for v in s.get("data", []) if v is not None] for s in streams_list}
    stats = {}

    # ── Cadence ──────────────────────────────────────────────────────────────
    is_run = activity_type in ("Run", "VirtualRun", "TrailRun")
    # FIT files store running cadence as strides/min (per leg); ×2 = total spm
    cad_raw = [c for c in raw.get("cadence", []) if c > 0]
    cad = [c * 2 for c in cad_raw] if is_run else cad_raw
    if cad:
        mean_c = sum(cad) / len(cad)
        stats["cadence_avg"] = mean_c
        stats["cadence_min"] = min(cad)
        stats["cadence_max"] = max(cad)
        n = len(cad)
        if is_run:
            bands = [("<160",   lambda c: c < 160),
                     ("160-170",lambda c: 160 <= c < 170),
                     ("170-180",lambda c: 170 <= c < 180),
                     (">180",   lambda c: c >= 180)]
        else:
            bands = [("<70",   lambda c: c < 70),
                     ("70-80", lambda c: 70 <= c < 80),
                     ("80-90", lambda c: 80 <= c < 90),
                     ("90-100",lambda c: 90 <= c < 100),
                     (">100",  lambda c: c >= 100)]
        stats["cadence_dist"] = {label: sum(1 for c in cad if fn(c)) / n
                                 for label, fn in bands}

    # ── Pace variation (velocity_smooth) ──────────────────────────────────────
    # Filter out standstill and GPS noise (< 1.0 m/s ≈ 3.6 km/h)
    vel = [v for v in raw.get("velocity_smooth", []) if v > 1.0]
    if len(vel) > 1:
        mean_v = sum(vel) / len(vel)
        variance = sum((v - mean_v) ** 2 for v in vel) / len(vel)
        stats["pace_cv"] = (variance ** 0.5 / mean_v) * 100  # coefficient of variation %

    # ── Power ────────────────────────────────────────────────────────────────
    watts = [w for w in raw.get("watts", []) if w > 0]
    if watts:
        mean_w = sum(watts) / len(watts)
        stats["watts_avg"] = mean_w
        stats["watts_max"] = max(watts)
        variance_w = sum((w - mean_w) ** 2 for w in watts) / len(watts)
        stats["watts_stdev"] = variance_w ** 0.5

    return stats


def _fetch_detail_and_streams(activity_id: str) -> dict:
    try:
        detail = get_activity_detail(activity_id)
    except Exception:
        return {"id": activity_id, "_stream_stats": {}, "_streams": []}
    try:
        streams = get_activity_streams(activity_id)
        detail["_stream_stats"] = compute_stream_stats(streams, detail.get("type", ""))
        detail["_streams"] = streams
    except Exception:
        detail["_stream_stats"] = {}
        detail["_streams"] = []
    return detail

def get_all_activity_details(activities: list, max_workers: int = 6) -> list:
    """Fetches detail + streams for all activities, in parallel."""
    results = {}
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        future_to_id = {ex.submit(_fetch_detail_and_streams, a["id"]): a["id"] for a in activities}
        for future in as_completed(future_to_id):
            act_id = future_to_id[future]
            results[act_id] = future.result()
    return [results[a["id"]] for a in activities]

def get_wellness(days: int = 90) -> list:
    """Wellness data including CTL/ATL (ctl/atl), HRV, resting HR, sleep, weight."""
    oldest = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    newest = datetime.now().strftime("%Y-%m-%d")
    return _get(f"athlete/{ATHLETE_ID}/wellness", {
        "oldest": oldest,
        "newest": newest,
    })

# ── Formatting ──────────────────────────────────────────────────────────────────
def fmt_dist(meters) -> str:
    if not meters:
        return "—"
    return f"{meters/1000:.1f} km"

def fmt_time(seconds) -> str:
    if not seconds:
        return "—"
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    s = rem % 60
    if h:
        return f"{h}h{m:02d}"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"

def fmt_date(iso_str) -> str:
    if not iso_str:
        return "—"
    return iso_str[:10]

def fmt_watts(w) -> str:
    return f"{round(w)} W" if w else "—"

def fmt_pace(mps) -> str:
    """Meters/sec to min:sec/km."""
    if not mps:
        return "—"
    sec_per_km = 1000 / mps
    m, s = divmod(int(sec_per_km), 60)
    return f"{m}:{s:02d}/km"

def fmt_zone_times(zone_times: list) -> str:
    if not zone_times:
        return "—"
    parts = []
    for i, entry in enumerate(zone_times, 1):
        if isinstance(entry, dict):          # new API format: {"id": "Z1", "secs": 145}
            label = entry.get("id", f"Z{i}")
            secs  = entry.get("secs", 0)
        else:                                # old format: [int, int, ...]
            label = f"Z{i}"
            secs  = entry
        if secs:
            parts.append(f"{label} {fmt_time(secs)}")
    return "  ".join(parts) if parts else "—"

def fmt_val(v, unit="", decimals=1) -> str:
    if v is None:
        return "—"
    return f"{round(v, decimals)}{unit}"

# ── Reporting ──────────────────────────────────────────────────────────────────
def print_profile(a: dict):
    name    = a.get("name", "Unknown")
    ftp     = a.get("ftp")
    weight  = a.get("weight")
    wkg     = f"{ftp/weight:.2f}" if ftp and weight else "—"
    print(f"\n{'='*55}")
    print(f"  Athlete: {name}")
    print(f"  FTP    : {ftp or '—'} W")
    print(f"  Weight : {weight or '—'} kg")
    print(f"  W/kg   : {wkg}")
    print(f"  HR max : {a.get('max_hr', '—')} bpm")
    print(f"{'='*55}\n")

def print_fitness(wellness: list):
    entries = [w for w in wellness if w and w.get("ctl")]
    if not entries:
        print("  No fitness data found.\n")
        return
    latest = entries[-1]
    ctl = latest["ctl"]
    atl = latest.get("atl", 0)
    print(f"  Date    : {fmt_date(latest.get('id'))}")
    print(f"  CTL     : {round(ctl, 1)}")
    print(f"  ATL     : {round(atl, 1)}")
    print(f"  TSB     : {round(ctl - atl, 1)}")
    print()


def print_activity_detail(a: dict):
    sep = "─" * 65
    name  = (a.get("name") or "—")
    atype = a.get("type") or "—"
    date  = fmt_date(a.get("start_date_local"))
    print(f"\n  {sep}")
    print(f"  {name}  [{atype}  {date}]")
    print(f"  {sep}")

    # ── Basic figures ────────────────────────────────────────────────────────
    cols = [
        ("Distance",      fmt_dist(a.get("distance"))),
        ("Time",          fmt_time(a.get("moving_time"))),
        ("Elev. gain",    fmt_val(a.get("total_elevation_gain"), " m", 0)),
        ("Elev. loss",    fmt_val(a.get("total_elevation_loss"), " m", 0)),
    ]
    _print_cols(cols)

    # ── Heart rate ───────────────────────────────────────────────────────────
    hr_cols = [
        ("Avg HR",   fmt_val(a.get("average_heartrate"), " bpm", 0)),
        ("Max HR",   fmt_val(a.get("max_heartrate"), " bpm", 0)),
        ("Cadence",  fmt_val(a.get("average_cadence"), " rpm", 0)),
    ]
    _print_cols(hr_cols)

    # ── Training load ────────────────────────────────────────────────────────
    load_cols = [
        ("Load",      fmt_val(a.get("icu_training_load"), "", 0)),
        ("TRIMP",     fmt_val(a.get("trimp"), "", 1)),
        ("Intensity", fmt_val(a.get("icu_intensity"), "%", 0)),
        ("Calories",  fmt_val(a.get("calories"), " kcal", 0)),
    ]
    _print_cols(load_cols)

    # ── Running specific ─────────────────────────────────────────────────────
    if atype in ("Run", "VirtualRun", "TrailRun"):
        run_cols = [
            ("Pace",      fmt_pace(a.get("average_speed"))),
            ("GAP",       fmt_pace(a.get("gap"))),
            ("Stride len", fmt_val(
                a.get("average_stride") and a.get("average_stride") * 100, " cm", 0)),
        ]
        _print_cols(run_cols)

    # ── Cycling specific ──────────────────────────────────────────────────────
    avg_w = a.get("icu_average_watts") or a.get("average_watts")
    np_w  = a.get("icu_weighted_avg_watts")
    if avg_w or np_w:
        power_cols = [
            ("Avg power", fmt_watts(avg_w)),
            ("NP",        fmt_watts(np_w)),
            ("VI",        fmt_val(a.get("icu_variability_index"), "", 2)),
            ("EF",        fmt_val(a.get("icu_efficiency_factor"), "", 2)),
        ]
        _print_cols(power_cols)

    # ── Zones ─────────────────────────────────────────────────────────────────
    hr_zone_times = a.get("icu_hr_zone_times")
    if hr_zone_times:
        print(f"  HR zones : {fmt_zone_times(hr_zone_times)}")

    p_zone_times = a.get("icu_zone_times")
    if p_zone_times:
        print(f"  Power zones : {fmt_zone_times(p_zone_times)}")

    # ── Other ─────────────────────────────────────────────────────────────────
    decoupling = a.get("decoupling")
    rpe        = a.get("session_rpe")
    device     = a.get("device_name")
    extra = []
    if decoupling is not None:
        extra.append(("Decoupling", fmt_val(decoupling, "%", 1)))
    if rpe:
        extra.append(("RPE", fmt_val(rpe / 10, "", 1)))
    if device:
        extra.append(("Device", device))
    if extra:
        _print_cols(extra)

    # ── Stream analysis ──────────────────────────────────────────────────────
    ss = a.get("_stream_stats") or {}
    if ss:
        cad_dist = ss.get("cadence_dist")
        if cad_dist:
            cad_avg = ss.get("cadence_avg", 0)
            dist_str = "  ".join(
                f"{band}: {round(pct * 100)}%"
                for band, pct in cad_dist.items() if pct > 0.01
            )
            print(f"  Cadence distribution (avg {round(cad_avg)} spm): {dist_str}")

        pace_cv = ss.get("pace_cv")
        if pace_cv is not None:
            label = "constant" if pace_cv < 10 else "variable" if pace_cv < 22 else "highly variable"
            print(f"  Pace variation : CV={round(pace_cv, 1)}% ({label})")

        if atype in ("Run", "VirtualRun", "TrailRun") and ss.get("watts_avg"):
            w_avg = ss["watts_avg"]
            w_max = ss["watts_max"]
            w_sd  = ss.get("watts_stdev", 0)
            print(f"  Running power  : avg {round(w_avg)} W  max {round(w_max)} W  SD {round(w_sd)} W")

    # ── Intervals ────────────────────────────────────────────────────────────
    intervals = a.get("icu_intervals") or []
    work = [iv for iv in intervals if iv.get("type") == "WORK"]
    if work:
        is_run = atype in ("Run", "VirtualRun", "TrailRun")
        print(f"\n  Intervals ({len(work)}):")
        hdr = f"  {'#':<4}{'Time':<10}{'Dist':<10}{'AvgHR':<10}{'AvgW':<9}{'Cadence':<10}{'Stride':<8}{'Z':<4}Label"
        print(f"  {'-'*78}")
        print(hdr)
        print(f"  {'-'*78}")
        for idx, iv in enumerate(work, 1):
            iv_time  = fmt_time(iv.get("moving_time"))
            iv_dist  = fmt_dist(iv.get("distance"))
            iv_hr    = fmt_val(iv.get("average_heartrate"), " bpm", 0)
            iv_w     = fmt_watts(iv.get("average_watts"))
            raw_cad  = iv.get("average_cadence")
            iv_cad   = fmt_val(raw_cad * 2 if (raw_cad and is_run) else raw_cad, " spm", 0)
            stride   = iv.get("average_stride")
            iv_step  = fmt_val(stride * 100 if stride else None, " cm", 0)
            iv_zone  = f"Z{iv.get('zone', '?')}"
            iv_label = iv.get("label") or ""
            print(f"  {idx:<4}{iv_time:<10}{iv_dist:<10}{iv_hr:<10}{iv_w:<9}{iv_cad:<10}{iv_step:<8}{iv_zone:<4}{iv_label}")

def _print_cols(cols: list, col_width: int = 20):
    """Print label-value pairs in columns of col_width characters."""
    line_label = "  "
    line_value = "  "
    for label, value in cols:
        line_label += f"{label:<{col_width}}"
        line_value += f"{value:<{col_width}}"
    print(line_label.rstrip())
    print(line_value.rstrip())

def print_fitness_section(wellness: list):
    entries = [w for w in wellness if w and w.get("ctl")]
    if not entries:
        print("  No fitness data found.\n")
        return
    latest = entries[-1]
    ctl = latest["ctl"]
    atl = latest.get("atl", 0)
    cols = [
        ("Date", fmt_date(latest.get("id"))),
        ("CTL",  str(round(ctl, 1))),
        ("ATL",  str(round(atl, 1))),
        ("TSB",  str(round(ctl - atl, 1))),
    ]
    _print_cols(cols)

    vo2_entries = [(w["id"][:10], w["vo2max"]) for w in wellness if w and w.get("vo2max")]
    if vo2_entries:
        trend = " → ".join(f"{v} ({d[5:]})" for d, v in vo2_entries[-6:])
        print(f"  VO2max trend: {trend}")

    print()

# ── Stream analysis (requires pandas: pip install pandas) ─────────────────────────
def _streams_to_df(streams: list):
    """Converts API stream list to a pandas DataFrame (one row per second)."""
    if pd is None:
        raise ImportError("Install pandas for stream analysis: pip install pandas")

    raw = {s["type"]: s.get("data", []) for s in streams}
    n   = max((len(v) for v in raw.values()), default=0)

    def col(key):
        vals = raw.get(key, [])
        return [vals[i] if i < len(vals) else None for i in range(n)]

    df = pd.DataFrame({
        "time_s":       col("time"),
        "heartrate_bpm": col("heartrate"),
        "cadence_raw":  col("cadence"),
        "power_w":      col("watts"),
        "speed_ms":     col("velocity_smooth"),
        "altitude_m":   col("altitude"),
        "distance_m":   col("distance"),
    })
    df["cadence_spm"] = df["cadence_raw"].apply(lambda c: c * 2 if c else 0)
    return df


def classify_segments(df, walk_thresh: int = 140):
    """Labels each second as 'run', 'walk' or 'unknown'."""
    df = df.copy()
    df["type"] = "unknown"
    df.loc[df["cadence_spm"] >= walk_thresh, "type"] = "run"
    df.loc[(df["cadence_spm"] > 0) & (df["cadence_spm"] < walk_thresh), "type"] = "walk"
    return df


def _safe_mean(series):
    v = series.dropna()
    return round(float(v.mean()), 2) if len(v) > 0 else None

def _zone_pct(series, lo, hi):
    total = len(series)
    return round(((series >= lo) & (series < hi)).sum() / total * 100, 1) if total else 0.0


def session_summary(df, date: str, name: str) -> dict:
    """One dict per session with all relevant metrics."""
    df_run  = df[df["type"] == "run"]
    df_walk = df[df["type"] == "walk"]
    total   = len(df)

    run_speed = df_run["speed_ms"].dropna()
    run_speed = run_speed[run_speed > 0]
    run_pace = round(1000 / 60 / run_speed.mean(), 2) if len(run_speed) > 0 else None

    cad = df_run["cadence_spm"]

    # ── #4: longest continuous running block ──────────────────────────────────
    df2 = df.copy().reset_index(drop=True)
    df2["block"] = (df2["type"] != df2["type"].shift()).cumsum()
    run_block_lens = df2[df2["type"] == "run"].groupby("block").size()
    longest_run = int(run_block_lens.max()) if len(run_block_lens) > 0 else 0

    # ── #5: average walk duration per walk block ────────────────────────────────
    walk_block_lens = df2[df2["type"] == "walk"].groupby("block").size()
    avg_walk = round(float(walk_block_lens.mean()), 1) if len(walk_block_lens) > 0 else None

    # ── #6: stride length while running ─────────────────────────────────────────
    df_run_sl = df_run[(df_run["cadence_spm"] > 0) & (df_run["speed_ms"] > 0)].copy()
    if len(df_run_sl) > 0:
        stride_length = (df_run_sl["speed_ms"] / df_run_sl["cadence_spm"] * 60 * 100)
        run_stride_length = round(float(stride_length.mean()), 1)
    else:
        run_stride_length = None

    return {
        "date":                     date,
        "name":                     name,
        "total_sec":                total,
        "run_sec":                  len(df_run),
        "walk_sec":                 len(df_walk),
        "run_pct":                  round(len(df_run) / total * 100, 1) if total else 0,
        "run_block_count":          int((run_block_lens > 0).sum()),
        "walk_block_count":         int((walk_block_lens > 0).sum()),
        "longest_run_block_sec":    longest_run,
        "avg_walk_duration_sec":    avg_walk,
        "run_hr_avg":               _safe_mean(df_run["heartrate_bpm"]),
        "run_cadence_avg":          _safe_mean(cad[cad > 0]),
        "run_cadence_lt160_pct":    _zone_pct(cad, 1, 160),
        "run_cadence_160_170_pct":  _zone_pct(cad, 160, 170),
        "run_cadence_170_180_pct":  _zone_pct(cad, 170, 180),
        "run_cadence_gt180_pct":    _zone_pct(cad, 180, 999),
        "run_pace_min_km":          run_pace,
        "run_stride_length_avg_cm": run_stride_length,
        "run_power_avg":            _safe_mean(df_run["power_w"]),
        "walk_hr_avg":              _safe_mean(df_walk["heartrate_bpm"]),
        "hr_diff_run_walk":         (
            round(float(df_run["heartrate_bpm"].mean() - df_walk["heartrate_bpm"].mean()), 1)
            if len(df_run) > 0 and len(df_walk) > 0 else None
        ),
        "ef":                       efficiency_factor(df),
    }


def hr_recovery_analysis(df, min_hr: int = 140) -> list:
    """HR drop after each run→walk transition. Filters on min_hr to exclude warm-up fluctuations."""
    df = df.reset_index(drop=True)
    transitions = df.index[(df["type"] == "walk") & (df["type"].shift(1) == "run")].tolist()

    results = []
    for idx in transitions:
        hr_start = df.at[idx, "heartrate_bpm"]
        if pd.isna(hr_start) or hr_start < min_hr:  # #1: threshold for genuine effort
            continue
        hr_30 = df.at[min(idx + 30, len(df) - 1), "heartrate_bpm"]
        hr_60 = df.at[min(idx + 60, len(df) - 1), "heartrate_bpm"]
        drop_30 = int(hr_start - hr_30) if not pd.isna(hr_30) else None
        drop_60 = int(hr_start - hr_60) if not pd.isna(hr_60) else None
        results.append({
            "second":               int(idx),
            "hr_start":             int(hr_start),
            "drop_30s":             drop_30,
            "drop_60s":             drop_60,
            "insufficient_recovery": (
                drop_30 is None or drop_60 is None or
                drop_30 < 10 or          # too slow after 30s
                drop_60 < 15 or          # too slow after 60s
                drop_60 < drop_30        # HR rose again after 30s
            ),
        })
    return results


def cadence_consistency(df) -> list:
    """Cadence drift and CV per continuous running block (min. 30s)."""
    df = df.copy().reset_index(drop=True)
    df["block"] = (df["type"] != df["type"].shift()).cumsum()

    results = []
    block_nr = 0
    for _, block in df[df["type"] == "run"].groupby("block"):
        if len(block) < 30:
            continue
        block_nr += 1
        cad = block["cadence_spm"]
        cad_nz = cad[cad > 0]
        mean_c = float(cad_nz.mean()) if len(cad_nz) > 0 else 0
        results.append({
            "block_nr":        block_nr,                            # #3
            "block_start_sec": int(block["time_s"].iloc[0]),        # #3
            "duration_sec":    len(block),
            "cadence_start":   round(float(cad.iloc[:10].mean()), 1),
            "cadence_end":     round(float(cad.iloc[-10:].mean()), 1),
            "cadence_drift":   round(float(cad.iloc[-10:].mean() - cad.iloc[:10].mean()), 1),
            "cadence_cv":      round(float(cad_nz.std() / mean_c * 100), 1) if mean_c > 0 else None,
        })
    return results


def efficiency_factor(df) -> float | None:
    """EF = avg power / avg HR while running."""
    df_run = df[df["type"] == "run"]
    w  = df_run["power_w"].dropna()
    hr = df_run["heartrate_bpm"].dropna()
    w  = w[w > 0]
    if len(w) == 0 or len(hr) == 0 or hr.mean() == 0:
        return None
    return round(float(w.mean() / hr.mean()), 3)


RUN_TYPES   = {"Run", "VirtualRun", "TrailRun"}
RIDE_TYPES  = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "TrackRide", "Cyclocross"}


def cycling_summary(df, date: str, name: str) -> dict:
    """Session summary for cycling activities."""
    total = len(df)

    speed = df["speed_ms"].dropna()
    speed = speed[speed > 0]
    speed_kmh = round(float(speed.mean() * 3.6), 1) if len(speed) > 0 else None

    hr = df["heartrate_bpm"].dropna()

    # Cadence — only if the stream is present and populated
    cad = df["cadence_raw"].dropna()
    cad = cad[cad > 0]
    has_cad = len(cad) > 0

    # Power — only if the stream is present and populated
    w_all = df["power_w"].dropna()
    w_all = w_all[w_all > 0]
    has_power = len(w_all) > 0

    result = {
        "date":          date,
        "name":          name,
        "sport":         "Ride",
        "total_sec":     total,
        "hr_avg":        _safe_mean(hr),
        "hr_max":        int(hr.max()) if len(hr) > 0 else None,
        "speed_avg_kmh": speed_kmh,
    }

    if has_cad:
        result.update({
            "cadence_avg_rpm":    round(float(cad.mean()), 1),
            "cadence_lt70_pct":   _zone_pct(cad, 1, 70),
            "cadence_70_80_pct":  _zone_pct(cad, 70, 80),
            "cadence_80_90_pct":  _zone_pct(cad, 80, 90),
            "cadence_90_100_pct": _zone_pct(cad, 90, 100),
            "cadence_gt100_pct":  _zone_pct(cad, 100, 999),
        })

    if has_power:
        ef = round(float(w_all.mean() / hr.mean()), 3) if len(hr) > 0 and hr.mean() > 0 else None
        result.update({
            "power_avg_w": round(float(w_all.mean()), 1),
            "power_max_w": int(w_all.max()),
            "ef":          ef,
        })

    return result


def generate_coach_report(activities: list, type_filter: list = None,
                          wellness: list = None) -> dict | None:
    """
    Generates a structured coach report from already-fetched activities.
    type_filter: e.g. ['Run'] to analyze only running sessions.
    wellness: list of wellness entries for linking by session date.
    """
    try:
        _streams_to_df([])  # checks whether pandas is available
    except ImportError as e:
        print(f"  {e}")
        return None

    # Build a wellness lookup per date for quick linking (#7, #8)
    wellness_by_date = {}
    if wellness:
        for w in wellness:
            if w and w.get("id"):
                wellness_by_date[w["id"][:10]] = w

    sessions = []
    for a in activities:
        atype = a.get("type", "")
        if type_filter and atype not in type_filter:
            continue
        streams = a.get("_streams")
        if not streams:
            continue

        date = fmt_date(a.get("start_date_local"))
        name = a.get("name", a.get("id", ""))
        df   = _streams_to_df(streams)

        if atype in RUN_TYPES:
            df = classify_segments(df)
            session = session_summary(df, date, name)
            session["sport"]          = "Run"
            session["hr_recovery"]    = hr_recovery_analysis(df)
            session["cadence_blocks"] = cadence_consistency(df)
        elif atype in RIDE_TYPES:
            session = cycling_summary(df, date, name)
        else:
            continue   # skip EBikeRide and other types

        # ── #7: wellness linking ──────────────────────────────────────────────
        w = wellness_by_date.get(date, {})
        session["wellness"] = {
            "hrv":        w.get("hrv"),
            "resting_hr": w.get("restingHR"),
            "sleep_min":  round(w["sleepSecs"] / 60) if w.get("sleepSecs") else None,
            "vo2max":     w.get("vo2max"),
        }

        # ── #8: that day's CTL/ATL/TSB ─────────────────────────────────────────
        session["form"] = {
            "ctl": round(w["ctl"], 1) if w.get("ctl") else None,
            "atl": round(w["atl"], 1) if w.get("atl") else None,
            "tsb": round(w["ctl"] - w["atl"], 1) if w.get("ctl") and w.get("atl") else None,
        }

        sessions.append(session)

    return {
        "generated": datetime.now().isoformat(),
        "sessions":  sessions,
    }


# ── Main ─────────────────────────────────────────────────────────────────────────
def main():
    if not ATHLETE_ID or not API_KEY:
        print("Set ICU_ATHLETE_ID and ICU_API_KEY via .env or as environment variables.")
        sys.exit(1)

    print("Connecting to intervals.icu...")

    try:
        athlete    = get_athlete()
        activities = get_activities(days=30)
        wellness   = get_wellness(days=90)
    except requests.HTTPError as e:
        print(f"HTTP error: {e}")
        sys.exit(1)
    except requests.ConnectionError:
        print("No connection. Check your internet connection.")
        sys.exit(1)

    print(f"  Fetching details for {len(activities)} activities...", end="", flush=True)
    try:
        activities = get_all_activity_details(activities)
        print(" done.")
    except requests.HTTPError as e:
        print(f"\n  Warning: fetching details failed ({e}). Using summary data.")

    print_profile(athlete)
    print("Current form:")
    print_fitness_section(wellness)

    print(f"Activities (last 30 days) — {len(activities)} found:")
    for a in activities:
        print_activity_detail(a)
    print()

    coach = generate_coach_report(
        activities,
        type_filter=list(RUN_TYPES | RIDE_TYPES),
        wellness=wellness,
    )
    if coach:
        print(f"  {len(coach['sessions'])} sessions analyzed.")

if __name__ == "__main__":
    main()
