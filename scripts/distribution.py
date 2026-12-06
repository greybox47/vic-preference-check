"""Read the commission's full preference count for a seat (its "preference distribution" page) and use it
to answer the question exactly.

The page is one table: a column per candidate, a row of first preferences, then for each candidate knocked
out a row "Transfer of N ballot papers of NAME (kth excluded candidate)" and a "Progressive Total" row,
ending in "FINAL TOTAL". Every row is checked to add up before it is used.

The test is the same as everywhere else on the site: take out every ballot that put One Nation first.
If the Coalition candidate would then have lost to the candidate they actually beat, One Nation preferences
decided the seat.

The commission's table shows where One Nation's whole pile went when One Nation was knocked out. That pile
is One Nation's own first-preference ballots plus any it picked up from candidates knocked out before it.
The table can't separate the two, so the answer is worked out at both extremes: if the picked-up ballots all
went one way, and if they all went the other. When both extremes give the same answer, the answer is exact.
"""
import re

from bs4 import BeautifulSoup


def _num(text):
    digits = re.sub(r"[^0-9]", "", text or "")
    return int(digits) if digits else 0


def _key(name):
    return re.sub(r"[^A-Z]", "", (name or "").upper())


def table_from_html(html):
    """The distribution table as text cells: {'head': [...], 'rows': [[label, cell, ...], ...]} (None if no table)."""
    soup = BeautifulSoup(html, "lxml")
    table = None
    for t in soup.find_all("table"):
        if re.search(r"first preference votes", t.get_text(" "), re.I):
            table = t
            break
    if table is None:
        return None
    head = [re.sub(r"\s+", " ", th.get_text(" ")).strip() for th in table.find("tr").find_all(["th", "td"])]
    rows = []
    for tr in table.find_all("tr")[1:]:
        cells = [re.sub(r"\s+", " ", c.get_text(" ")).strip() for c in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append(cells)
    return {"head": head, "rows": rows}


def parse(tab):
    """Turn the table into first preferences, each exclusion and the final totals, checking every sum.
    Raises ValueError if anything doesn't add up, so a misread page is never used."""
    head = tab["head"]
    if not head or head[-1].upper() != "TOTAL":
        raise ValueError("table has no TOTAL column")
    names = head[1:-1]
    if len(names) < 2 or any(not n for n in names):
        raise ValueError("candidate columns missing")
    extra = [n for n in names if _key(n) in ("EXHAUSTED", "EXHAUSTEDVOTES", "LOSSBYFRACTION")]
    if extra:
        raise ValueError(f"table has a non-candidate column ({extra[0]}); not handled")
    width = len(head)

    def values(row):
        if len(row) != width:
            raise ValueError(f"row '{row[0][:40]}' has {len(row)} cells, expected {width}")
        return {n: _num(v) for n, v in zip(names, row[1:-1])}, _num(row[-1]), {n for n, v in zip(names, row[1:-1]) if v.strip()}

    first = None
    steps = []
    final = None
    current = None
    for row in tab["rows"]:
        label = row[0]
        if re.match(r"total first preference", label, re.I):
            first, total, _ = values(row)
            formal = total
            if sum(first.values()) != formal:
                raise ValueError("first preferences don't add up to the total")
            current = dict(first)
        elif re.match(r"transfer of", label, re.I):
            if current is None:
                raise ValueError("transfer before first preferences")
            m = re.match(r"transfer of\s*([\d,]+)\s*ballot papers? of\s*(.+?)\s*\((\d+)\w*\s+excluded", label, re.I)
            if not m:
                raise ValueError(f"can't read transfer row: {label[:80]}")
            n, who = _num(m.group(1)), m.group(2).strip()
            match = [x for x in names if _key(x) == _key(who)]
            if len(match) != 1:
                raise ValueError(f"excluded candidate '{who}' is not a column")
            who = match[0]
            got, total, filled = values(row)
            if who in filled and got[who]:
                raise ValueError(f"{who} receives votes in their own exclusion")
            if sum(got.values()) != n or total != n:
                raise ValueError(f"transfer of {who} doesn't add up ({sum(got.values())} v {n})")
            if current.get(who) != n:
                raise ValueError(f"{who} held {current.get(who)} ballots but {n} were transferred")
            steps.append({"excluded": who, "n": n, "to": {k: v for k, v in got.items() if k != who and v}, "held_before": dict(current)})
            current = {k: v + got.get(k, 0) for k, v in current.items() if k != who}
        elif re.match(r"progressive total", label, re.I) or re.match(r"final total", label, re.I):
            got, total, filled = values(row)
            shown = {k: got[k] for k in filled}
            if set(shown) != set(current) or any(shown[k] != current[k] for k in current):
                raise ValueError(f"'{label}' row doesn't match the running count")
            if total and total != formal:
                raise ValueError(f"'{label}' total {total} isn't the formal vote {formal}")
            if re.match(r"final total", label, re.I):
                final = dict(current)
        else:
            raise ValueError(f"unknown row: {label[:80]}")
    if first is None:
        raise ValueError("no first preference row")
    return {"names": names, "formal": formal, "first": first, "steps": steps,
            "remaining": dict(current), "final": final}


def find(names, wanted):
    """The table's column for a candidate named in the commission's other pages (same spelling, any case)."""
    k = _key(wanted)
    hit = [n for n in names if _key(n) == k]
    if len(hit) == 1:
        return hit[0]
    sur = _key((wanted or "").split(",")[0])
    hit = [n for n in names if _key(n.split(",")[0]) == sur]
    return hit[0] if len(hit) == 1 else None


def exact(dist, coal, on, other, tcp=None):
    """Exact answer from the full count.
    coal, on, other: the Coalition winner, the One Nation candidate and the candidate the Coalition beat,
    as named on the commission's other pages. tcp: the commission's two-candidate count {name: votes},
    used only if the distribution stopped before two candidates were left.
    Returns a dict with 'verdict' ('yes', 'no' or 'close'), a plain-English 'reason' and the working."""
    names = dist["names"]
    c, o, n = find(names, coal), find(names, other), find(names, on)
    if not c or not o:
        raise ValueError("Coalition winner or runner-up is not in the distribution table")
    if not n:
        return None
    on_fp = dist["first"][n]
    excl = [s["excluded"] for s in dist["steps"]]
    two_left = len(dist["remaining"]) == 2
    if two_left:
        if set(dist["remaining"]) != {c, o}:
            raise ValueError("the full count's final two isn't the commission's two-candidate count")
        Cf, Of = dist["remaining"][c], dist["remaining"][o]
    else:
        if not tcp or find(list(tcp), coal) is None:
            raise ValueError("distribution stopped early and no two-candidate count was given")
        Cf, Of = tcp[find(list(tcp), coal)], tcp[find(list(tcp), other)]
    if Cf <= Of:
        raise ValueError("the Coalition candidate didn't win the full count")
    base = {"on_first": on_fp, "final_coalition": Cf, "final_runner": Of,
            "own_coalition": dist["first"][c], "own_runner": dist["first"][o]}
    if n not in excl:
        if n in dist["remaining"] and two_left:
            return {**base, "verdict": "no", "reason": "One Nation finished in the final two, so its preferences were never handed out"}
        # the count stopped with someone over half the vote before One Nation was knocked out
        if dist["remaining"].get(c, 0) * 2 > dist["formal"]:
            return {**base, "verdict": "no", "reason": "The Coalition had over half the vote before One Nation's preferences were counted"}
        raise ValueError("One Nation was never knocked out and the Coalition had no majority")
    k = excl.index(n)
    step = dist["steps"][k]
    pile = step["n"]
    picked_up = pile - on_fp
    to_c, to_o = step["to"].get(c, 0), step["to"].get(o, 0)
    to_rest = pile - to_c - to_o  # went to candidates knocked out later (or still in when the count stopped)
    # a = One Nation first-preference ballots that ended with the Coalition, b = with the runner-up, a + b = on_fp
    a_lo, a_hi = max(0, to_c - picked_up), min(on_fp, to_c + to_rest)
    b_lo, b_hi = max(0, to_o - picked_up), min(on_fp, to_o + to_rest)
    a_lo, a_hi = max(a_lo, on_fp - b_hi), min(a_hi, on_fp - b_lo)
    if a_lo > a_hi:
        raise ValueError("full count is inconsistent")
    # without One Nation-first ballots the Coalition has Cf - a, the runner-up Of - (on_fp - a):
    # the Coalition loses when a > (Cf - Of + on_fp) / 2
    need = (Cf - Of + on_fp) / 2
    work = {**base, "on_pile": pile, "picked_up": picked_up, "to_coalition": to_c, "to_runner": to_o, "to_others": to_rest,
            "on_to_coalition_lo": a_lo, "on_to_coalition_hi": a_hi, "needed": need, "excluded_order": k + 1,
            "on_split_lo": round(a_lo / on_fp * 100, 1) if on_fp else None,
            "on_split_hi": round(a_hi / on_fp * 100, 1) if on_fp else None,
            "needed_split": round(need / on_fp * 100, 1) if on_fp else None}
    def without(a):
        return Cf - a, Of - (on_fp - a)
    if a_lo > need:
        cl, ol = without(a_lo)
        return {**work, "verdict": "yes", "without_coalition": cl, "without_runner": ol,
                "reason": "Decided by One Nation preferences, on the commission's full count"}
    if a_hi <= need:
        ch, oh = without(a_hi)
        return {**work, "verdict": "no", "without_coalition": ch, "without_runner": oh,
                "reason": "The Coalition would still have won without One Nation-first ballots, on the commission's full count"}
    return {**work, "verdict": "close",
            "reason": ("On the commission's full count it depends on " + f"{picked_up:,}" +
                       " ballots One Nation picked up from candidates knocked out before it, which the count doesn't separate")}
