import csv
import gzip
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

API = "https://api.opendota.com/api"
API_KEY = os.environ.get("OPENDOTA_API_KEY", "")
DATA_DIR = "data"
CHUNK = 500_000
MIN_CHUNK = 20_000
SLEEP = 12.0
LOBBIES = (0, 7)
MODES = (1, 4, 22)
COLUMNS = ["match_id", "start_time", "duration", "lobby_type", "game_mode", "avg_rank_tier", "num_rank_tier",
           "radiant_win"] + [f"r{i}" for i in range(1, 6)] + [f"d{i}" for i in range(1, 6)]


def get(path, params=None):
    params = dict(params or {})
    if API_KEY:
        params["api_key"] = API_KEY
    for attempt in range(8):
        try:
            r = requests.get(f"{API}{path}", params=params, timeout=180)
        except requests.RequestException as e:
            print(f"network error ({e.__class__.__name__}), retrying in 30s")
            time.sleep(30)
            continue
        if r.status_code == 429:
            print("rate limited, sleeping 60s")
            time.sleep(60)
            continue
        if r.status_code >= 500:
            print(f"HTTP {r.status_code}, retrying in 30s")
            time.sleep(30)
            continue
        return r.json()
    raise RuntimeError(f"giving up on {path}")


def sql(query):
    res = get("/explorer", {"sql": query})
    if res.get("err"):
        raise TimeoutError(res["err"])
    return res["rows"]


def window_min_time(lo, width=20_000):
    rows = sql(f"SELECT min(start_time) t FROM public_matches WHERE match_id > {lo} AND match_id <= {lo + width}")
    return rows[0]["t"] if rows else None


def first_id_after(ts, lo, hi):
    while hi - lo > 20_000:
        mid = (lo + hi) // 2
        t = window_min_time(mid)
        if t is None or t < ts:
            lo = mid
        else:
            hi = mid
        time.sleep(SLEEP)
    return lo


def latest_id():
    return max(m["match_id"] for m in get("/publicMatches"))


def fetch(lo, hi):
    lobbies = ",".join(map(str, LOBBIES))
    modes = ",".join(map(str, MODES))
    return sql(
        "SELECT match_id, start_time, duration, lobby_type, game_mode, avg_rank_tier, num_rank_tier, radiant_win, "
        "radiant_team, dire_team FROM public_matches "
        f"WHERE match_id > {lo} AND match_id <= {hi} AND lobby_type IN ({lobbies}) AND game_mode IN ({modes}) "
        "AND array_length(radiant_team, 1) = 5 AND array_length(dire_team, 1) = 5 ORDER BY match_id"
    )


def save_heroes():
    heroes = get("/heroes")
    path = os.path.join(DATA_DIR, "heroes.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "name"])
        for h in sorted(heroes, key=lambda h: h["id"]):
            w.writerow([h["id"], h["localized_name"]])
    return len(heroes)


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    patches = get("/constants/patch")
    patch = sys.argv[1] if len(sys.argv) > 1 else patches[-1]["name"]
    max_rows = int(sys.argv[2]) if len(sys.argv) > 2 else float("inf")
    info = next(p for p in patches if p["name"] == patch)
    later = [p for p in patches if datetime.fromisoformat(p["date"].replace("Z", "+00:00")) >
             datetime.fromisoformat(info["date"].replace("Z", "+00:00"))]
    start_ts = int(datetime.fromisoformat(info["date"].replace("Z", "+00:00")).timestamp())
    end_ts = int(datetime.fromisoformat(later[0]["date"].replace("Z", "+00:00")).timestamp()) if later else None

    out = os.path.join(DATA_DIR, f"public_matches_{patch}.csv.gz")
    progress_path = os.path.join(DATA_DIR, f"progress_{patch}.json")
    progress = json.load(open(progress_path)) if os.path.exists(progress_path) else {}

    print(f"patch {patch}: {datetime.fromtimestamp(start_ts, timezone.utc):%Y-%m-%d} .. "
          f"{datetime.fromtimestamp(end_ts, timezone.utc):%Y-%m-%d}" if end_ts else f"patch {patch}: from "
          f"{datetime.fromtimestamp(start_ts, timezone.utc):%Y-%m-%d} to now")
    print(f"{save_heroes()} heroes saved to {DATA_DIR}/heroes.csv")

    top = latest_id()
    if "start_id" not in progress:
        progress["start_id"] = first_id_after(start_ts, 8_000_000_000, top)
        progress["cursor"] = progress["start_id"]
        progress["rows"] = 0
    stop = first_id_after(end_ts, progress["start_id"], top) if end_ts else top
    print(f"match_id {progress['start_id']} .. {stop}, resuming at {progress['cursor']}")

    if not os.path.exists(out):
        with gzip.open(out, "wt", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(COLUMNS)
    chunk = CHUNK
    try:
        while progress["cursor"] < stop and progress["rows"] < max_rows:
            lo = progress["cursor"]
            hi = min(lo + chunk, stop)
            try:
                rows = fetch(lo, hi)
            except TimeoutError:
                chunk = max(MIN_CHUNK, chunk // 2)
                print(f"explorer timeout, chunk down to {chunk}")
                time.sleep(SLEEP * 5)
                continue
            rows = [m for m in rows if m["radiant_win"] is not None]
            with gzip.open(out, "at", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                for m in rows:
                    w.writerow([m["match_id"], m["start_time"], m["duration"], m["lobby_type"], m["game_mode"],
                                m["avg_rank_tier"], m["num_rank_tier"], int(m["radiant_win"])]
                               + m["radiant_team"] + m["dire_team"])
            progress["cursor"] = hi
            progress["rows"] += len(rows)
            json.dump(progress, open(progress_path, "w"))
            done = (hi - progress["start_id"]) / max(1, stop - progress["start_id"])
            print(f"{hi}: +{len(rows)}  total {progress['rows']}  ({done:.1%})", flush=True)
            chunk = min(CHUNK, chunk * 2) if chunk < CHUNK else chunk
            time.sleep(SLEEP)
    except KeyboardInterrupt:
        print("interrupted, progress saved")
    print(f"done: {progress['rows']} matches in {out}")


if __name__ == "__main__":
    main()
