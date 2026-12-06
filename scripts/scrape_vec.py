"""Scrape the Victorian Electoral Commission's 2026 district results.

Writes two files, exactly as the VEC publishes the figures:
  data/vec_raw.json         one record per district: first preferences and the two-candidate-preferred (2CP) count
  data/vec_booths_raw.json  every polling place in every district: first preferences and 2CP, with the page address

  data/vec_dist_raw.json    the commission's full preference count for each seat, once it is published
                            (it goes up after the seat is declared)

Usage:  python scripts/scrape_vec.py data/vec_raw.json data/vec_booths_raw.json [data/vec_dist_raw.json]
"""
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import distribution  # noqa: E402

BASE = "https://www.vec.vic.gov.au"
INDEX = BASE + "/results/2026-results/district-election-page"
HEADERS = {"User-Agent": "Mozilla/5.0 (vic-preference-check; public-record research)"}


def num(text):
    digits = re.sub(r"[^0-9]", "", text or "")
    return int(digits) if digits else None


def get(url, tries=4, allow_404=False):
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=40)
            if allow_404 and r.status_code == 404:
                return None
            r.raise_for_status()
            return r.text
        except requests.RequestException:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def district_links():
    soup = BeautifulSoup(get(INDEX), "lxml")
    links = []
    for a in soup.select('a[href*="results-by-district/"]'):
        href = a["href"].split("#")[0]
        if href.endswith("-District-results"):
            url = href if href.startswith("http") else BASE + href
            if url not in links:
                links.append(url)
    return links


def parse(url, html):
    soup = BeautifulSoup(html, "lxml")
    seat = url.rsplit("/", 1)[-1].replace("-District-results", "").replace("-", " ")
    fp, tcp = [], []
    for table in soup.find_all("table"):
        head = " | ".join(th.get_text(" ", strip=True) for th in table.find_all("th"))
        rows = [[td.get_text(" ", strip=True) for td in tr.find_all("td")] for tr in table.find_all("tr")]
        rows = [r for r in rows if len(r) >= 3]
        if re.search(r"1st pref", head, re.I):
            fp += [[r[0], r[1], num(r[2])] for r in rows if r[0]]
        elif re.search(r"Preferred votes", head, re.I):
            # VEC column order here is Party | Candidate | Preferred votes
            tcp += [[r[1], r[0], num(r[2])] for r in rows if r[1]]
    text = re.sub(r"\s+", " ", soup.get_text(" "))

    def grab(pattern):
        m = re.search(pattern, text)
        return m.group(1) if m else None

    return {
        "s": seat,
        "u": grab(r"Last updated:\s*([A-Za-z]+, \d+ [A-Za-z]+ \d{4} [\d:]+)"),
        "e": num(grab(r"Total enrolled voters:\s*([\d,]+)")),
        "f": num(grab(r"Formal votes:\s*([\d,]+)")),
        "i": num(grab(r"Informal votes:\s*([\d,]+)")),
        "t": num(grab(r"Total votes:\s*([\d,]+)")),
        "dec": "will display here when we know the result" not in text,
        "rm": bool(re.search(r"removed the 2-candidate-preferred", text, re.I)),
        "dl": next(((a["href"] if a["href"].startswith("http") else BASE + a["href"])
                    for a in soup.find_all("a", href=True)
                    if re.search(r"distribut", a["href"] + " " + a.get_text(" "), re.I) and "results-by-district" in a["href"]), None),
        "fp": fp,
        "tcp": tcp,
    }


def booth_table(url, html):
    """One voting-centre page: header cells as lists of text pieces, body rows as lists of cell text (same shape as the browser export)."""
    if html is None:
        return {'u': url, 'status': 404}
    soup = BeautifulSoup(html, "lxml")
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    m = re.search(r"Last updated:\s*([A-Za-z]+, \d+ [A-Za-z]+ \d{4} [\d:]+)", text)
    table = soup.find("table")
    if table is None:
        return {'u': url, 'upd': m.group(1) if m else None, 'none': True}
    head = [[re.sub(r"\s+", " ", t).strip() for t in th.stripped_strings] for th in table.find_all("th")]
    rows = [[re.sub(r"\s+", " ", td.get_text(" ")).strip() for td in tr.find_all("td")] for tr in table.find_all("tr")]
    return {'u': url, 'upd': m.group(1) if m else None, 'head': head, 'rows': [r for r in rows if r]}


def booths(links):
    jobs = []
    for s in links:
        stem = s.rsplit("/", 1)[-1]
        jobs.append((s.rsplit("/", 1)[-1].replace("-District-results", "").replace("-", " "),
                     f"{s}/{stem}-by-voting-centre", f"{s}/{stem.replace('-District-results', '')}-2CP-results-by-voting-centre"))
    def one(job):
        seat, fu, tu = job
        return {'seat': seat, 'fp': booth_table(fu, get(fu)), 'tcp': booth_table(tu, get(tu, allow_404=True))}
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(one, jobs))


def distributions(links, data):
    """The full preference count for every seat that has one. The commission links it from the seat's page once
    it is published (in 2022 the link was 'Distributions'); for a declared seat with no link yet, the 2022
    address pattern is tried. A page that can't be read is recorded, never guessed at."""
    def one(pair):
        url, d = pair
        if not d.get("dl") and not d.get("dec"):
            return None
        stem = url.rsplit("/", 1)[-1].replace("-District-results", "")
        tries = [d["dl"]] if d.get("dl") else [f"{url}/{stem}-Results-Distribution", f"{url}/{stem.lower()}-results-distribution"]
        for u in tries:
            try:
                html = get(u, allow_404=True)
            except requests.RequestException as e:
                return d["s"], {"u": u, "error": str(e)[:200]}
            if html is None:
                continue
            tab = distribution.table_from_html(html)
            if tab is None:
                return d["s"], {"u": u, "none": True}
            m = re.search(r"Last updated:\s*([A-Za-z]+, \d+ [A-Za-z]+ \d{4} [\d:]+)", re.sub(r"\s+", " ", BeautifulSoup(html, "lxml").get_text(" ")))
            return d["s"], {"u": u, "upd": m.group(1) if m else None, **tab}
        return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(x for x in pool.map(one, zip(links, data)) if x)


def main(out_path, booth_path=None, dist_path=None):
    links = district_links()
    if len(links) < 80:
        sys.exit(f"Only found {len(links)} districts on the VEC index page; refusing to overwrite data.")
    with ThreadPoolExecutor(max_workers=6) as pool:
        pages = list(pool.map(get, links))
    data = [parse(u, h) for u, h in zip(links, pages)]
    bad = [d["s"] for d in data if len(d["fp"]) < 2]
    if bad:
        sys.exit(f"Could not read first preferences for: {', '.join(bad)}; refusing to overwrite data.")
    with open(out_path, "w") as f:
        json.dump(data, f, indent=1)
    print(f"Saved {len(data)} districts to {out_path}")
    if booth_path:
        b = booths(links)
        missing = [x['seat'] for x in b if not x['fp'].get('rows')]
        if missing:
            sys.exit(f"No polling-place first preferences for: {', '.join(missing)}; refusing to overwrite data.")
        with open(booth_path, "w") as f:
            json.dump(b, f)
        print(f"Saved polling places for {len(b)} districts to {booth_path}")
    if dist_path:
        dd = distributions(links, data)
        with open(dist_path, "w") as f:
            json.dump(dd, f)
        print(f"Saved full preference counts for {sum(1 for v in dd.values() if v.get('rows'))} districts to {dist_path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/vec_raw.json", sys.argv[2] if len(sys.argv) > 2 else "data/vec_booths_raw.json",
         sys.argv[3] if len(sys.argv) > 3 else "data/vec_dist_raw.json")
