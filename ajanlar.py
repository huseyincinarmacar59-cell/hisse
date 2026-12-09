# -*- coding: utf-8 -*-
"""
HİSSE · 7 ajanın beyinleri (saf fonksiyonlar, ağ yok)

  Gözcü      · mumları okur, hareketliliği ölçer
  Kâhin      · 5.000 senaryo: hissenin kendi geçmişinden, o anki duruma koşullu (momentum/geri dönüş) yol üretir
  Sıralayıcı · fırsatları beklenen getiriye göre dizer, senaryoları en olasıdan en olasısıza sıralar
  Tüccar     · stop / hedef / adet / kaldıraç
  Eleştirmen · her karara "lehine / aleyhine" yazar
  Denetçi    · tahmin ile sonucu karşılaştırır, kalibrasyon ve güven katsayısı
  Haberci    · başlık puanı
"""
import datetime
import math
import random
import re

# ===================================================== New York saati (tzdata gerekmez)
OPEN_MIN, CLOSE_MIN = 9 * 60 + 30, 16 * 60


def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def to_eastern(utc_naive):
    y = utc_naive.year
    start = datetime.datetime.combine(_nth_sunday(y, 3, 2), datetime.time(7, 0))
    end = datetime.datetime.combine(_nth_sunday(y, 11, 1), datetime.time(6, 0))
    return utc_naive + datetime.timedelta(hours=-4 if start <= utc_naive < end else -5)


def et_of_ts(ts):
    return to_eastern(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).replace(tzinfo=None))


def et_now():
    return to_eastern(datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None))


def minutes(et):
    return et.hour * 60 + et.minute


def hhmm(s, default):
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return default


def next_open_text(now_et):
    """Bir sonraki açılışa ne kadar var (hafta sonu dahil, tatiller hariç)."""
    d = now_et
    if d.weekday() < 5 and minutes(d) < OPEN_MIN:
        target = d.replace(hour=9, minute=30, second=0, microsecond=0)
    else:
        nd = d + datetime.timedelta(days=1)
        while nd.weekday() >= 5:
            nd += datetime.timedelta(days=1)
        target = nd.replace(hour=9, minute=30, second=0, microsecond=0)
    sec = int((target - d).total_seconds())
    h, m = sec // 3600, (sec % 3600) // 60
    return f"{h} sa {m} dk" if h else f"{m} dk"


# ===================================================== GÖZCÜ · mumlar
def bars_from_chart(d):
    out = []
    ts = d.get("ts") or []
    for i, t in enumerate(ts):
        c = d["c"][i] if i < len(d.get("c", [])) else None
        if c is None:
            continue
        h = d["h"][i] if i < len(d.get("h", [])) and d["h"][i] is not None else c
        l = d["l"][i] if i < len(d.get("l", [])) and d["l"][i] is not None else c
        v = d["v"][i] if i < len(d.get("v", [])) and d["v"][i] else 0
        e = et_of_ts(t)
        m = minutes(e)
        if OPEN_MIN <= m < CLOSE_MIN:
            out.append({"t": t, "day": e.date(), "m": m, "h": h, "l": l, "c": c, "v": v})
    return out


def watch_metrics(bars, price):
    """Bugünkü mumlardan: 5 dk getiri, hacim katı, VWAP, gün içi değişim, ATR."""
    if not bars:
        return None
    today = bars[-1]["day"]
    tb = [b for b in bars if b["day"] == today]
    if len(tb) < 6:
        return {"ret5": 0, "ret1": 0, "vr": 0, "vwap": price, "above": True, "day": 0, "atr": price * 0.001,
                "n": len(tb), "active": 0}
    c5 = tb[-6]["c"]
    c1 = tb[-2]["c"]
    recent = [b["v"] for b in tb[-4:-1]]
    base = [b["v"] for b in tb[-34:-4]] or recent
    vr = (sum(recent) / len(recent)) / max(1, sum(base) / len(base))
    pv = sum(b["c"] * b["v"] for b in tb)
    vs = sum(b["v"] for b in tb)
    vwap = pv / vs if vs else price
    atr = sum(b["h"] - b["l"] for b in tb[-15:]) / len(tb[-15:])
    ret5 = (price / c5 - 1) * 100
    return {"ret5": ret5, "ret1": (price / c1 - 1) * 100, "vr": vr, "vwap": vwap, "above": price > vwap,
            "day": (price / tb[0]["c"] - 1) * 100, "atr": atr, "n": len(tb),
            "active": abs(ret5) + max(0, vr - 1) * 0.3}


# ===================================================== KÂHİN · 5.000 koşullu senaryo
STATE_LB = 5          # durum için son kaç dakikanın getirisi


def build_model(bars):
    """Geçmiş 1 dk getirileri, bir önceki 5 dakikanın yönüne göre 3 havuza ayrılır:
    düşüşten sonra / yataydan sonra / yükselişten sonra gelen getiriler. Böylece hissenin
    kendine özgü momentum ya da geri dönüş huyu simülasyona girer."""
    rets_by_day = {}
    for i in range(1, len(bars)):
        if bars[i]["day"] != bars[i - 1]["day"] or not bars[i - 1]["c"]:
            continue
        rets_by_day.setdefault(bars[i]["day"], []).append(math.log(bars[i]["c"] / bars[i - 1]["c"]))
    samples = []
    for rs in rets_by_day.values():
        for j in range(STATE_LB, len(rs)):
            samples.append((sum(rs[j - STATE_LB:j]), rs[j]))
    if len(samples) < 200:
        return None
    sv = sorted(s for s, _ in samples)
    lo, hi = sv[len(sv) // 3], sv[2 * len(sv) // 3]
    pools = [[], [], []]
    for s, r in samples:
        pools[0 if s < lo else 2 if s > hi else 1].append(r)
    allr = [r for _, r in samples]
    mu = sum(allr) / len(allr)
    sd = math.sqrt(sum((r - mu) ** 2 for r in allr) / len(allr)) or 1e-4
    return {"pools": pools, "lo": lo, "hi": hi, "sd": sd, "n": len(samples), "days": len(rets_by_day)}


def state_of(s, model):
    return 0 if s < model["lo"] else 2 if s > model["hi"] else 1


def simulate(model, recent_rets, entry, stop, target, horizon=30, n=5000, vol_scale=1.0, seed=None, side="long"):
    """n senaryo, 'horizon' dakika. side='long' (buy: yükselişten kazanır) ya da 'short' (sell: düşüşten kazanır).
    Döner: olasılıklar, beklenen getiri, son fiyat dağılımı."""
    short = side == "short"
    rng = random.Random(seed)
    pools = model["pools"]
    lo, hi = model["lo"], model["hi"]
    lstop, ltgt = math.log(stop / entry), math.log(target / entry)
    tgt = stp = 0
    finals = []
    exit_rets = []
    base = list(recent_rets[-STATE_LB:]) or [0.0] * STATE_LB
    while len(base) < STATE_LB:
        base.insert(0, 0.0)
    for _ in range(n):
        win = base[:]
        s = sum(win)
        x = 0.0
        out = None
        for _k in range(horizon):
            st = 0 if s < lo else 2 if s > hi else 1
            pool = pools[st] or pools[1]
            r = pool[int(rng.random() * len(pool))] * vol_scale
            x += r
            s += r - win.pop(0)
            win.append(r)
            if out is None:
                if (x >= lstop) if short else (x <= lstop):
                    out = "s"
                elif (x <= ltgt) if short else (x >= ltgt):
                    out = "t"
        if out == "t":
            tgt += 1; exit_rets.append(ltgt)
        elif out == "s":
            stp += 1; exit_rets.append(lstop)
        else:
            exit_rets.append(x)
        finals.append(x)
    pt, ps = tgt / n, stp / n
    sign = -1 if short else 1
    exp_ret = sum(sign * (math.exp(r) - 1) for r in exit_rets) / n * 100   # stop/hedef uygulanmış beklenen getiri %
    up = sum(1 for f in finals if f > 0) / n
    return {"n": n, "horizon": horizon, "side": side, "p_target": pt, "p_stop": ps, "p_neither": 1 - pt - ps,
            "p_up": up, "exp_ret": exp_ret, "finals": finals}


def scenario_buckets(finals, entry, edges_pct=(-1.0, -0.5, -0.2, 0.2, 0.5, 1.0)):
    """5.000 son fiyatı aralıklara böl, en olasıdan en olasısıza sırala."""
    edges = [-1e9] + [math.log(1 + e / 100) for e in edges_pct] + [1e9]
    names = []
    for i in range(len(edges) - 1):
        a = edges_pct[i - 1] if i > 0 else None
        b = edges_pct[i] if i < len(edges_pct) else None
        if a is None:
            names.append(f"%{abs(b):.1f}'den fazla düşer")
        elif b is None:
            names.append(f"%{a:.1f}'den fazla yükselir")
        elif a < 0 < b:
            names.append(f"yatay kalır (±%{b:.1f})")
        elif b <= 0:
            names.append(f"%{abs(b):.1f}–%{abs(a):.1f} düşer")
        else:
            names.append(f"%{a:.1f}–%{b:.1f} yükselir")
    counts = [0] * (len(edges) - 1)
    for f in finals:
        for i in range(len(edges) - 1):
            if edges[i] <= f < edges[i + 1]:
                counts[i] += 1
                break
    n = len(finals) or 1
    rows = [{"name": names[i], "p": counts[i] / n, "order": i,
             "price_lo": entry * math.exp(max(edges[i], -0.5)), "price_hi": entry * math.exp(min(edges[i + 1], 0.5))}
            for i in range(len(counts))]
    return sorted(rows, key=lambda r: r["p"], reverse=True)


# ===================================================== TÜCCAR · plan
def plan_trade(price, atr, stop_atr=2.5, r_mult=1.5, min_stop_pct=0.15, side="long"):
    """Buy: stop aşağıda, hedef yukarıda. Sell (açığa satış): stop yukarıda, hedef aşağıda."""
    dist = max(atr * stop_atr, price * min_stop_pct / 100)
    if side == "short":
        return round(price + dist, 2), round(price - dist * r_mult, 2)
    return round(price - dist, 2), round(price + dist * r_mult, 2)


def size(equity, cash_free, price, stop, risk_pct, leverage, max_pos_pct=25):
    """Riske göre adet: kayıp stopta = özsermayenin risk_pct %'si. Kaldıraç alım gücünü artırır."""
    per = abs(price - stop)
    if per <= 0:
        return 0
    qty = (equity * risk_pct / 100) / per
    cap = equity * leverage * max_pos_pct / 100
    qty = min(qty, cap / price, cash_free / price)
    return max(0.0, qty)


# ===================================================== HABERCİ
LEX = {"beats": 2, "surge": 2, "surges": 2, "soar": 2, "soars": 2, "jumps": 2, "record": 1, "upgrade": 2,
       "upgrades": 2, "raises guidance": 2, "raises": 1, "strong": 1, "growth": 1, "profit": 1, "approval": 2,
       "approved": 1, "partnership": 1, "deal": 1, "buyback": 2, "breakthrough": 2, "rally": 1, "outperform": 1,
       "bullish": 2, "expands": 1, "wins": 1, "tops": 1, "gains": 1, "rises": 1, "climbs": 1, "top pick": 2,
       "price target raised": 2, "raises price target": 2, "exceeds": 2, "all-time high": 2,
       "misses": -2, "miss": -2, "plunge": -2, "plunges": -2, "falls": -1, "drops": -1, "downgrade": -2,
       "downgrades": -2, "cuts": -1, "lawsuit": -2, "probe": -2, "investigation": -2, "recall": -2, "loss": -1,
       "weak": -1, "layoffs": -2, "bearish": -2, "delay": -1, "decline": -1, "warns": -2, "fraud": -3,
       "sell-off": -2, "halt": -2, "bankruptcy": -3, "sinks": -2, "tumbles": -2, "slumps": -2, "crash": -2,
       "price target cut": -2, "cuts price target": -2, "disappoint": -2, "lowers guidance": -2}


def news_score(text):
    s = " " + (text or "").lower() + " "
    return max(-5, min(5, sum(v for w, v in LEX.items() if (" " + w) in s)))


# ===================================================== ELEŞTİRMEN
def critique(sym, sim, wm, news, trust, now_m, lev, recent_same, side="long"):
    """Lehine / aleyhine maddeler. Her madde sayılara dayanır. side: long (buy) / short (sell)."""
    pro, con = [], []
    short = side == "short"
    pt, ps = sim["p_target"], sim["p_stop"]
    if pt > ps:
        pro.append(f"5.000 senaryonun %{pt * 100:.0f}'i hedefe, %{ps * 100:.0f}'i stopa gidiyor")
    else:
        con.append(f"Stopa giden senaryo (%{ps * 100:.0f}) hedefe gidenden (%{pt * 100:.0f}) fazla")
    ev = sim.get("ev", sim.get("exp_ret", 0.0))
    if ev > 0:
        pro.append(f"Masraflar düşülünce beklenen getiri pozitif (%{ev:.2f})")
    else:
        con.append(f"Masraflar düşülünce beklenen getiri sıfır ya da negatif (%{ev:.2f})")
    if sim.get("p_neither", 0) > 0.4:
        con.append(f"Senaryoların %{sim['p_neither'] * 100:.0f}'inde ne hedef ne stop: süre dolunca rastgele bir yerde çıkılabilir")
    if wm:
        if wm["vr"] >= 1.5:
            pro.append(f"Hacim normalin {wm['vr']:.1f} katı, hareketin arkasında para var")
        elif wm["vr"] < 0.8:
            con.append(f"Hacim zayıf ({wm['vr']:.1f}x), hareket kolay sönebilir")
        if wm["above"] != short:
            pro.append("Fiyat gün ortalamasının (VWAP) " + ("altında, satıcılar baskın" if short else "üstünde, alıcılar baskın"))
        else:
            con.append("Fiyat gün ortalamasının (VWAP) " + ("üstünde, alıcılar hâlâ güçlü" if short else "altında, satıcılar baskın"))
        if not short and wm["ret5"] > 1.5:
            con.append(f"Son 5 dakikada zaten %{wm['ret5']:.1f} yükselmiş, geç kalmış olabiliriz")
        if short and wm["ret5"] < -1.5:
            con.append(f"Son 5 dakikada zaten %{abs(wm['ret5']):.1f} düşmüş, dipten satıyor olabiliriz")
        if not short and wm["day"] < -3:
            con.append(f"Gün içinde %{wm['day']:.1f} düşmüş, düşen bıçağı tutma riski var")
        if short and wm["day"] > 3:
            con.append(f"Gün içinde %{wm['day']:.1f} yükselmiş, güçlü trende karşı satış riskli")
    good, bad = (news <= -2, news >= 2) if short else (news >= 2, news <= -2)
    if good:
        pro.append(f"Haber yönü işlemi destekliyor ({news:+d})")
    elif bad:
        con.append(f"Haber yönü işlemin tersine ({news:+d})")
    if short:
        con.append("Açığa satışta fiyat yükselirse zarar eder; stop yukarıda")
    if now_m < OPEN_MIN + 30:
        con.append("Açılışın ilk yarım saati, fiyatlar çok oynak")
    elif 12 * 60 <= now_m < 13 * 60 + 30:
        con.append("Öğle arası, piyasa durgun, hareketler zayıf kalabilir")
    elif now_m >= 15 * 60 + 30:
        con.append("Kapanışa az kaldı, hareketin gelişmeye zamanı yok")
    if trust is not None:
        if trust < 0.9:
            con.append(f"Denetçi uyarısı: Kâhin geçmişte fazla iyimser çıktı (güven ×{trust:.2f})")
        elif trust > 1.05:
            pro.append(f"Denetçi: Kâhin'in tahminleri bugüne kadar tuttu (güven ×{trust:.2f})")
    if lev > 1:
        con.append(f"{lev:g}x kaldıraç: zarar da {lev:g} kat büyük")
    if recent_same:
        w = sum(1 for t in recent_same if t["pnl"] > 0)
        line = f"Bu hissede son {len(recent_same)} işlemin {w}'i kazandı"
        (pro if w * 2 > len(recent_same) else con).append(line)
    score = len(pro) - len(con)
    verdict = "Güçlü karar" if score >= 3 else "Makul karar" if score >= 1 else "Tartışmalı karar" if score >= -1 else "Zayıf karar"
    return {"pro": pro, "con": con, "verdict": verdict}


# ===================================================== DENETÇİ
def judge(trade):
    """Kapanan işleme hüküm: karar mı doğruydu, şans mı?"""
    p = trade.get("p_adj", trade.get("p_target", 0.5))
    ev = trade.get("exp_ret", 0)
    won = trade["pnl"] > 0
    good = ev > 0 and p >= trade.get("p_stop", 0)
    if good and won:
        return "Doğru karar, doğru sonuç"
    if good and not won:
        return "Doğru karar, kötü şans"
    if not good and won:
        return "Zayıf karar, şanslı sonuç"
    return "Yanlış karar"


def calibration(trades):
    """Kâhin'in tahmini (hedefe gitme olasılığı) ile gerçekte hedefe gitme oranı."""
    rows = [t for t in trades if "p_target" in t]
    if not rows:
        return {"n": 0, "pred": None, "actual": None, "trust": None, "brier": None, "buckets": []}
    pred = sum(t["p_target"] for t in rows) / len(rows)
    hit = [1.0 if t["reason"] == "HEDEF" else (0.5 if t["pnl"] > 0 else 0.0) for t in rows]
    actual = sum(hit) / len(rows)
    brier = sum((t["p_target"] - h) ** 2 for t, h in zip(rows, hit)) / len(rows)
    buckets = []
    for lo in (0.3, 0.4, 0.5, 0.6, 0.7):
        b = [(t, h) for t, h in zip(rows, hit) if lo <= t["p_target"] < lo + 0.1]
        if b:
            buckets.append({"range": f"%{int(lo * 100)}–{int(lo * 100) + 10}", "n": len(b),
                            "pred": sum(t["p_target"] for t, _ in b) / len(b), "actual": sum(h for _, h in b) / len(b)})
    trust = None
    if len(rows) >= 15 and pred > 0:
        trust = max(0.6, min(1.2, actual / pred))
    return {"n": len(rows), "pred": pred, "actual": actual, "trust": trust, "brier": brier, "buckets": buckets}


# ===================================================== DENETÇİ · GECE PROVASI
def replay_symbol(bars, cfg, days=3, step=10, n=1000, sides=("long", "short")):
    """Geçmiş günlerde her 'step' dakikada bir: o ana kadarki veriyle Kâhin tahmini yap,
    sonra gerçekte ne olduğuna bak. Gelecek veriye bakılmaz (sadece tahmin anından öncesi kullanılır)."""
    H = int(cfg["horizon"])
    cost = 2 * float(cfg["spread"])
    by_day = {}
    for b in bars:
        by_day.setdefault(b["day"], []).append(b)
    order = sorted(by_day)
    out = []
    for d in order[-days:]:
        db = by_day[d]
        prior = [b for dd in order if dd < d for b in by_day[dd]]
        for k in range(45, len(db) - H - 1, step):
            model = build_model(prior + db[:k + 1])
            if not model:
                continue
            price = db[k]["c"]
            atr = sum(b["h"] - b["l"] for b in db[k - 14:k + 1]) / 15
            closes = [b["c"] for b in db[k - STATE_LB:k + 1]]
            recent = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1]]
            for side in sides:
                short = side == "short"
                stop, target = plan_trade(price, atr, float(cfg["stopAtr"]), float(cfg["rMult"]), side=side)
                sim = simulate(model, recent, price, stop, target, H, n, 1.0, seed=k, side=side)
                sim.pop("finals")
                outcome, exit_px = "SÜRE", db[min(len(db) - 1, k + H)]["c"]
                for b in db[k + 1:k + 1 + H]:
                    if (b["h"] >= stop) if short else (b["l"] <= stop):
                        outcome, exit_px = "STOP", stop; break
                    if (b["l"] <= target) if short else (b["h"] >= target):
                        outcome, exit_px = "HEDEF", target; break
                ret = ((price - exit_px) if short else (exit_px - price)) / price * 100 - cost
                out.append({"day": str(d), "m": db[k]["m"], "side": side, "p_target": sim["p_target"],
                            "p_stop": sim["p_stop"], "ev": sim["exp_ret"] - cost, "outcome": outcome, "ret": ret})
    return out


def replay_summary(samples, cfg, trust=1.0):
    def cand(x):
        return (x["p_target"] * trust >= float(cfg["minProb"]) and x["ev"] >= float(cfg["minEV"])
                and x["p_target"] > x["p_stop"])
    c = [x for x in samples if cand(x)]

    def hit(x):
        return 1.0 if x["outcome"] == "HEDEF" else 0.0

    def stats(rows):
        if not rows:
            return {"n": 0}
        rets = [x["ret"] for x in rows]
        return {"n": len(rows), "pred": sum(x["p_target"] for x in rows) / len(rows),
                "actual": sum(hit(x) for x in rows) / len(rows),
                "stop": sum(1 for x in rows if x["outcome"] == "STOP") / len(rows),
                "avg_ret": sum(rets) / len(rets), "win": sum(1 for r in rets if r > 0) / len(rets),
                "sum_ret": sum(rets)}
    buckets = []
    for lo in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7):
        b = [x for x in samples if lo <= x["p_target"] < lo + 0.1]
        if len(b) >= 5:
            buckets.append({"range": f"%{int(lo * 100)}–{int(lo * 100) + 10}", "n": len(b),
                            "pred": sum(x["p_target"] for x in b) / len(b), "actual": sum(hit(x) for x in b) / len(b)})
    allst, cst = stats(samples), stats(c)
    sides = {sd: stats([x for x in c if x.get("side", "long") == sd]) for sd in ("long", "short")}
    trust_new = None
    if allst["n"] >= 100 and allst["pred"]:
        trust_new = max(0.6, min(1.2, allst["actual"] / allst["pred"]))
    if cst["n"] == 0:
        verdict = "Bu ayarlarla geçmiş günlerde hiç işlem fırsatı çıkmadı."
    elif cst["avg_ret"] > 0.02:
        verdict = f"Kurallar geçmiş günlerde artıda: işlem başına ortalama %{cst['avg_ret']:+.3f} (masraf düşülmüş)."
    elif cst["avg_ret"] > -0.02:
        verdict = f"Kurallar geçmiş günlerde başabaş civarında (%{cst['avg_ret']:+.3f}/işlem): belirgin bir avantaj yok."
    else:
        verdict = f"Kurallar geçmiş günlerde ekside (%{cst['avg_ret']:+.3f}/işlem): bu ayarlarla para kaybettirir."
    return {"all": allst, "cand": cst, "sides": sides, "buckets": buckets, "trust": trust_new, "verdict": verdict}
