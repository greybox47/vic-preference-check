# Preference Check — Victoria 2026

Which Liberal and National seats at the 28 November 2026 Victorian state election were decided by One Nation preferences?

One page, every Coalition seat, every polling place. Every vote count links to the Victorian Electoral Commission (VEC) page it came from. Estimates are labelled as estimates.

## The test

Take out every ballot that put One Nation first. If the Liberal or National candidate would then have lost to whoever they actually beat, One Nation preferences decided the seat.

## How it works

1. **Scrape** – `scripts/scrape_vec.py` reads every district's results page and both of its voting-centre pages (first preferences, and the two-candidate-preferred count, at every polling place, early voting centre and declaration-vote batch).
2. **Parse** – `scripts/parse_booths.py` turns those tables into per-polling-place records and checks that they add up to the VEC's seat totals. (The VEC's pages split hyphenated names over two lines; the parser rejoins them using the seat page's candidate list.)
3. **One Nation's split, seat by seat** – `scripts/booth_model.py` and `scripts/seat_chance.py`. Every ballot ends with one of the final two, so at each polling place the Coalition's gain after preferences equals the share of each other candidate's voters who ranked the Coalition higher. Thirty-odd polling places per seat give that seat's own One Nation split. Smaller parties are anchored to statewide polling-place estimates; One Nation's split leans on other seats only as much as the measured seat-to-seat spread allows.
4. **Chance and stress tests** – each seat gets the chance that the Coalition would have lost without One Nation-first ballots, re-run with seats differing twice as much, small parties' splits looser, and polling-day and early votes only. **Confirmed** = every test at 95% or more. **Very likely** = every test at 90% or more. **Too close to call** = in between. **Probably not** = under 15%. **No** = 5% or less in every test, won outright, won against One Nation, or a margin bigger than One Nation preferences can explain.
5. **Final-two check** – `scripts/final_two.py` checks who is knocked out third (Coalition, Labor, One Nation, Greens) using a ranking model fitted to the polling-place counts. Verdicts use the VEC's chosen final two; where our check says a different final two is plausible, the verdict has to hold under both.
6. **Seats still in doubt** – where the VEC hasn't settled the final two there's no two-candidate count; those seats are worked out for each possible final two, marked as estimates and never marked confirmed.
7. **Exact answers** – once a seat's full count of preferences is published, it replaces the estimate (see below).
8. **Build** – `scripts/build.py` writes `data/results.json` and a copy inside `index.html`, so the page works even when opened straight from a folder.

## Putting it online

Push this folder to a GitHub repo, then in **Settings → Pages** choose **Deploy from a branch → main → / (root)**. No build step.

## Updating

- **Automatic**: `.github/workflows/update-data.yml` runs every Monday at 9am Perth time, tests the full-count reader, rescrapes the VEC (about 260 page loads, plus each declared seat's full count) and commits new data only if the count changed.
- **Manual**: on GitHub, **Actions → Update results from the VEC → Run workflow**.
- **Refresh button**: reloads `data/results.json` without reloading the page.
- **Locally**:
  ```
  pip install -r requirements.txt
  python scripts/scrape_vec.py data/vec_raw.json data/vec_booths_raw.json data/vec_dist_raw.json
  python scripts/build.py data/vec_raw.json data/vec_booths_raw.json data/results.json
  python -m http.server   # then open http://localhost:8000
  ```

## When the VEC publishes full preference distributions

After declaring each seat, the VEC publishes its full count of preferences (in 2022 the seat page linked it as "Distributions"). The weekly update fetches it (`data/vec_dist_raw.json`) and `scripts/distribution.py` reads it, checking that every row adds up; a page that doesn't add up is never used, and the seat keeps its estimate with a note saying so.

The full count shows where One Nation's whole pile went when it was knocked out, but that pile can include ballots it picked up from candidates knocked out earlier, and the count doesn't separate them. So the answer is worked out at both extremes: as if the picked-up ballots all went to the Coalition, and as if they all went the other way. Where both give the same answer, the seat's verdict is exact (Yes or No) and replaces the estimate; the estimate is kept alongside for comparison. Where they don't, the seat stays too close to call and says why.

Tested on the VEC's real 2022 pages (`tests/`), and the weekly update runs those tests before it rebuilds anything.

## Sources

- Victorian Electoral Commission, 2026 district results: https://www.vec.vic.gov.au/results/2026-results/district-election-page
- Coalition / One Nation how-to-vote arrangement: AAP via news.com.au, 10 November 2026.
- 2025 federal One Nation → Coalition flow (74.5%): CityNews, "How preference power upended the Victorian election".
- Antony Green, "Lessons for the NSW Election from Victoria", 29 November 2026.

Public record only. If you find an error, open an issue with the supporting source.
