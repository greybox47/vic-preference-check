"""Build data/results.json (and the copy inside index.html) from the VEC's polling-place results.

Usage:  python scripts/build.py data/vec_raw.json data/vec_booths_raw.json data/results.json

The question for every seat the Liberals or Nationals won:
  Take out every ballot that put One Nation first. Would the Coalition candidate still have won?
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import distribution  # noqa: E402
import parse_booths  # noqa: E402
import seat_chance  # noqa: E402
from booth_model import COAL, group, seat_setup, usable  # noqa: E402
from final_two import FinalTwo, third_vs_independent, decided_if_pair  # noqa: E402

SEAT_URL = 'https://www.vec.vic.gov.au/results/2026-results/district-election-page/results-by-district/{}-District-results'
INDEX_URL = 'https://www.vec.vic.gov.au/results/2026-results/district-election-page'
PARTY = {'Liberal': 'Liberal', 'The Nationals': 'Nationals', 'Australian Labor Party': 'Labor', 'The Greens': 'Greens',
         'One Nation Victoria': 'One Nation', '': 'Independent', 'Victorian Socialists': 'Victorian Socialists',
         'Libertarian (formerly Liberal Democrats)': 'Libertarian'}
GNAME = {'COAL': 'Coalition', 'ALP': 'Labor', 'ON': 'One Nation', 'GRN': 'Greens', 'IND': 'Independent'}
FED_BENCH = 0.75


def party(p):
    return PARTY.get((p or '').strip(), (p or '').strip())


def person(n):
    last, _, first = n.partition(', ')
    def cap(w):
        if w.upper().startswith('MC') and len(w) > 2: return 'Mc' + w[2:].capitalize()
        return '-'.join("'".join(x[:1].upper() + x[1:].lower() for x in part.split("'")) for part in w.split('-'))
    return (first + ' ' + ' '.join(cap(w) for w in last.split(' '))).strip()


def r1(x):
    return None if x is None else round(float(x) * 100, 1)


def tier(p, lo, hi):
    if lo >= 0.95: return 'yes'
    if p >= 0.90 and lo >= 0.90: return 'very_likely'
    if hi <= 0.05: return 'no'
    if p <= 0.15: return 'unlikely'
    return 'close'


def booth_rows(s, c=None, o=None, on=None):
    rows = []
    for b in s['booths']:
        if not b.get('fp'): continue
        f = sum(b['fp'].values())
        row = dict(name=b['booth'], section=b['section'], formal=f, on=b['fp'].get(on) if on else None,
                   c_fp=b['fp'].get(c) if c else None, o_fp=b['fp'].get(o) if o else None)
        if c and b.get('tcp'):
            row.update(c_2cp=b['tcp'].get(c), o_2cp=b['tcp'].get(o), counted=usable(b, s['finalists']))
        rows.append(row)
    return rows


def apply_exact(base, dist_raw, c, o, on_name, tcp):
    """Swap the estimate for the commission's full preference count, when it's published and adds up."""
    raw = (dist_raw or {}).get(base['seat'])
    if not raw:
        return
    if not raw.get('rows'):
        base['exact_error'] = "The commission's full count page has no table yet"
        base['exact_url'] = raw.get('u')
        return
    try:
        dist = distribution.parse(raw)
        ex = distribution.exact(dist, c, on_name, o, tcp=tcp) if on_name else None
    except ValueError as e:
        base['exact_error'] = f"The commission's full count is published but didn't add up when we read it ({e}), so this is still our estimate"
        base['exact_url'] = raw.get('u')
        base['reason'] = base['reason'] + '. ' + base['exact_error']
        return
    if ex is None:
        return
    base['estimate'] = dict(verdict=base['verdict'], p_decided=base.get('p_decided'), p_range=base.get('p_range'))
    if 'on_to_coalition_lo' in ex:
        lo, hi, n = ex['on_to_coalition_lo'], ex['on_to_coalition_hi'], ex['on_first']
        mid = round((lo + hi) / 2)
        mm = lambda x: ex['final_coalition'] - ex['final_runner'] + n - 2 * x
        base['bars'] = dict(exact=True, own_c=ex['own_coalition'], own_o=ex['own_runner'], final_c=ex['final_coalition'],
                            final_o=ex['final_runner'], on=n, on_c=mid, on_o=n - mid, on_c_lo=lo, on_c_hi=hi, m_max=mm(lo), m_min=mm(hi))
    base['exact'] = dict(url=raw['u'], updated=raw.get('upd'), **{k: v for k, v in ex.items() if k not in ('verdict', 'reason')})
    base['verdict'], base['reason'] = ex['verdict'], ex['reason']
    if ex['verdict'] == 'yes':
        base['p_decided'], base['p_range'] = 100.0, [100.0, 100.0]
    elif ex['verdict'] == 'no':
        base['p_decided'], base['p_range'] = 0.0, [0.0, 0.0]


def build(seat_raw, booth_raw, dist_raw=None):
    for d in seat_raw:
        parse_booths.PARTY[d['s']] = {n: p for n, p, v in d['fp']}
    booths = parse_booths.parse(booth_raw)
    status = {d['s']: d for d in seat_raw}
    analysed, pri, eb = seat_chance.run(booths)
    by_seat = {a['seat']: a for a in analysed}
    ft = FinalTwo(booths)
    from booth_model import pooled
    fo = pooled(booths, 'ON')[0]

    seats = []
    for s in booths:
        name = s['seat']
        partyof = {c['name']: c['party'] for c in s['candidates']}
        F = sum(s['fp_total'].values())
        on_name = next((n for n in partyof if partyof[n] == 'One Nation Victoria'), None)
        prim = sorted(s['fp_total'].items(), key=lambda kv: -kv[1])
        base = dict(seat=name, url=SEAT_URL.format(name.replace(' ', '-')), fp_url=s['fp_url'], tcp_url=s.get('tcp_url'),
                    updated=s.get('fp_updated'), formal=F, on_votes=s['fp_total'].get(on_name, 0) if on_name else 0,
                    on_pct=r1(s['fp_total'].get(on_name, 0) / F) if on_name else 0,
                    declared=bool(status.get(name, {}).get('dec')),
                    primaries=[dict(name=person(n), party=party(partyof[n]), votes=v, pct=r1(v / F)) for n, v in prim])

        if not s.get('finalists'):  # VEC has not settled the final two: estimate only
            k = ft.run(s)
            if k['p_coal_win'] < 0.2:
                continue
            coal_lead = max((n for n in partyof if partyof[n] in COAL), key=lambda n: s['fp_total'][n])
            scen = {}
            for g in ('ALP', 'GRN'):
                dd = decided_if_pair(s, g, ft.BA, ft.BO, ft.BG)
                if dd: scen['Coalition v ' + GNAME[g]] = dict(coalition_wins=r1(dd['p_coal_win']), decided=r1(dd['p_decided']))
            pairs = {kk.replace('COAL', 'Coalition').replace('ALP', 'Labor').replace('ON', 'One Nation').replace('GRN', 'Greens').replace('/', ' v '): r1(v)
                     for kk, v in sorted(k['pairs'].items(), key=lambda kv: -kv[1])}
            on_final = sum(v for kk, v in k['pairs'].items() if 'ON' in kk.split('/'))
            ds = [x['decided'] / 100 for x in scen.values()]
            lo_, hi_ = (min(ds), max(ds)) if ds else (0, 0)
            # One Nation in the final two means its preferences are never handed out
            lo_ *= (1 - on_final); hi_ *= (1 - on_final)
            mid = (lo_ + hi_) / 2
            if on_final >= 0.9:
                v, why = 'no', 'Expected to finish Coalition v One Nation, so One Nation preferences are never handed out'
            else:
                v = tier(mid, lo_, hi_)
                if v == 'yes': v = 'very_likely'
                why = 'Estimate only: the commission has not settled the final two or published a two-candidate count for this seat'
            base.update(counting=True, winner=person(coal_lead), winner_party=party(partyof[coal_lead]), runner_party='not settled',
                        scenarios=scen, model_pairs=pairs, p_decided=r1(mid), p_range=[r1(lo_), r1(hi_)], verdict=v, reason=why,
                        booths=booth_rows(s, on=on_name, c=coal_lead))
            seats.append(base)
            continue

        st = seat_setup(s)
        if not st:
            continue
        c, o = st['c'], st['o']
        T = s['tcp_total']
        counted_c, counted_o = T[c], T[o]
        a = by_seat.get(name)
        if a is None:
            # Coalition finalist but not analysed: lost, One Nation runner-up, or no One Nation candidate
            if counted_c <= counted_o:
                continue
            reason = ('One Nation came second, so its preferences were never handed out' if partyof[o] == 'One Nation Victoria'
                      else 'No One Nation candidate' if not on_name else 'Not tested')
            base.update(counting=False, winner=person(c), winner_party=party(partyof[c]), runner=person(o), runner_party=party(partyof[o]),
                        tcp_pct=r1(counted_c / (counted_c + counted_o)), tcp_coverage=r1((counted_c + counted_o) / F),
                        margin_votes=round((counted_c - counted_o) / (counted_c + counted_o) * F), verdict='no', reason=reason, p_decided=0.0,
                        booths=booth_rows(s, c, o, on_name))
            seats.append(base)
            continue

        p_main = a['p_decided']; lo, hi = a['p_range']
        fin = {'basis': 'commission'}
        if st['opp'] in ('ALP', 'GRN'):
            k = ft.run(s)
            vec_pair = '/'.join(sorted(('COAL', st['opp'])))
            pv = k['pairs'].get(vec_pair, 0.0)
            fin = dict(basis='commission', check_agrees=r1(pv))
            if pv < 0.8:
                alt = max((pp for pp in k['pairs'] if pp != vec_pair), key=lambda pp: k['pairs'][pp])
                alt_other = [g for g in alt.split('/') if g != 'COAL']
                fin['alternative'] = ' v '.join(GNAME[g] for g in alt.split('/'))
                if 'COAL' not in alt.split('/'):
                    fin['alternative_note'] = 'the Coalition would not be in the final two'
                elif alt_other == ['ON']:
                    fin['alternative_note'] = 'One Nation would be the runner-up, so its preferences would never be handed out'
                else:
                    dd = decided_if_pair(s, alt_other[0], ft.BA, ft.BO, ft.BG)
                    fin['alternative_decided'] = r1(dd['p_decided']) if dd else None
                    fin['alternative_coalition_wins'] = r1(dd['p_coal_win']) if dd else None
        elif st['opp'] == 'IND':
            t3 = third_vs_independent(s, c, o, a['others'], fo)
            fin = dict(basis='commission', out_third={GNAME.get(kk, kk): r1(v) for kk, v in t3.items()})

        # where the commission's final two may be wrong, the verdict must hold under both
        if fin.get('alternative'):
            alt = (fin.get('alternative_decided') or 0) / 100
            lo, hi = min(lo, alt), max(hi, alt)
            fin['verdict_must_hold_both'] = True
        cprim = a['coalition_primary']
        v = tier(p_main, lo, hi)
        if cprim / F > 0.5:
            v, reason = 'no', 'Won outright on first preferences (over 50%)'
        elif a['breakeven'] > 1 and v == 'no':
            reason = 'Winning margin is bigger than every One Nation vote in the seat'
        else:
            reason = None
        if reason is None and fin.get('verdict_must_hold_both') and v in ('close', 'unlikely') and tier(p_main, *a['p_range']) != v:
            reason = (f"Depends on the final two: on the commission's {GNAME[st['opp']]} count it is {r1(a['p_decided'])}%, "
                      f"but if it ends up {fin['alternative']} it is {fin.get('alternative_decided', 0)}%"
                      + (f". In that case the {fin['alternative'].split(' v ')[1]} would most likely win the seat outright" if (fin.get('alternative_coalition_wins') or 100) < 50 else ''))
        if reason is None:
            reason = {'yes': 'Decided by One Nation preferences: holds in every test',
                      'very_likely': 'Very likely decided by One Nation preferences',
                      'close': 'Too close to call on the counts so far',
                      'unlikely': 'Probably not decided by One Nation preferences',
                      'no': 'One Nation preferences helped, but the Coalition would still have won without them'}[v]
        runs = a['runs']
        base.update(
            counting=False, winner=person(c), winner_party=party(partyof[c]), runner=person(o), runner_party=party(partyof[o]),
            tcp_pct=r1(a['with_share']), tcp_counted_pct=r1(counted_c / (counted_c + counted_o)),
            tcp_coverage=r1((counted_c + counted_o) / F), margin_votes=round(a['margin']),
            booths_counted=a['n_booths'], booths_total=a['booths_total'],
            on_flow=r1(a['on_flow']), on_lo=r1(a['on_lo']), on_hi=r1(a['on_hi']), breakeven=r1(a['breakeven']),
            on_to_winner=round(a['on_to_c']), on_to_runner=round(a['on_to_o']), without_on=r1(a['without_on']),
            p_decided=r1(p_main), p_range=[r1(lo), r1(hi)], solid=bool(a['breakeven'] <= FED_BENCH and v == 'yes'),
            tests={'Main estimate': r1(runs['main']['p_decided']),
                   'Seats differ twice as much': r1(runs['seats_differ_twice_as_much']['p_decided']),
                   'Small parties looser': r1(runs['loose_minor_parties']['p_decided']),
                   'Polling day and early votes only': r1(runs['polling_day_and_early_only']['p_decided'])},
            final_two=fin, verdict=v, reason=reason, booths=booth_rows(s, c, o, on_name))
        # the votes behind the bars: own first preferences, the final count, and One Nation's part of each
        ON = a['on_votes']
        final_c = round(a['with_share'] * F)
        on_c = round(a['on_to_c'])
        base['bars'] = dict(exact=False, own_c=s['fp_total'][c], own_o=s['fp_total'][o], final_c=final_c, final_o=F - final_c,
                            on=ON, on_c=on_c, on_o=ON - on_c, on_c_lo=round(ON * a['on_lo']), on_c_hi=round(ON * a['on_hi']),
                            # Liberal minus opponent once One Nation-first ballots are out, at each end of the split's range
                            m_max=round(a['margin'] + ON * (1 - 2 * a['on_lo'])), m_min=round(a['margin'] + ON * (1 - 2 * a['on_hi'])))
        if cprim / F <= 0.5:
            base['exact_possible'] = True
            apply_exact(base, dist_raw, c, o, on_name, {c: counted_c, o: counted_o})
        seats.append(base)

    coal = [x for x in seats if x['verdict'] != 'not_coalition']
    settled = [x for x in coal if not x['counting']]
    counting = [x for x in coal if x['counting']]
    tiers = ['yes', 'very_likely', 'close', 'unlikely', 'no']
    tally = {t: sum(1 for x in settled if x['verdict'] == t) for t in tiers}
    tally_counting = {t: sum(1 for x in counting if x['verdict'] == t) for t in tiers}
    expected = sum((x.get('p_decided') or 0) / 100 for x in settled)
    exact_n = sum(1 for x in settled if x.get('exact'))
    upd = sorted({x['updated'] for x in seats if x.get('updated')})
    return dict(
        generated_utc=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        vec_last_updated=upd[-1] if upd else None, index_url=INDEX_URL,
        districts=len(booths), declared=sum(1 for d in seat_raw if d.get('dec')),
        polling_places=sum(len(s['booths']) for s in booths),
        coalition_settled=len(settled), liberal_settled=sum(1 for x in settled if x['winner_party'] == 'Liberal'),
        nationals_settled=sum(1 for x in settled if x['winner_party'] == 'Nationals'),
        tally=tally, tally_counting=tally_counting, expected_settled=round(expected, 1),
        exact_seats=exact_n, exact_possible=sum(1 for x in settled if x.get('exact_possible')),
        exact_unreadable=sum(1 for x in settled if x.get('exact_error')),
        flows={'Coalition v Labor': {k: r1(v) for k, v in pri['ALP'].items()},
               'Coalition v Greens': {k: r1(v) for k, v in pri['GRN'].items()},
               'Coalition v One Nation': {k: r1(v) for k, v in fo.items()}},
        on_spread={k: dict(mean=r1(v['mu']), seat_to_seat=r1(v['tau']), seats=v['n']) for k, v in eb.items()},
        federal_benchmark=FED_BENCH * 100,
        seats=sorted(seats, key=lambda x: x['seat']))


def embed_into_page(res, page=None):
    """Keep a copy of the results inside index.html so the page works even when it can't fetch data/results.json."""
    page = page or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'index.html')
    html = open(page, encoding='utf-8').read()
    blob = json.dumps(res, separators=(',', ':')).replace('<', '\\u003c')
    new, n = re.subn(r'<!--DATA-->.*?<!--/DATA-->', lambda m: '<!--DATA-->' + blob + '<!--/DATA-->', html, count=1, flags=re.S)
    if n != 1:
        sys.exit('index.html has no <!--DATA--> marker; page not updated')
    open(page, 'w', encoding='utf-8').write(new)


if __name__ == '__main__':
    seat_raw = json.load(open(sys.argv[1]))
    booth_raw = json.load(open(sys.argv[2]))
    dist_path = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), 'vec_dist_raw.json')
    dist_raw = json.load(open(dist_path)) if os.path.exists(dist_path) else {}
    res = build(seat_raw, booth_raw, dist_raw)
    json.dump(res, open(sys.argv[3], 'w'), separators=(',', ':'))
    embed_into_page(res)
    print('settled Coalition seats', res['coalition_settled'], res['tally'], '| counting', res['tally_counting'], '| expected', res['expected_settled'],
          '| full count used', res['exact_seats'], '| full count unreadable', res['exact_unreadable'])
