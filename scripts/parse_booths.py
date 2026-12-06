"""Turn the VEC voting-centre tables into clean per-booth records. Usage: parse_booths.py booth_raw.json booths.json"""
import json, re, sys

SKIP = re.compile(r'^(Total |Percentage of formal|Ordinary votes$|Ordinary votes total|Early voting centres$|Early votes total|Declaration votes$|Declaration votes total)', re.I)

def num(x):
    x = re.sub(r'[^0-9]', '', x or '')
    return int(x) if x else 0

PARTY = {}  # seat -> {candidate name: party}, from the seat results page

def cands(head, seat=None):
    out = []
    for cell in head:
        if not cell: continue
        if cell[0] in ('Informal votes', 'Total votes polled', 'Miss-sorts'): out.append((cell[0], None)); continue
        known = PARTY.get(seat, {})
        if len(cell) >= 2 and cell[0] not in known and (cell[0] + '-' + cell[1]) in known:
            cell = [cell[0] + '-' + cell[1]] + cell[2:]   # hyphenated name split over two lines on the VEC page
        elif len(cell) >= 2 and ',' not in cell[0] and ',' in cell[1]:
            cell = [cell[0] + '-' + cell[1]] + cell[2:]
        name = cell[0]
        party = PARTY.get(seat, {}).get(name, cell[1] if len(cell) > 1 else '')
        out.append((name, party))
    return out

def section_of(rows):
    sec, res = 'Ordinary', []
    for r in rows:
        lab = r[0]
        if re.match(r'^Ordinary votes$', lab): sec = 'Ordinary'; continue
        if re.match(r'^Early voting centres$', lab): sec = 'Early'; continue
        if re.match(r'^Declaration votes$', lab): sec = 'Declaration'; continue
        if SKIP.match(lab) or all(c == '' for c in r[1:]): continue
        res.append((sec, r))
    return res

def parse(raw):
    out = []
    for s in raw:
        fp, tcp = s['fp'], s['tcp']
        fc = cands(fp['head'], s['seat'])
        names = [n for n, p in fc if p is not None]
        parties = {n: p for n, p in fc if p is not None}
        ix_inf = [n for n, p in fc].index('Informal votes'); ix_tot = [n for n, p in fc].index('Total votes polled')
        total_row = next(r for r in fp['rows'] if r[0].startswith('Total first preference'))
        seat = dict(seat=s['seat'], fp_url=fp['u'], fp_updated=fp.get('upd'), candidates=[dict(name=n, party=parties[n]) for n in names],
                    fp_total={n: num(total_row[1 + i]) for i, n in enumerate(names)})
        booths = {}
        for sec, r in section_of(fp['rows']):
            booths[r[0]] = dict(booth=r[0], section=sec, fp={n: num(r[1 + i]) for i, n in enumerate(names)},
                                informal=num(r[1 + ix_inf]), total=num(r[1 + ix_tot]))
        if tcp.get('rows'):
            tc = cands(tcp['head'], s['seat']); tn = [n for n, p in tc if p is not None]
            labels = [n for n, p in tc]
            ims = labels.index('Miss-sorts') if 'Miss-sorts' in labels else None
            trow = next(r for r in tcp['rows'] if r[0].startswith('Total two candidate'))
            seat.update(tcp_url=tcp['u'], tcp_updated=tcp.get('upd'), finalists=tn,
                        tcp_total={n: num(trow[1 + i]) for i, n in enumerate(tn)})
            for sec, r in section_of(tcp['rows']):
                b = booths.setdefault(r[0], dict(booth=r[0], section=sec, fp=None))
                b['tcp'] = {n: num(r[1 + i]) for i, n in enumerate(tn)}
                b['misssort'] = num(r[1 + ims]) if ims is not None else 0
        else:
            seat.update(tcp_url=None, finalists=None)
        seat['booths'] = list(booths.values())
        out.append(seat)
    return out


def main(src, dst, seatfile=None):
    if seatfile:
        for d in json.load(open(seatfile)):
            PARTY[d['s']] = {n: p for n, p, v in d['fp']}
    out = parse(json.load(open(src)))
    json.dump(out, open(dst, 'w'), indent=1)
    # report
    for s in out:
        fsum = sum(sum(b['fp'].values()) for b in s['booths'] if b.get('fp'))
        tot = sum(s['fp_total'].values())
        if fsum != tot: print('FP booth sum mismatch', s['seat'], fsum, tot)
        if s['finalists']:
            ts = {n: sum(b['tcp'][n] for b in s['booths'] if b.get('tcp')) for n in s['finalists']}
            if ts != s['tcp_total']: print('2CP booth sum mismatch', s['seat'], ts, s['tcp_total'])
    print('seats', len(out), 'booths', sum(len(s['booths']) for s in out))

if __name__ == '__main__':
    main(*sys.argv[1:4])
