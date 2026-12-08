import json
import os
import time
import requests

API = "https://api.opendota.com/api"
API_KEY = os.environ.get("OPENDOTA_API_KEY", "")
INPUT_FILE = "opendota_matches.json"        # from the earlier step (never modified)
ROLE_FILE = "opendota_matches_role.json"    # core/support, matches without a clear jungler
POS_FILE = "opendota_matches_pos.json"      # carry/mid/offlane/soft/hard/jungle, high confidence only
PROGRESS_FILE = "opendota_progress.json"    # last evaluated match id, used to resume
SAVE_EVERY = 50
RETRY_SLEEP = 60            # seconds to wait after a rate limit / daily limit / error, then retry

MIN_PLAYERS_WITH_LANE = 8   # fewer players with lane data than this = match counts as unparsed
MIN_DURATION = 1200         # seconds (20 min); applies to ALL matches, both output files
REQUIRE_NO_LEAVERS = True   # also applies to ALL matches: drop games with any leaver/abandon

SAFE, MID, OFF, JUNGLE = 1, 2, 3, 4  # lane_role values
LANE_TO_CORE_ROLE = {SAFE: "carry", MID: "mid", OFF: "offlane"}
POS_ORDER = ["carry", "mid", "offlane", "soft", "hard", "jungle"]

last_hits = lambda p: p.get("last_hits") or 0
lane_of = lambda p: p.get("lane_role")


def get(url):
    """GET with api key. Never gives up on rate limits (minute or daily), server errors or
    network errors: it sleeps RETRY_SLEEP seconds and tries the same request again.
    Stop the program with Ctrl+C."""
    params = {"api_key": API_KEY} if API_KEY else {}
    while True:
        try:
            r = requests.get(url, params=params, timeout=30)
        except requests.RequestException as e:
            print(f"Network error ({e.__class__.__name__}), sleeping {RETRY_SLEEP}s and retrying...")
            time.sleep(RETRY_SLEEP)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            day_left = r.headers.get("x-rate-limit-remaining-day")
            why = "daily limit" if day_left is not None and int(day_left) <= 0 else "rate limit / server error"
            print(f"HTTP {r.status_code} ({why}), sleeping {RETRY_SLEEP}s and retrying...")
            time.sleep(RETRY_SLEEP)
            continue
        min_left = r.headers.get("x-rate-limit-remaining-minute")
        if min_left is not None and int(min_left) <= 1:  # avoid hitting the minute limit at all
            time.sleep(RETRY_SLEEP)
        return r


def hero_name(p, heroes):
    return heroes.get(p["hero_id"], str(p["hero_id"]))


def clear_jungler(players, parsed):
    """The hero with the jungle lane, if exactly one hero on the team has it (parsed matches only)."""
    if not parsed:
        return None
    jungle = [p for p in players if lane_of(p) == JUNGLE]
    return jungle[0] if len(jungle) == 1 else None


# ---------------------------------------------------------------- role file (core / support)

def build_role_row(m, radiant, dire, heroes, parsed):
    """3/2 last-hit split; matches where either team has a clear jungler are left out."""
    if clear_jungler(radiant, parsed) or clear_jungler(dire, parsed):
        return None

    def split(players):
        ranked = sorted(players, key=last_hits, reverse=True)
        return [{"hero": hero_name(p, heroes), "role": "core" if i < 3 else "support"}
                for i, p in enumerate(ranked)]

    return {"match_id": m["match_id"], "radiant": split(radiant), "dire": split(dire),
            "radiant_win": m["radiant_win"]}


# ---------------------------------------------------------------- pos file (high confidence)

def assign_pos(players):
    """{id(player): role} for one team, or None unless every role is clear from lane + last hits."""
    if any(lane_of(p) not in (SAFE, MID, OFF, JUNGLE) for p in players):
        return None
    role = {}

    jungler = clear_jungler(players, True)
    if jungler:
        role[id(jungler)] = "jungle"
    elif any(lane_of(p) == JUNGLE for p in players):
        return None  # several jungle-lane heroes: can't tell who the jungler is

    rest = [p for p in players if id(p) not in role]

    # lane cores: the best farmer of each lane, every lane must have one
    cores = {}
    for l in (SAFE, MID, OFF):
        in_lane = [p for p in rest if lane_of(p) == l]
        if not in_lane:
            return None
        cores[l] = max(in_lane, key=last_hits)
    core_ids = {id(p) for p in cores.values()}
    supports = [p for p in rest if id(p) not in core_ids]

    # every lane core must out-farm every support, otherwise the split isn't clear
    if max((last_hits(s) for s in supports), default=0) >= min(last_hits(c) for c in cores.values()):
        return None
    for l, p in cores.items():
        role[id(p)] = LANE_TO_CORE_ROLE[l]

    # supports from lane only: safe lane = hard, off lane = soft
    if jungler:  # 4 cores + 1 support
        (s,) = supports
        if lane_of(s) == SAFE:
            role[id(s)] = "hard"
        elif lane_of(s) == OFF:
            role[id(s)] = "soft"
        else:
            return None
    else:  # need exactly one support in each of the safe and off lanes
        by_lane = {lane_of(s): s for s in supports}
        if set(by_lane) != {SAFE, OFF} or len(supports) != 2:
            return None
        role[id(by_lane[SAFE])] = "hard"
        role[id(by_lane[OFF])] = "soft"

    return role if len(role) == 5 else None


def has_leavers(players):
    return REQUIRE_NO_LEAVERS and any((p.get("leaver_status") or 0) != 0 for p in players)


def build_pos_row(m, radiant, dire, heroes):
    if any(lane_of(p) is None for p in radiant + dire):  # fully parsed matches only
        return None
    teams = []
    for players in (radiant, dire):
        role = assign_pos(players)
        if role is None:
            return None
        labelled = [{"hero": hero_name(p, heroes), "role": role[id(p)]} for p in players]
        teams.append(sorted(labelled, key=lambda x: POS_ORDER.index(x["role"])))
    return {"match_id": m["match_id"], "radiant": teams[0], "dire": teams[1],
            "radiant_win": m["radiant_win"]}


# ---------------------------------------------------------------- io + main loop

def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(role_rows, pos_rows, last_id):
    for path, rows in ((ROLE_FILE, role_rows), (POS_FILE, pos_rows)):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(rows.values()), f, indent=2, ensure_ascii=False)
    with open(PROGRESS_FILE, "w") as f:
        json.dump({"last_match_id": last_id}, f)


def main():
    # input is walked from the highest match id down, so "last evaluated" is also the resume point
    matches = sorted(load_json(INPUT_FILE, []), key=lambda m: m["match_id"], reverse=True)
    role_rows = {r["match_id"]: r for r in load_json(ROLE_FILE, [])}
    pos_rows = {r["match_id"]: r for r in load_json(POS_FILE, [])}
    last_id = load_json(PROGRESS_FILE, {}).get("last_match_id")

    r = get(f"{API}/heroes")
    r.raise_for_status()
    heroes = {h["id"]: h["localized_name"] for h in r.json()}

    todo = [m for m in matches if last_id is None or m["match_id"] < last_id]
    print(f"Resuming below match {last_id}: {len(todo)} to go." if last_id else f"{len(todo)} to go.")

    calls = 0
    try:
        for m in todo:
            r = get(f"{API}/matches/{m['match_id']}")  # waits and retries on any limit/error
            calls += 1
            if r.status_code == 200:
                data = r.json()
                players = data.get("players") or []
                radiant = [p for p in players if p["isRadiant"]]
                dire = [p for p in players if not p["isRadiant"]]
                long_enough = (data.get("duration") or 0) >= MIN_DURATION
                # duration and leaver filters apply to every match, so both output files
                if long_enough and not has_leavers(players) and len(radiant) == 5 and len(dire) == 5:
                    with_lane = sum(lane_of(p) is not None for p in players)
                    parsed = with_lane >= MIN_PLAYERS_WITH_LANE
                    role_row = build_role_row(m, radiant, dire, heroes, parsed)
                    pos_row = build_pos_row(m, radiant, dire, heroes)
                    if role_row:
                        role_rows[m["match_id"]] = role_row
                    if pos_row:
                        pos_rows[m["match_id"]] = pos_row
            elif r.status_code in (401, 403):  # retrying can't fix a bad/blocked key
                print(f"HTTP {r.status_code}: check your API key. Stopping.")
                break
            elif r.status_code != 404:
                print(f"{m['match_id']}: HTTP {r.status_code}, skipping.")
            last_id = m["match_id"]
            if calls % SAVE_EVERY == 0:
                save(role_rows, pos_rows, last_id)
                print(f"{calls} calls: {len(role_rows)} role rows, {len(pos_rows)} pos rows")
    except KeyboardInterrupt:
        print("Interrupted.")

    save(role_rows, pos_rows, last_id)
    print(f"Done: {len(role_rows)} rows in {ROLE_FILE}, {len(pos_rows)} rows in {POS_FILE}.")
    print(f"Last evaluated match id: {last_id}")
    return last_id


if __name__ == "__main__":
    main()
