import json
import os
import time
import requests

API = "https://api.opendota.com/api"
API_KEY = os.environ.get("OPENDOTA_API_KEY", "")
START_ID = 9124451478
OUTPUT_FILE = "opendota_matches.json"
MAX_CALLS = None            # None = go until the daily limit says stop
MIN_RANK = 40               # 40 = Archon 0 ... 80 = Immortal (server-side filter)
ALLOWED_LOBBIES = {0, 7}    # 0 = normal (unranked), 7 = ranked
ALLOWED_MODES = {1, 4, 22}  # 1 = All Pick, 22 = Ranked All Pick, 4 = Single Draft


def get(url, params=None):
    """GET with api key; sleeps on minute limit. Returns (response, daily_exhausted)."""
    params = dict(params or {})
    if API_KEY:
        params["api_key"] = API_KEY
    while True:
        r = requests.get(url, params=params, timeout=30)
        day_left = r.headers.get("x-rate-limit-remaining-day")
        day_done = day_left is not None and int(day_left) <= 0
        if r.status_code == 429:
            if day_done:
                return r, True
            print("Minute limit hit, sleeping 60s...")
            time.sleep(60)
            continue
        min_left = r.headers.get("x-rate-limit-remaining-minute")
        if min_left is not None and int(min_left) <= 1:
            time.sleep(60)
        return r, day_done


def main():
    r, _ = get(f"{API}/heroes")
    r.raise_for_status()
    heroes = {h["id"]: h["localized_name"] for h in r.json()}
    name = lambda ids: [heroes.get(int(i), str(i)) for i in ids]

    results, calls = [], 0
    cursor = START_ID + 1  # less_than_match_id is exclusive
    try:
        while MAX_CALLS is None or calls < MAX_CALLS:
            r, day_done = get(
                f"{API}/publicMatches",
                {"less_than_match_id": cursor, "min_rank": MIN_RANK},
            )
            calls += 1
            if r.status_code != 200:
                print(f"HTTP {r.status_code}, stopping.")
                break
            page = r.json()
            if not page:
                print("No more matches.")
                break
            for m in page:
                if m["lobby_type"] in ALLOWED_LOBBIES and m["game_mode"] in ALLOWED_MODES:
                    results.append({
                        "match_id": m["match_id"],
                        "radiant_picks": name(m["radiant_team"]),
                        "dire_picks": name(m["dire_team"]),
                        "radiant_win": m["radiant_win"],
                    })
            cursor = min(m["match_id"] for m in page)
            print(f"call {calls}: {len(results)} kept so far (cursor {cursor})")
            if day_done:
                print("Daily limit reached, stopping.")
                break
    except KeyboardInterrupt:
        print("Interrupted.")

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\nDone: {len(results)} matches kept from {calls} calls, saved to {OUTPUT_FILE}.")
    return results


if __name__ == "__main__":
    data = main()
