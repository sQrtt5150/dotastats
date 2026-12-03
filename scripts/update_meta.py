#!/usr/bin/env python3
"""Fetch hero meta by position from STRATZ and write data/meta.json.

Runs in GitHub Actions. The token comes from the STRATZ_TOKEN secret and is never printed.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

URL = "https://api.stratz.com/graphql"
TOKEN = os.environ.get("STRATZ_TOKEN", "").strip()
WANT_BRACKETS = ["DIVINE", "IMMORTAL"]  # highest ranks, closest to a "pro tracker"
WEEKS = 2                               # how many latest weeks to combine
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "meta.json")


def gql(query, variables=None):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    last = "unknown error"
    for i in range(4):
        req = urllib.request.Request(URL, data=body, headers={
            "Authorization": "Bearer " + TOKEN,
            "Content-Type": "application/json",
            "User-Agent": "STRATZ_API",
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            last = "HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300])
            if e.code in (400, 401, 403):
                break
            time.sleep(4 * (i + 1))
            continue
        except Exception as e:  # network hiccup
            last = str(e)
            time.sleep(4 * (i + 1))
            continue
        if d.get("errors"):
            last = json.dumps(d["errors"], ensure_ascii=False)[:500]
            break
        return d["data"]
    raise RuntimeError(last)


def unwrap(t):
    while t and t.get("ofType"):
        t = t["ofType"]
    return t.get("name") if t else None


def type_fields(name):
    d = gql('query($n:String!){__type(name:$n){fields{name type{name kind ofType{name kind ofType{name kind}}}}}}', {"n": name})
    return {f["name"]: unwrap(f["type"]) for f in ((d.get("__type") or {}).get("fields") or [])}


def enum_values(name):
    d = gql('query($n:String!){__type(name:$n){enumValues{name}}}', {"n": name})
    return [v["name"] for v in ((d.get("__type") or {}).get("enumValues") or [])]


def aggregate(rows):
    weeks = sorted({r["week"] for r in rows if r.get("week") is not None}, reverse=True)[:WEEKS]
    agg = {}
    for r in rows:
        if weeks and r.get("week") not in weeks:
            continue
        a = agg.setdefault(r["heroId"], [0, 0])
        a[0] += r.get("matchCount") or 0
        a[1] += r.get("winCount") or 0
    return agg, weeks


def main():
    if not TOKEN:
        sys.exit("STRATZ_TOKEN is empty: check the repository secret name")

    brackets_all, week_fields = [], {}
    try:  # diagnostics: shows the real schema in the Actions log, handy if a name is wrong
        brackets_all = enum_values("RankBracket")
        print("RankBracket:", brackets_all)
        print("MatchPlayerPositionType:", enum_values("MatchPlayerPositionType"))
        week_fields = type_fields("HeroWinWeekType")
        print("HeroWinWeekType:", week_fields)
        hs = type_fields("HeroStatsQuery")
        print("HeroStatsQuery fields:", sorted(hs))
        for name in ("itemFullPurchase",):
            t = hs.get(name)
            print(name, "->", t, type_fields(t) if t else None)
    except Exception as e:
        print("introspection failed (continuing):", e)

    brs = [b for b in WANT_BRACKETS if b in brackets_all]
    fields = [f for f in ("heroId", "week", "matchCount", "winCount") if not week_fields or f in week_fields]
    print("using brackets:", brs or "all", "| fields:", fields)

    q = "query($pos:[MatchPlayerPositionType!],$br:[RankBracket!]){heroStats{winWeek(positionIds:$pos,bracketIds:$br,take:%d){%s}}}"
    positions, weeks_used = {}, set()
    for p in range(1, 6):
        rows, err = None, None
        for take in (300, 200, 100):
            try:
                d = gql(q % (take, " ".join(fields)), {"pos": ["POSITION_%d" % p], "br": brs or None})
                rows = d["heroStats"]["winWeek"] or []
                break
            except Exception as e:
                err = e
                print("pos %d take %d failed: %s" % (p, take, e))
        if rows is None:
            sys.exit("position %d failed: %s" % (p, err))
        agg, weeks = aggregate(rows)
        weeks_used.update(weeks)
        total = sum(m for m, _ in agg.values())
        heroes = [{"h": h, "m": m, "w": w, "wr": round(w / m * 100, 2), "pr": round(200 * m / total, 2)}
                  for h, (m, w) in agg.items() if m > 0 and total > 0]
        heroes.sort(key=lambda x: -x["m"])
        positions[str(p)] = heroes
        print("pos %d: %d heroes, %d rows" % (p, len(heroes), len(rows)))
        time.sleep(1)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump({
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "STRATZ",
            "brackets": brs,
            "weeks": sorted(weeks_used, reverse=True),
            "positions": positions,
        }, f, separators=(",", ":"))
    print("wrote", os.path.normpath(OUT))


if __name__ == "__main__":
    main()
