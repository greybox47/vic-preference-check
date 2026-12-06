"""Seat-by-seat chance that One Nation preferences decided each Coalition win, from VEC polling-place results."""
import json, sys
import numpy as np
from booth_model import pooled, seat_setup, rows, group, usable, PRIOR_SD

GENERIC_MU = dict(ALP=0.35, GRN=0.25, VS=0.2, LEFT=0.4, RIGHT=0.7, IND=0.5, COAL=0.8)
GENERIC_SD = dict(ALP=0.20, GRN=0.20, VS=0.20, LEFT=0.25, RIGHT=0.20, IND=0.25, COAL=0.15)
RNG = np.random.default_rng(2026)

def gaussian_post(X, y, w, s2, mu, sd):
    Wm = 1 / (s2 * w)
    P = np.diag(1 / sd ** 2)
    cov = np.linalg.inv(X.T @ (X * Wm[:, None]) + P)
    return cov @ (X.T @ (Wm * y) + P @ mu), cov

def seat_parts(s, st, drop_declaration=False):
    X, y, w, labels = rows(s, st)
    if drop_declaration:
        keep = [i for i, l in enumerate(labels) if not any(k in l for k in ('Postal', 'Absent', 'Provisional', 'Marked as voted'))]
        X, y, w, labels = X[keep], y[keep], w[keep], [labels[i] for i in keep]
    return X, y, w, labels

def priors_for(st, prior_flows, on_mu, on_sd, minor_scale, generic):
    mu, sd = [], []
    for n in st['others']:
        g = group(st['party'][n])
        if g == 'ON': mu.append(on_mu); sd.append(on_sd)
        elif generic: mu.append(GENERIC_MU.get(g, 0.5)); sd.append(GENERIC_SD.get(g, 0.25) * minor_scale)
        else: mu.append(prior_flows.get(g, 0.5)); sd.append(PRIOR_SD.get(g, 0.15) * minor_scale)
    return np.array(mu), np.array(sd)

def seat_totals(s, st):
    """counted coalition/opponent votes (scaled for miss-sorts), and first prefs of polling places not yet counted"""
    cc = oc = 0.0; unc = []
    for b in s['booths']:
        if not b.get('fp'): continue
        if usable(b, s['finalists']):
            f = sum(b['fp'].values()); sc = f / (b['tcp'][st['c']] + b['tcp'][st['o']])
            cc += b['tcp'][st['c']] * sc; oc += b['tcp'][st['o']] * sc
        else:
            unc.append(b)
    return cc, oc, unc

def draws(m, cov, n=200000):
    d = RNG.multivariate_normal(m, cov, size=n)
    ok = np.all((d >= 0) & (d <= 1), axis=1)
    if ok.sum() >= 2000: return d[ok]
    return np.clip(d, 0, 1)

def chance(s, st, prior_flows, s2, on_mu, on_sd, minor_scale=1.0, drop_declaration=False, generic=False):
    X, y, w, labels = seat_parts(s, st, drop_declaration)
    mu, sd = priors_for(st, prior_flows, on_mu, on_sd, minor_scale, generic)
    m, cov = gaussian_post(X, y, w, s2, mu, sd)
    k = len(mu)
    if len(y) > k + 2:  # seat's own noise level, never below the statewide one
        r = (y - X @ m) / np.sqrt(w); s2s = float(r @ r / (len(y) - k))
        if s2s > s2: m, cov = gaussian_post(X, y, w, s2s, mu, sd)
    D = draws(m, cov)
    j = [i for i, n in enumerate(st['others']) if group(st['party'][n]) == 'ON'][0]
    cc, oc, unc = seat_totals(s, st)
    # uncounted polling places: predicted from each draw
    if unc:
        U = np.array([[b['fp'][n] for n in st['others']] for b in unc], float)
        cu = np.array([b['fp'][st['c']] for b in unc], float).sum() + (D @ U.sum(0))
        fu = sum(sum(b['fp'].values()) for b in unc)
        C = cc + cu; O = oc + (fu - cu)
    else:
        C = np.full(len(D), cc); O = np.full(len(D), oc)
    ON = sum(b['fp'][st['others'][j]] for b in s['booths'] if b.get('fp'))
    f = D[:, j]
    Cw, Ow = C - ON * f, O - ON * (1 - f)
    decided = (C > O) & (Cw < Ow)
    won = C > O
    return dict(p_decided=float(decided.mean()), p_won=float(won.mean()), on_flow=float(np.median(f)),
                on_lo=float(np.quantile(f, 0.05)), on_hi=float(np.quantile(f, 0.95)),
                margin=float(np.median(C - O)), breakeven=float(np.median(0.5 + (C - O) / (2 * ON))),
                without_on=float(np.median(Cw / (Cw + Ow))), with_share=float(np.median(C / (C + O))),
                on_to_c=float(np.median(ON * f)), on_to_o=float(np.median(ON * (1 - f))),
                n_booths=len(y), on_votes=ON, others={n: float(np.median(D[:, i])) for i, n in enumerate(st['others'])})

def run(data):
    pri, s2p = {}, {}
    for opp in ('ALP', 'GRN'):
        flows, _, s2, _ = pooled(data, opp); pri[opp] = flows; s2p[opp] = s2
    seats = []
    for s in data:
        if not s.get('finalists'): continue
        st = seat_setup(s)
        if not st or st['party'][st['o']] == 'One Nation Victoria': continue
        if not any(group(st['party'][n]) == 'ON' for n in st['others']): continue
        cc, oc, unc = seat_totals(s, st)
        seats.append((s, st))
    # pass 1: flat One Nation prior -> each seat's own estimate, for measuring seat-to-seat spread
    eb = {}
    for opp in ('ALP', 'GRN'):
        est, var = [], []
        for s, st in seats:
            if st['opp'] != opp: continue
            X, y, w, _ = rows(s, st)
            if len(y) < 10: continue
            mu, sd = priors_for(st, pri[opp], 0.8, 2.0, 1.0, False)
            m, cov = gaussian_post(X, y, w, s2p[opp], mu, sd)
            j = [i for i, n in enumerate(st['others']) if group(st['party'][n]) == 'ON'][0]
            est.append(m[j]); var.append(cov[j, j])
        est, var = np.array(est), np.array(var)
        wts = 1 / var; mu0 = float((wts * est).sum() / wts.sum())
        Q = float((wts * (est - mu0) ** 2).sum()); df = len(est) - 1
        tau2 = max(0.0, (Q - df) / (wts.sum() - (wts ** 2).sum() / wts.sum()))
        wre = 1 / (var + tau2); mu_re = float((wre * est).sum() / wre.sum())
        eb[opp] = dict(mu=mu_re, tau=float(np.sqrt(tau2)), n=len(est))
    out = []
    for s, st in seats:
        opp = st['opp']; generic = opp not in eb
        prior = pri.get(opp, {}); s2 = s2p.get(opp, max(s2p.values()))
        on_mu, on_tau = (eb[opp]['mu'], max(eb[opp]['tau'], 0.03)) if not generic else (0.70, 0.25)
        runs = {
            'main': chance(s, st, prior, s2, on_mu, on_tau, generic=generic),
            'seats_differ_twice_as_much': chance(s, st, prior, s2, on_mu, on_tau * 2, generic=generic),
            'loose_minor_parties': chance(s, st, prior, s2, on_mu, on_tau, minor_scale=2.0, generic=generic),
            'polling_day_and_early_only': chance(s, st, prior, s2, on_mu, on_tau, drop_declaration=True, generic=generic),
        }
        m = runs['main']
        if m['p_won'] < 0.5: continue  # Coalition not winning this seat
        ps = [r['p_decided'] for r in runs.values()]
        F = sum(sum(b['fp'].values()) for b in s['booths'] if b.get('fp'))
        cprim = sum(b['fp'][st['c']] for b in s['booths'] if b.get('fp'))
        if cprim / F > 0.5: verdict = 'no'
        elif min(ps) >= 0.95: verdict = 'yes_solid' if m['breakeven'] <= 0.75 else 'yes'
        elif max(ps) <= 0.05: verdict = 'no'
        else: verdict = 'close'
        out.append(dict(seat=s['seat'], coalition=st['c'], coalition_party=st['party'][st['c']], opponent=st['o'],
                        opponent_party=st['party'][st['o']], formal=F, coalition_primary=cprim, verdict=verdict,
                        p_decided=m['p_decided'], p_range=[min(ps), max(ps)], booths_total=len([b for b in s['booths'] if b.get('fp')]),
                        runs=runs, **{k: v for k, v in m.items() if k not in ('others', 'p_decided')}, others=m['others']))
    return out, pri, eb
