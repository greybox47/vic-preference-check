"""The full preference count reader, tested on the commission's real 2022 pages.

One Nation didn't stand in these 2022 seats, so another candidate stands in for it: the arithmetic is the
same whoever is knocked out. Every expected figure below was worked out by hand from the 2022 tables."""
import copy
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import distribution as D  # noqa: E402
from build import apply_exact  # noqa: E402


def load(seat):
    return D.table_from_html(open(os.path.join(HERE, "fixtures", f"{seat}_2022.html"), encoding="utf-8").read())


def test_every_row_adds_up_and_the_winners_are_right():
    winners = {"morwell": "CAMERON, Martin", "benambra": "TILLEY, Bill", "mildura": "BENHAM, Jade", "ripon": "HAYLETT, Martha"}
    for seat, who in winners.items():
        d = D.parse(load(seat))
        assert len(d["remaining"]) == 2
        assert max(d["remaining"], key=d["remaining"].get) == who
        assert sum(d["remaining"].values()) == d["formal"]


def test_decided_when_even_the_worst_case_is_over_the_line():
    # Morwell, with Harriman (6,710 first preferences, knocked out last with 10,883) standing in for One Nation.
    # At least 9,658 - 4,173 = 5,485 of his own ballots went to Cameron; 5,265.5 were enough to decide it.
    d = D.parse(load("morwell"))
    ex = D.exact(d, "CAMERON, Martin", "HARRIMAN, Dale", "MAXFIELD, Kate")
    assert ex["verdict"] == "yes"
    assert (ex["on_to_coalition_lo"], ex["on_to_coalition_hi"], ex["needed"]) == (5485, 6710, 5265.5)
    assert (ex["without_coalition"], ex["without_runner"]) == (23541 - 5485, 19720 - 1225)


def test_not_decided_when_even_the_best_case_falls_short():
    # Benambra, with Tait standing in: at most 1,635 of his 5,375 went to Tilley; 3,076 would have been needed.
    d = D.parse(load("benambra"))
    ex = D.exact(d, "TILLEY, Bill", "TAIT, Mark", "HAWKINS, Jacqui")
    assert ex["verdict"] == "no"
    assert (ex["on_to_coalition_lo"], ex["on_to_coalition_hi"], ex["needed"]) == (589, 1635, 3076.0)


def test_close_when_the_picked_up_ballots_could_swing_it():
    # Mildura, with Milne standing in: knocked out with two others still in, so 629 of his pile went to
    # candidates knocked out later. Between 360 and 1,716 of his own reached Benham; 1,308 needed.
    d = D.parse(load("mildura"))
    ex = D.exact(d, "BENHAM, Jade", "MILNE, Glenn", "CUPPER, Ali")
    assert ex["verdict"] == "close"
    assert (ex["on_to_coalition_lo"], ex["on_to_coalition_hi"], ex["needed"]) == (360, 1716, 1308.0)


def test_one_nation_in_the_final_two_is_never_decided():
    d = D.parse(load("mildura"))
    assert D.exact(d, "BENHAM, Jade", "CUPPER, Ali", "CUPPER, Ali")["verdict"] == "no"


def test_a_misread_number_is_refused_not_used():
    tab = copy.deepcopy(load("morwell"))
    for row in tab["rows"]:
        if row[0].startswith("Transfer of 10883"):
            row[2] = str(int(row[2].replace(",", "")) + 1)  # Cameron gets one extra vote
    with pytest.raises(ValueError):
        D.parse(tab)


def test_the_build_swaps_the_estimate_for_the_exact_answer_and_keeps_the_estimate():
    base = {"seat": "Morwell", "verdict": "close", "reason": "Too close to call on the counts so far",
            "p_decided": 60.0, "p_range": [40.0, 70.0]}
    apply_exact(base, {"Morwell": {"u": "https://example/dist", **load("morwell")}},
                "CAMERON, Martin", "MAXFIELD, Kate", "HARRIMAN, Dale", {"CAMERON, Martin": 23541, "MAXFIELD, Kate": 19720})
    assert base["verdict"] == "yes" and base["p_decided"] == 100.0
    assert base["estimate"] == {"verdict": "close", "p_decided": 60.0, "p_range": [40.0, 70.0]}
    assert base["exact"]["url"] == "https://example/dist"


def test_an_unreadable_page_keeps_the_estimate_and_says_so():
    tab = copy.deepcopy(load("morwell"))
    tab["rows"][0][1] = "1"
    base = {"seat": "Morwell", "verdict": "close", "reason": "Too close to call on the counts so far", "p_decided": 60.0}
    apply_exact(base, {"Morwell": {"u": "https://example/dist", **tab}}, "CAMERON, Martin", "MAXFIELD, Kate", "HARRIMAN, Dale", None)
    assert base["verdict"] == "close" and "exact" not in base and "didn't add up" in base["exact_error"]


def test_the_weekly_scrape_fetches_and_reads_a_full_count(monkeypatch):
    import scrape_vec
    page = open(os.path.join(HERE, "fixtures", "morwell_2022.html"), encoding="utf-8").read()
    seen = []

    def fake_get(url, tries=4, allow_404=False):
        seen.append(url)
        return page if url.endswith("Morwell-Results-Distribution") else None
    monkeypatch.setattr(scrape_vec, "get", fake_get)
    seat_url = "https://www.vec.vic.gov.au/results/2026-results/district-election-page/results-by-district/Morwell-District-results"
    got = scrape_vec.distributions([seat_url, seat_url.replace("Morwell", "Bass")],
                                   [{"s": "Morwell", "dec": True, "dl": None}, {"s": "Bass", "dec": False, "dl": None}])
    assert list(got) == ["Morwell"]  # undeclared seats with no link aren't fetched
    assert D.parse(got["Morwell"])["remaining"] == {"CAMERON, Martin": 23541, "MAXFIELD, Kate": 19720}
    assert all("Bass" not in u for u in seen)
