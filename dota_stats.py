#!/usr/bin/env python3
"""
Dota 2 match statistics.

Input: a JSON file containing a list of matches like
    {"match_id": 1, "radiant_picks": [...5 heroes...],
     "dire_picks": [...5 heroes...], "radiant_win": true}

Output:
  * per-hero appearances, pick rate, wins, winrate
  * stats on how often each unique 5-hero group (a team draft) occurs:
    min, Q1, median (Q2), Q3, max, plus the groups at the extremes

Usage:
    python dota_stats.py matches.json
    python dota_stats.py matches.json --top 20 --min-games 10 --csv heroes.csv
    python dota_stats.py matches.json --plot                # saves hero_games.png
    python dota_stats.py matches.json --plot out.png --show # save and open a window

The graph needs matplotlib:  pip install matplotlib
"""
import argparse
import csv
import json
import statistics
import sys
from collections import Counter, defaultdict


def load_matches(path):
    """Load a JSON array (or JSON Lines as a fallback)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):  # single match, or {"matches": [...]}
        data = data.get("matches", [data])
    return data


def analyze(matches):
    hero_games = Counter()
    hero_wins = Counter()
    group_games = Counter()
    group_wins = Counter()
    skipped = 0

    for m in matches:
        try:
            radiant = m["radiant_picks"]
            dire = m["dire_picks"]
            radiant_win = bool(m["radiant_win"])
        except (KeyError, TypeError):
            skipped += 1
            continue

        for picks, won in ((radiant, radiant_win), (dire, not radiant_win)):
            # A group is unordered, so use a sorted tuple as the key.
            group = tuple(sorted(set(picks)))
            group_games[group] += 1
            group_wins[group] += won
            for hero in group:
                hero_games[hero] += 1
                hero_wins[hero] += won

    return hero_games, hero_wins, group_games, group_wins, skipped


def quartiles(values):
    """Return (Q1, Q2, Q3) using the inclusive method."""
    if len(values) == 1:
        return (values[0],) * 3
    return tuple(statistics.quantiles(values, n=4, method="inclusive"))


def fmt_group(group):
    return ", ".join(group)


def plot_games(rows, path, show=False):
    """Bar chart: hero on the x-axis, total games on the y-axis.

    rows: (hero, games, pick_pct, wins, winrate_pct) tuples.
    """
    try:
        import matplotlib
        if not show:
            matplotlib.use("Agg")  # no GUI needed when only saving
        import matplotlib.pyplot as plt
    except ImportError:
        print("Cannot plot: matplotlib is not installed (pip install matplotlib).")
        return

    data = sorted(rows, key=lambda r: (-r[1], r[0]))  # most games first
    heroes = [r[0] for r in data]
    games = [r[1] for r in data]

    width = max(8, 0.22 * len(heroes) + 2)
    fig, ax = plt.subplots(figsize=(width, 6.5))
    ax.bar(range(len(heroes)), games, color="#2b7bba", width=0.8)

    ax.set_xticks(range(len(heroes)))
    ax.set_xticklabels(heroes, rotation=90, fontsize=8)
    ax.set_xlim(-0.8, len(heroes) - 0.2)
    hi = max(games)
    ax.set_ylim(0, hi * 1.1)

    ax.set_xlabel("Hero")
    ax.set_ylabel("Total Games")
    ax.set_title(f"Total games per hero ({len(heroes)} heroes)")
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()

    fig.savefig(path, dpi=150)
    print(f"Games graph saved to {path}\n")
    if show:
        plt.show()
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description="Dota 2 hero & draft statistics")
    ap.add_argument("file", help="path to the JSON file with matches")
    ap.add_argument("--top", type=int, default=15,
                    help="how many rows to show in tables (default 15)")
    ap.add_argument("--min-games", type=int, default=1,
                    help="hide heroes with fewer appearances than this")
    ap.add_argument("--sort", choices=["games", "winrate"], default="games",
                    help="sort the hero table by appearances or winrate")
    ap.add_argument("--csv", metavar="PATH",
                    help="also write the full hero table to a CSV file")
    ap.add_argument("--plot", nargs="?", const="hero_games.png", metavar="PATH",
                    help="save a hero-vs-games bar chart (default hero_games.png)")
    ap.add_argument("--show", action="store_true",
                    help="also open the graph in a window (implies --plot)")
    args = ap.parse_args()

    matches = load_matches(args.file)
    total = len(matches)
    hero_games, hero_wins, group_games, group_wins, skipped = analyze(matches)

    if not hero_games:
        sys.exit("No valid matches found.")

    print(f"Matches loaded: {total}" + (f" ({skipped} skipped, malformed)" if skipped else ""))
    print(f"Unique heroes: {len(hero_games)}")
    print(f"Team drafts analysed: {sum(group_games.values())}\n")

    # ---------- Hero table ----------
    rows = []
    for hero, g in hero_games.items():
        w = hero_wins[hero]
        rows.append((hero, g, g / total * 100, w, w / g * 100))
    rows = [r for r in rows if r[1] >= args.min_games]
    key = (lambda r: (-r[1], r[0])) if args.sort == "games" else (lambda r: (-r[4], -r[1]))
    rows.sort(key=key)

    print(f"=== HEROES (sorted by {args.sort}, showing {min(args.top, len(rows))} of {len(rows)}) ===")
    print(f"{'Hero':<22}{'Games':>8}{'Pick %':>9}{'Wins':>8}{'Winrate':>10}")
    for hero, g, pick, w, wr in rows[:args.top]:
        print(f"{hero:<22}{g:>8}{pick:>8.1f}%{w:>8}{wr:>9.1f}%")
    print()

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            wtr = csv.writer(f)
            wtr.writerow(["hero", "games", "pick_rate_pct", "wins", "winrate_pct"])
            for hero, g, pick, w, wr in rows:
                wtr.writerow([hero, g, round(pick, 2), w, round(wr, 2)])
        print(f"Hero table written to {args.csv}\n")

    if args.plot or args.show:
        plot_games(rows, args.plot or "hero_games.png", show=args.show)

    # ---------- Group occurrence stats ----------
    counts = sorted(group_games.values())
    q1, q2, q3 = quartiles(counts)
    lo, hi = counts[0], counts[-1]

    print("=== OCCURRENCE COUNTS OF UNIQUE 5-HERO GROUPS ===")
    print(f"Unique groups : {len(counts)}")
    print(f"Min           : {lo}")
    print(f"Q1            : {q1}")
    print(f"Q2 (median)   : {q2}")
    print(f"Q3            : {q3}")
    print(f"Max           : {hi}")
    print(f"Mean          : {statistics.mean(counts):.3f}")
    n_min = sum(1 for c in counts if c == lo)
    n_max = sum(1 for c in counts if c == hi)
    print(f"Groups at min : {n_min} ({n_min / len(counts) * 100:.1f}%)")
    print(f"Groups at max : {n_max}")
    print()

    top_groups = sorted(group_games.items(), key=lambda kv: (-kv[1], kv[0]))
    print(f"=== MOST COMMON 5-HERO GROUPS (top {min(args.top, len(top_groups))}) ===")
    for group, g in top_groups[:args.top]:
        w = group_wins[group]
        print(f"{g:>5}x  winrate {w / g * 100:5.1f}%  |  {fmt_group(group)}")
    print()

    # Groups with exactly the max count (could be many ties)
    maxed = [grp for grp, c in group_games.items() if c == hi]
    if len(maxed) > 1:
        print(f"{len(maxed)} groups are tied for the max ({hi}x).")


if __name__ == "__main__":
    main()