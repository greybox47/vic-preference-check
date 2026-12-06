"""Seat-by-seat One Nation preference split from polling-place results (VEC 2026).

In Victoria every ballot ends with one of the final two. At each polling place:
  coalition 2CP - coalition first prefs = sum over other candidates of (their first prefs x share that reached the coalition)
Thirty-odd polling places per seat give thirty-odd equations; we solve for that seat's One Nation share,
with the smaller candidates anchored to statewide polling-place estimates.
"""
import json, sys
import numpy as np
from scipy.optimize import lsq_linear

COAL = {'Liberal', 'The Nationals'}
LEFT = {'Animal Justice Party', 'Socialist Alliance', 'Free Palestine', 'Climate Action Now', 'Legalise Cannabis Victoria', 'Australian Democrats'}

def group(p):
    p = (p or '').strip()
    if p == 'One Nation Victoria': return 'ON'
    if p == 'The Greens': return 'GRN'
    if p == 'Victorian Socialists': return 'VS'
    if p in LEFT: return 'LEFT'
    if p == 'Australian Labor Party': return 'ALP'
    if p in COAL: return 'COAL'
    if p == '': return 'IND'
    return 'RIGHT'

def usable(b, fin):
    if not b.get('fp') or not b.get('tcp'): return False
    f = sum(b['fp'].values()); t = sum(b['tcp'].values()) + b.get('misssort', 0)
    return f > 0 and t > 0 and abs(t - f) <= max(2, 0.005 * f)

def seat_setup(s):
    party = {c['name']: c['party'] for c in s['candidates']}
    fin = s['finalists']
    coal = [n for n in fin if party[n] in COAL]
    if len(coal) != 1: return None
    c = coal[0]; o = [n for n in fin if n != c][0]
    others = [n for n in party if n not in fin]
    return dict(c=c, o=o, opp=group(party[o]), others=others, party=party)

def rows(s, st):
    X, y, w, labels = [], [], [], []
    for b in s['booths']:
        if not usable(b, s['finalists']): continue
        f = sum(b['fp'].values())
        tcp_total = b['tcp'][st['c']] + b['tcp'][st['o']]
        scale = f / tcp_total  # miss-sorts are tiny; keep units consistent
        y.append(b['tcp'][st['c']] * scale - b['fp'][st['c']])
        X.append([b['fp'][n] for n in st['others']]); w.append(f); labels.append(b['booth'])
    return np.array(X, float), np.array(y, float), np.array(w, float), labels

def pooled(data, opp_group):
    """Statewide polling-place fit: one flow per minor-party group, one One Nation flow per seat."""
    groups = ['GRN', 'VS', 'LEFT', 'RIGHT', 'IND', 'COAL', 'ALP']
    seats, blocks = [], []
    for s in data:
        if not s.get('finalists'): continue
        st = seat_setup(s)
        if not st or st['opp'] != opp_group: continue
        X, y, w, _ = rows(s, st)
        if len(y) < 8: continue
        seats.append((s['seat'], st, X, y, w))
    gcols = [g for g in groups if g != opp_group]
    A, Y, W = [], [], []
    for k, (name, st, X, y, w) in enumerate(seats):
        for i in range(len(y)):
            row = [0.0] * (len(gcols) + len(seats))
            for j, n in enumerate(st['others']):
                g = group(st['party'][n])
                if g == 'ON': row[len(gcols) + k] += X[i, j]
                elif g in gcols: row[gcols.index(g)] += X[i, j]
            A.append(row); Y.append(y[i]); W.append(w[i])
    A, Y, W = np.array(A), np.array(Y), np.array(W)
    sw = 1 / np.sqrt(W)
    res = lsq_linear(A * sw[:, None], Y * sw, bounds=(0, 1))
    resid = (Y - A @ res.x) * sw
    s2 = float(resid @ resid / (len(Y) - len(res.x)))  # variance per formal vote
    flows = dict(zip(gcols, res.x[:len(gcols)]))
    on_by_seat = {seats[k][0]: res.x[len(gcols) + k] for k in range(len(seats))}
    return flows, on_by_seat, s2, len(Y)

PRIOR_SD = dict(GRN=0.06, VS=0.06, LEFT=0.10, RIGHT=0.10, IND=0.20, COAL=0.08, ALP=0.10)

def seat_fit(s, st, prior_flows, on_prior, s2_pool, on_prior_sd=0.20, minor_scale=1.0):
    X, y, w, labels = rows(s, st)
    k = len(st['others'])
    mu = np.zeros(k); sd = np.zeros(k)
    for j, n in enumerate(st['others']):
        g = group(st['party'][n])
        if g == 'ON': mu[j], sd[j] = on_prior, on_prior_sd
        else: mu[j], sd[j] = prior_flows.get(g, 0.5), PRIOR_SD.get(g, 0.15) * minor_scale
    if len(y) >= k + 3:
        r0 = y - X @ mu
    # noise: variance proportional to polling-place size; seat's own residual scale, never below the statewide one
    def post(s2):
        Wm = 1 / (s2 * w)
        P = np.diag(1 / sd ** 2)
        prec = X.T @ (X * Wm[:, None]) + P
        cov = np.linalg.inv(prec)
        m = cov @ (X.T @ (Wm * y) + P @ mu)
        return m, cov
    m, cov = post(s2_pool)
    if len(y) > k + 2:
        r = (y - X @ m) / np.sqrt(w)
        s2_seat = float(r @ r / (len(y) - k))
        s2 = max(s2_seat, s2_pool)
        m, cov = post(s2)
    else:
        s2 = s2_pool * 2
        m, cov = post(s2)
    j_on = [j for j, n in enumerate(st['others']) if group(st['party'][n]) == 'ON']
    out = dict(n_booths=len(y), s2=s2, others={n: dict(flow=float(m[j]), sd=float(np.sqrt(cov[j, j]))) for j, n in enumerate(st['others'])})
    if j_on:
        j = j_on[0]; out['on_flow'] = float(m[j]); out['on_sd'] = float(np.sqrt(cov[j, j]))
    out['labels'] = labels; out['mean'] = m; out['X'] = X; out['y'] = y; out['w'] = w
    return out

def predict_final(s, st, fit):
    """Coalition and opponent final totals: counted polling places as counted, the rest predicted from the seat fit."""
    c_tot = o_tot = 0.0; predicted_votes = 0
    m = dict(zip(st['others'], fit['mean']))
    for b in s['booths']:
        if not b.get('fp'): continue
        f = sum(b['fp'].values())
        if usable(b, s['finalists']):
            sc = f / (b['tcp'][st['c']] + b['tcp'][st['o']])
            c_tot += b['tcp'][st['c']] * sc; o_tot += b['tcp'][st['o']] * sc
        else:
            cv = b['fp'][st['c']] + sum(b['fp'][n] * min(max(m[n], 0), 1) for n in st['others'])
            c_tot += cv; o_tot += f - cv; predicted_votes += f
    return c_tot, o_tot, predicted_votes

if __name__ == '__main__':
    data = json.load(open(sys.argv[1]))
    for opp in ('ALP', 'GRN'):
        flows, on_by_seat, s2, n = pooled(data, opp)
        print(opp, 'pooled from', n, 'polling places; s2', round(s2, 3))
        print('  ', {g: round(v * 100, 1) for g, v in flows.items()})
        print('   ON by seat: median', round(float(np.median(list(on_by_seat.values()))) * 100, 1), 'range', round(min(on_by_seat.values()) * 100, 1), '-', round(max(on_by_seat.values()) * 100, 1))
