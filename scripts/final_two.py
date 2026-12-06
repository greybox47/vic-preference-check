"""Who makes the final two? Knockout among the big four (Coalition, Labor, One Nation, Greens), using how each voter
group ranked them in the polling-place counts (Coalition v Labor, Coalition v One Nation and Coalition v Greens seats)
and a Plackett-Luce ranking model. Resampling polling places gives the odds."""
import numpy as np
from collections import Counter, defaultdict
from booth_model import pooled, group

BIG = ('COAL', 'ALP', 'ON', 'GRN')

def _w(share):
    share = min(max(share, 0.02), 0.98); return (1 - share) / share

def worths(g, fa, fo, fg):
    W = {'COAL': 1.0}
    W['ALP'] = _w(fa[g]) if g in fa else 1.0
    W['ON'] = _w(fo[g]) if g in fo else 1.0
    W['GRN'] = _w(fg[g]) if g in fg else 1.0
    return W

def knockout(s, fa, fo, fg):
    party = {c['name']: c['party'] for c in s['candidates']}
    tot = s['fp_total']
    lead = {}
    for g in BIG:
        ns = [n for n in tot if group(party[n]) == g]
        if ns: lead[g] = max(ns, key=lambda n: tot[n])
    pile = {g: {g: float(tot[lead[g]])} for g in lead}
    def spread(src, v, alive):
        W = worths(src, fa, fo, fg); ws = {b: W[b] for b in alive}; den = sum(ws.values())
        for b in alive: pile[b][src] = pile[b].get(src, 0) + v * ws[b] / den
    for n, v in tot.items():
        if n in lead.values(): continue
        spread(group(party[n]), v, list(lead))
    alive = list(lead); order = []
    while len(alive) > 2:
        sizes = {b: sum(pile[b].values()) for b in alive}
        out = min(sizes, key=sizes.get); order.append(out); alive.remove(out)
        for src, v in pile.pop(out).items(): spread(src, v, alive)
    final = {b: sum(pile[b].values()) for b in alive}
    return order, final, {b: dict(pile[b]) for b in alive}

def boot_pooled(data, opp, n, seed):
    rng = np.random.default_rng(seed); out = []
    for _ in range(n):
        d2 = []
        for s in data:
            if not s.get('finalists'): continue
            s2 = dict(s); bs = s['booths']; s2['booths'] = [bs[i] for i in rng.integers(0, len(bs), len(bs))]
            d2.append(s2)
        out.append(pooled(d2, opp)[0])
    return out

class FinalTwo:
    def __init__(self, data, on_alp=(0.942, 0.048), on_grn=(0.956, 0.105), n=150):
        self.BA = boot_pooled(data, 'ALP', n, 3); self.BO = boot_pooled(data, 'ON', n, 4); self.BG = boot_pooled(data, 'GRN', n, 5)
        self.on_alp, self.on_grn = on_alp, on_grn
        self.point = (pooled(data, 'ALP')[0], pooled(data, 'ON')[0], pooled(data, 'GRN')[0])

    def run(self, s, seed=21):
        rng = np.random.default_rng(seed)
        pairs = Counter(); dec = defaultdict(list); coal_win = []
        for a, b, c in zip(self.BA, self.BO, self.BG):
            a = dict(a); c = dict(c)
            a['ON'] = float(np.clip(rng.normal(*self.on_alp), 0, 1)); c['ON'] = float(np.clip(rng.normal(*self.on_grn), 0, 1))
            order, final, piles = knockout(s, a, b, c)
            key = tuple(sorted(final)); pairs[key] += 1
            win = max(final, key=final.get); coal_win.append(win == 'COAL')
            if win == 'COAL':
                other = [k for k in final if k != 'COAL'][0]
                if other == 'ON': dec[key].append(0.0)
                else: dec[key].append(float(final['COAL'] - piles['COAL'].get('ON', 0) < final[other] - piles[other].get('ON', 0)))
            else: dec[key].append(0.0)
        n = sum(pairs.values())
        a, b, c = self.point
        a = dict(a); a['ON'] = self.on_alp[0]; c = dict(c); c['ON'] = self.on_grn[0]
        order, final, _ = knockout(s, a, b, c)
        F = sum(s['fp_total'].values())
        return dict(pairs={'/'.join(k): v / n for k, v in pairs.items()},
                    decided_by_pair={'/'.join(k): float(np.mean(v)) for k, v in dec.items()},
                    p_coal_win=float(np.mean(coal_win)), order=order, final={k: v / F for k, v in final.items()})

def third_vs_independent(s, coal, ind, others_flow, fo, n=4000, seed=5):
    """Coalition v independent seats: is One Nation knocked out before the Coalition? (Coalition v independent
    flows from the seat's own polling places, Coalition v One Nation from the statewide fit)"""
    party = {c['name']: c['party'] for c in s['candidates']}; tot = s['fp_total']
    on = [n_ for n_ in tot if party[n_] == 'One Nation Victoria'][0]
    rng = np.random.default_rng(seed); outs = Counter()
    for _ in range(n):
        C, O, I = tot[coal], tot[on], tot[ind]
        for nm, v in tot.items():
            if nm in (coal, ind, on): continue
            g = group(party[nm])
            a = np.clip(others_flow[nm] + rng.normal(0, 0.08), 0.02, 0.98); b = np.clip(fo.get(g, 0.5) + rng.normal(0, 0.10), 0.02, 0.98)
            wI, wO = (1 - a) / a, (1 - b) / b; den = 1 + wI + wO
            C += v / den; I += v * wI / den; O += v * wO / den
        outs[min((('COAL', C), ('ON', O), ('IND', I)), key=lambda x: x[1])[0]] += 1
    return {k: v / n for k, v in outs.items()}


def decided_if_pair(s, other_group, BA, BO, BG, on_alp=(0.942, 0.048), on_grn=(0.956, 0.105), on_on=None, seed=31):
    """If the final two were Coalition v <other_group> (ALP or GRN), how often would the Coalition win, and how
    often would it lose without One Nation-first ballots? Uses each group's statewide Coalition-v-X split."""
    party = {c['name']: c['party'] for c in s['candidates']}; tot = s['fp_total']
    coal = max((n for n in tot if group(party[n]) == 'COAL'), key=lambda n: tot[n])
    xs = [n for n in tot if group(party[n]) == other_group]
    if not xs: return None
    x = max(xs, key=lambda n: tot[n])
    rng = np.random.default_rng(seed); win = dec = 0; n = 0
    for a, b, c in zip(BA, BO, BG):
        shares = dict(a if other_group == 'ALP' else c)
        mu, sd = on_alp if other_group == 'ALP' else on_grn
        shares['ON'] = float(np.clip(rng.normal(mu, sd), 0, 1))
        C = float(tot[coal]); X = float(tot[x]); on_c = on_x = 0.0
        for nm, v in tot.items():
            if nm in (coal, x): continue
            g = group(party[nm]); sh = shares.get(g, 0.5)
            C += v * sh; X += v * (1 - sh)
            if g == 'ON': on_c += v * sh; on_x += v * (1 - sh)
        n += 1
        if C > X:
            win += 1
            if C - on_c < X - on_x: dec += 1
    return dict(p_coal_win=win / n, p_decided=dec / n)
