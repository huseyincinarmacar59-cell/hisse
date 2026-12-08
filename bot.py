# -*- coding: utf-8 -*-
"""
HİSSE BOTU - momentum + haber desteği, SAHTE para
Çalıştır:  baslat.bat   (ya da: python bot.py)
Ekran Edge'de açılır: http://127.0.0.1:8765

- Fiyat Radarı: 1 dakikalık fiyat + hacim (Yahoo Finance). Hızla yükselen ve hacmi patlayan hisseyi bulur.
- Haber desteği: olumlu haber puanı artırır, olumsuz haber alımı engeller.
- Satış: kâr al, zarar kes, ivme bitti (takip eden stop), süre doldu.
- Geriye dönük test: aynı kuralları son günlerin gerçek verisinde dener.
- Alım satım bilgisayarındaki sahte cüzdanda (wallet.json). Hiçbir aracı kuruma bağlanmaz.
Ek kütüphane gerekmez, Python 3.9+ yeter.
"""
import datetime
import email.utils
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8765
LOOP_SECONDS = 3
RADAR_PER_LOOP = 10        # her turda kaç hissenin dakikalık verisi yenilensin (50 hisse ≈ 15 sn)
NEWS_PER_LOOP = 3          # her turda kaç hissenin haberi
NEWS_WINDOW_MIN = 30       # haber desteği için bakılan süre
WORKERS = 10

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.json")
WALLET_FILE = os.path.join(HERE, "wallet.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

DEFAULTS = {
    # giriş
    "momThr": 0.5,       # son 5 dakikada en az % yükseliş
    "volMult": 2.0,      # son 3 dakikanın hacmi, önceki 30 dakikanın en az kaç katı
    "buyScore": 2.5,     # toplam puan eşiği (ivme 1-5 + haber 0-2)
    "maxChase": 4.0,     # 5 dakikada bundan fazla fırlamışsa kovalama
    "newsBoost": True,   # haber desteği açık/kapalı
    "cooldownMin": 10,   # sattıktan sonra aynı hisseye kaç dakika dokunma
    "always": False,     # SÜREKLİ MOD: boş yer varsa radardaki en iyi adayı al (VWAP/hacim şartı aranmaz)
    # çıkış
    "tp": 0.8, "sl": 0.4, "trailStart": 0.3, "trail": 0.25, "maxHoldMin": 15,
    # para
    "amount": 1000, "maxPos": 10, "spread": 0.05, "startCash": 100000,
    "watchlist": ["AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META", "GOOGL", "AMD", "NFLX", "PLTR",
                  "AVGO", "INTC", "COIN", "UBER", "DIS", "BA", "JPM", "NKE", "SHOP", "SMCI",
                  "MU", "ARM", "TSM", "QCOM", "ORCL", "CRM", "ADBE", "PYPL", "SQ", "HOOD",
                  "MSTR", "RIVN", "LCID", "NIO", "F", "GM", "SNAP", "PINS", "RBLX", "ABNB",
                  "WMT", "COST", "TGT", "SBUX", "MCD", "PFE", "LLY", "NVO", "XOM", "BAC"],
}
NUM_KEYS = ["momThr", "volMult", "buyScore", "maxChase", "cooldownMin", "tp", "sl", "trailStart", "trail",
            "maxHoldMin", "amount", "maxPos", "spread", "startCash"]

NAMES = {
    "AAPL": ["apple", "iphone"], "NVDA": ["nvidia"], "TSLA": ["tesla", "musk"], "MSFT": ["microsoft"],
    "AMZN": ["amazon", "aws"], "META": ["meta platforms", "facebook", "instagram"], "GOOGL": ["alphabet", "google"],
    "AMD": ["amd ", "advanced micro"], "NFLX": ["netflix"], "PLTR": ["palantir"], "AVGO": ["broadcom"],
    "INTC": ["intel"], "COIN": ["coinbase"], "UBER": ["uber"], "DIS": ["disney"], "BA": ["boeing"],
    "JPM": ["jpmorgan", "jp morgan"], "NKE": ["nike"], "SHOP": ["shopify"], "SMCI": ["super micro", "supermicro"],
    "MU": ["micron"], "ARM": ["arm holdings"], "TSM": ["tsmc", "taiwan semiconductor"], "QCOM": ["qualcomm"],
    "ORCL": ["oracle"], "CRM": ["salesforce"], "ADBE": ["adobe"], "PYPL": ["paypal"], "SQ": ["block inc"],
    "HOOD": ["robinhood"], "MSTR": ["microstrategy", "strategy inc"], "RIVN": ["rivian"], "LCID": ["lucid"],
    "NIO": ["nio "], "F": ["ford"], "GM": ["general motors"], "SNAP": ["snap inc", "snapchat"], "PINS": ["pinterest"],
    "RBLX": ["roblox"], "ABNB": ["airbnb"], "WMT": ["walmart"], "COST": ["costco"], "TGT": ["target corp"],
    "SBUX": ["starbucks"], "MCD": ["mcdonald"], "PFE": ["pfizer"], "LLY": ["eli lilly", "lilly"],
    "NVO": ["novo nordisk"], "XOM": ["exxon"], "BAC": ["bank of america"],
}

LEX = {
    "beats": 2, "beat estimates": 2, "surge": 2, "surges": 2, "soar": 2, "soars": 2, "jumps": 2, "record": 1,
    "upgrade": 2, "upgrades": 2, "raises guidance": 2, "raises": 1, "strong": 1, "growth": 1, "profit": 1,
    "approval": 2, "approved": 1, "partnership": 1, "deal": 1, "buyback": 2, "breakthrough": 2, "rally": 1,
    "outperform": 1, "bullish": 2, "expands": 1, "wins": 1, "contract": 1, "tops": 1, "higher": 1,
    "misses": -2, "miss": -2, "plunge": -2, "plunges": -2, "falls": -1, "fall": -1, "drops": -1,
    "downgrade": -2, "downgrades": -2, "cuts": -1, "lawsuit": -2, "probe": -2, "investigation": -2,
    "recall": -2, "recalls": -2, "loss": -1, "weak": -1, "layoffs": -2, "bearish": -2, "delay": -1,
    "decline": -1, "warns": -2, "warning": -1, "fraud": -3, "sell-off": -2, "halt": -2, "bankruptcy": -3,
    "lower": -1, "slowing": -1,
    "gains": 1, "rises": 1, "climbs": 1, "rebound": 1, "boost": 1, "boosts": 1, "upbeat": 1, "optimistic": 1,
    "price target raised": 2, "raises price target": 2, "top pick": 2, "buy rating": 2, "strong buy": 2,
    "exceeds": 2, "better-than-expected": 2, "blowout": 2, "all-time high": 2, "new high": 1, "skyrocket": 2,
    "rockets": 2, "spikes": 1, "pops": 1, "accelerat": 1, "launches": 1, "unveils": 1, "acquire": 1,
    "acquisition": 1, "dividend": 1, "milestone": 1, "demand": 1, "expansion": 1, "beat": 1,
    "sinks": -2, "tumbles": -2, "slides": -1, "slumps": -2, "crash": -2, "worse-than-expected": -2,
    "price target cut": -2, "cuts price target": -2, "sell rating": -2, "underperform": -1, "lawsuits": -2,
    "sued": -2, "subpoena": -2, "antitrust": -1, "fined": -2, "resigns": -1, "outage": -1,
    "disappoint": -2, "concern": -1, "tariff": -1, "selloff": -2, "lowers guidance": -2,
}


def score_headline(text, summary=""):
    s = " " + text.lower() + " "
    sc = sum(v for w, v in LEX.items() if (" " + w) in s)
    if summary:
        ss = " " + summary.lower() + " "
        d = sum(v for w, v in LEX.items() if (" " + w) in ss)
        sc += (d > 0) - (d < 0)
    return max(-5, min(5, sc))


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def now_ms():
    return int(time.time() * 1000)


cfg = {**DEFAULTS, **load_json(CONFIG_FILE, {})}
wallet = load_json(WALLET_FILE, None) or {"cash": float(cfg["startCash"]), "positions": {}, "trades": []}
lock = threading.Lock()
state = {"running": False, "market_open": None, "news": [], "quotes": {}, "radar": {}, "error": None,
         "scans": 0, "backoff_until": 0}
seen, primed = set(), set()
cooldown = {}                  # sym -> bu zamana kadar alma
cursor = {"radar": 0, "news": 0}
POOL = ThreadPoolExecutor(max_workers=WORKERS)


# ================= Yahoo =================
def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            state["backoff_until"] = time.time() + 30
            raise RuntimeError("Yahoo çok fazla istek dedi, 30 sn yavaşlıyorum")
        raise


def fetch_chart(sym, rng="1d"):
    """Dakikalık mumlar + canlı fiyat."""
    last = None
    for host in ("query1", "query2"):
        try:
            raw = http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
                           f"?interval=1m&range={rng}")
            res = json.loads(raw)["chart"]["result"][0]
            meta = res["meta"]
            q = (res.get("indicators") or {}).get("quote") or [{}]
            q = q[0] if q else {}
            data = {"ts": res.get("timestamp") or [], "c": q.get("close") or [], "h": q.get("high") or [],
                    "l": q.get("low") or [], "v": q.get("volume") or []}
            price = float(meta["regularMarketPrice"])
            prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or price)
            reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
            t = time.time()
            is_open = bool(reg) and reg.get("start", 0) <= t <= reg.get("end", 0)
            data.update(price=price, prev=prev, open=is_open)
            if rng == "1d":
                with lock:
                    state["quotes"][sym] = {"price": price, "change": (price - prev) / prev * 100 if prev else 0,
                                            "time": now_ms(), "open": is_open}
                    state["market_open"] = is_open
            return data
        except RuntimeError:
            raise
        except Exception as e:
            last = e
    raise RuntimeError(f"{sym} verisi alınamadı ({last})")


def fetch_news(sym):
    raw = http_get(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={urllib.parse.quote(sym)}&region=US&lang=en-US")
    items = []
    for it in ET.fromstring(raw).iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        guid = (it.findtext("guid") or it.findtext("link") or title).strip()
        try:
            d = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=datetime.timezone.utc)
            t = int(d.timestamp() * 1000)
        except Exception:
            t = now_ms()
        summary = (it.findtext("description") or "").strip()
        items.append({"id": guid, "time": t, "symbols": [pick_symbol(sym, title + " " + summary)], "headline": title,
                      "link": (it.findtext("link") or "").strip(), "score": score_headline(title, summary)})
    return items


def pick_symbol(feed_sym, text):
    t = " " + text.lower() + " "
    if any(n in t for n in NAMES.get(feed_sym, [])) or f"({feed_sym.lower()})" in t:
        return feed_sym
    for sym in cfg["watchlist"]:
        if any(n in t for n in NAMES.get(sym, [])) or f"({sym.lower()})" in t:
            return sym
    return feed_sym


# ================= Sinyal (canlı ve test aynı fonksiyonu kullanır) =================
class Series:
    """Dakikalık veriyi temizler, VWAP için ön toplamları hazırlar, günleri ayırır."""

    def __init__(self, d):
        ts, c, h, l, v = [], [], [], [], []
        for i in range(len(d["ts"])):
            ci = d["c"][i] if i < len(d["c"]) else None
            if ci is None:
                continue
            ts.append(d["ts"][i]); c.append(ci)
            h.append(d["h"][i] if i < len(d["h"]) and d["h"][i] is not None else ci)
            l.append(d["l"][i] if i < len(d["l"]) and d["l"][i] is not None else ci)
            v.append(d["v"][i] if i < len(d["v"]) and d["v"][i] else 0)
        self.ts, self.c, self.h, self.l, self.v = ts, c, h, l, v
        self.day = []          # her mumun gün başlangıç indeksi
        start = 0
        for i in range(len(ts)):
            if i and ts[i] - ts[i - 1] > 4 * 3600:
                start = i
            self.day.append(start)
        self.cpv, self.cv = [0.0], [0.0]
        for i in range(len(c)):
            self.cpv.append(self.cpv[-1] + c[i] * v[i])
            self.cv.append(self.cv[-1] + v[i])

    def metrics(self, i, price=None):
        if i < 0 or i >= len(self.c):
            return None
        ds = self.day[i]
        if i - ds < 33:
            return None                   # günün ilk 33 dakikası: karşılaştıracak veri yok
        p = price if price is not None else self.c[i]
        c5, c1 = self.c[i - 5], self.c[i - 1]
        recent = self.v[i - 2:i + 1]
        base = self.v[i - 32:i - 2]
        b = sum(base) / len(base) if base else 0
        r = sum(recent) / len(recent) if recent else 0
        vs = self.cv[i + 1] - self.cv[ds]
        vwap = (self.cpv[i + 1] - self.cpv[ds]) / vs if vs else p
        return {"ret5": (p / c5 - 1) * 100, "ret1": (p / c1 - 1) * 100, "vr": r / b if b else 0.0,
                "vwap": vwap, "above": p > vwap, "price": p}


def is_candidate(m, news_score=0, conf=None):
    """Sürekli mod için gevşek şart: yükseliyor, son dakika da yukarı, haber kötü değil, aşırı fırlamamış."""
    conf = conf or cfg
    if not m:
        return False
    if conf.get("newsBoost", True) and news_score <= -2:
        return False
    return m["ret5"] > 0.05 and m["ret1"] >= 0 and m["ret5"] <= float(conf["maxChase"]) and m["vr"] >= 0.8


def evaluate(m, news_score=0, conf=None):
    """İvme puanı (1-5) + haber bonusu. Döner: (al_mı, toplam_puan, ivme_puanı, açıklama)."""
    conf = conf or cfg
    if not m:
        return False, 0.0, 0.0, "veri az"
    thr, vm = float(conf["momThr"]), float(conf["volMult"])
    mom = 0.0
    if m["ret5"] > 0:
        mom = max(0.0, min(5.0, 1 + min(2.0, m["ret5"] / thr - 1) + min(2.0, m["vr"] / vm - 1)))
    bonus = 0
    if conf.get("newsBoost", True):
        if news_score <= -2:
            return False, 0.0, mom, "olumsuz haber"
        bonus = 2 if news_score >= 4 else 1 if news_score >= 2 else 0
    total = round(mom + bonus, 2)
    if m["ret5"] < thr:
        return False, total, mom, "ivme yok"
    if m["ret5"] > float(conf["maxChase"]):
        return False, total, mom, "çok fırlamış"
    if m["vr"] < vm:
        return False, total, mom, "hacim zayıf"
    if m["ret1"] < 0:
        return False, total, mom, "geri dönüyor"
    if not m["above"]:
        return False, total, mom, "VWAP altı"
    if total < float(conf["buyScore"]):
        return False, total, mom, "puan düşük"
    return True, total, mom, "SİNYAL"


def exit_reason(pos, price_hi, price_lo, price_close, held_min, conf=None):
    """Kâr al / zarar kes / ivme bitti / süre. Fiyatlar: o anki en yüksek, en düşük, son."""
    conf = conf or cfg
    sp = float(conf["spread"]) / 100
    e = pos["entry"]
    hi_pl = (price_hi * (1 - sp) - e) / e * 100
    lo_pl = (price_lo * (1 - sp) - e) / e * 100
    cl_pl = (price_close * (1 - sp) - e) / e * 100
    pos["peak"] = max(pos.get("peak", 0.0), hi_pl)
    if lo_pl <= -float(conf["sl"]):                        # önce zarar kes (temkinli)
        return "ZARAR KES", e * (1 - float(conf["sl"]) / 100) / (1 - sp)
    if hi_pl >= float(conf["tp"]):
        return "KÂR AL", e * (1 + float(conf["tp"]) / 100) / (1 - sp)
    if pos["peak"] >= float(conf["trailStart"]) and cl_pl <= pos["peak"] - float(conf["trail"]):
        return "İVME BİTTİ", price_close
    if held_min >= float(conf["maxHoldMin"]):
        return "SÜRE DOLDU", price_close
    return None, None


def news_score_for(sym, at_ms=None):
    at_ms = at_ms or now_ms()
    best, worst = 0, 0
    for n in state["news"]:
        if n["symbols"] and n["symbols"][0] == sym and 0 <= at_ms - n["time"] <= NEWS_WINDOW_MIN * 60000:
            best, worst = max(best, n["score"]), min(worst, n["score"])
    return worst if worst <= -2 else best


# ================= Sahte cüzdan =================
def save_wallet():
    save_json(WALLET_FILE, wallet)


def buy(sym, price, why, score):
    if sym in wallet["positions"] or len(wallet["positions"]) >= int(cfg["maxPos"]):
        return
    if cooldown.get(sym, 0) > time.time():
        return
    amount = float(cfg["amount"])
    if wallet["cash"] < amount:
        return
    fill = price * (1 + float(cfg["spread"]) / 100)
    with lock:
        wallet["cash"] -= amount
        wallet["positions"][sym] = {"qty": amount / fill, "entry": fill, "opened": now_ms(), "peak": 0.0,
                                    "news": why, "score": score}
        save_wallet()
    print(f"  ALIM  {sym}  ${amount:.0f} @ {fill:.2f}  puan {score}  {why}")


def sell(sym, reason, price):
    p = wallet["positions"].get(sym)
    if not p:
        return
    exit_ = price * (1 - float(cfg["spread"]) / 100)
    pnl = (exit_ - p["entry"]) * p["qty"]
    with lock:
        wallet["cash"] += exit_ * p["qty"]
        del wallet["positions"][sym]
        wallet["trades"].append({"symbol": sym, "buyTime": p["opened"], "sellTime": now_ms(), "entry": p["entry"],
                                 "exit": exit_, "qty": p["qty"], "pnl": pnl,
                                 "pnlPct": (exit_ - p["entry"]) / p["entry"] * 100, "reason": reason,
                                 "news": p["news"]})
        save_wallet()
    cooldown[sym] = time.time() + float(cfg["cooldownMin"]) * 60
    print(f"  SATIŞ {sym}  {reason}  ${pnl:.2f}")


def manage_positions():
    syms = list(wallet["positions"])
    for sym, f in [(s, POOL.submit(fetch_chart, s)) for s in syms]:
        try:
            d = f.result()
        except Exception as e:
            print("  ! " + str(e))
            continue
        p = wallet["positions"].get(sym)
        if not p:
            continue
        if not (state["running"] and state["market_open"]):
            continue
        px = d["price"]
        reason, at = exit_reason(p, px, px, px, (now_ms() - p["opened"]) / 60000)
        if reason:
            sell(sym, reason, px if reason in ("İVME BİTTİ", "SÜRE DOLDU") else px)


# ================= Ana döngü =================
def step():
    if time.time() < state["backoff_until"]:
        return
    wl = [s.upper() for s in cfg["watchlist"]] or DEFAULTS["watchlist"]

    # 1) radar: dakikalık veri
    rs = []
    for _ in range(min(RADAR_PER_LOOP, len(wl))):
        rs.append(wl[cursor["radar"] % len(wl)])
        cursor["radar"] += 1
    charts = {}
    for sym, f in [(s, POOL.submit(fetch_chart, s)) for s in rs]:
        try:
            charts[sym] = f.result()
        except Exception as e:
            print("  ! " + str(e))

    # 2) haberler
    if cfg.get("newsBoost", True):
        ns = []
        for _ in range(min(NEWS_PER_LOOP, len(wl))):
            ns.append(wl[cursor["news"] % len(wl)])
            cursor["news"] += 1
        fresh = []
        for sym, f in [(s, POOL.submit(fetch_news, s)) for s in ns]:
            try:
                items = f.result()
            except Exception:
                continue
            new = [i for i in items if i["id"] not in seen]
            for i in new:
                seen.add(i["id"])
            primed.add(sym)
            fresh += new
        if fresh:
            with lock:
                state["news"] = sorted(fresh + state["news"], key=lambda i: i["time"], reverse=True)[:150]

    # 3) sinyal + alım
    for sym, d in charts.items():
        s = Series(d)
        last_done = len(s.c) - 2          # son mum yarım, bir öncekine kadar tamamlanmış
        m = s.metrics(last_done, d["price"])
        ns_ = news_score_for(sym)
        ok, total, mom, why = evaluate(m, ns_)
        cand = is_candidate(m, ns_)
        if not ok and cand and cfg.get("always"):
            why = "ADAY"
        state["radar"][sym] = {"symbol": sym, "price": d["price"], "cand": cand,
                               "ret1": m["ret1"] if m else 0, "ret5": m["ret5"] if m else 0,
                               "vr": m["vr"] if m else 0, "above": m["above"] if m else False,
                               "news": ns_, "score": total, "mom": mom, "why": why, "signal": ok, "time": now_ms()}
        if ok and state["running"] and state["market_open"]:
            txt = f"İvme %{m['ret5']:.2f}/5dk · hacim {m['vr']:.1f}x" + (f" · haber +{ns_}" if ns_ > 0 else "")
            buy(sym, d["price"], txt, total)
    state["scans"] += 1

    # 3b) SÜREKLİ MOD: boş yer varsa en iyi adayları al (turda en fazla 2)
    if cfg.get("always") and state["running"] and state["market_open"]:
        fresh_cut = now_ms() - 45000
        cands = [r for r in state["radar"].values()
                 if r.get("cand") and r["time"] >= fresh_cut and r["symbol"] not in wallet["positions"]
                 and cooldown.get(r["symbol"], 0) <= time.time()]
        cands.sort(key=lambda r: (r["score"], r["ret5"]), reverse=True)
        for r in cands[:2]:
            if len(wallet["positions"]) >= int(cfg["maxPos"]):
                break
            txt = f"Sürekli mod · %{r['ret5']:.2f}/5dk · hacim {r['vr']:.1f}x" + (f" · haber +{r['news']}" if r["news"] > 0 else "")
            buy(r["symbol"], r["price"], txt, r["score"])

    # 4) pozisyonlar
    if wallet["positions"]:
        manage_positions()


def loop():
    while True:
        try:
            step()
            state["error"] = None
        except urllib.error.URLError as e:
            state["error"] = f"İnternet / Yahoo bağlantı sorunu: {getattr(e, 'reason', e)}"
            print("  ! " + state["error"])
        except Exception as e:
            state["error"] = str(e)
            print("  ! " + str(e))
        if time.time() < state["backoff_until"]:
            state["error"] = "Yahoo yavaşla dedi, birazdan devam"
        time.sleep(LOOP_SECONDS)


# ================= Geriye dönük test =================
bt_state = {"running": False, "progress": "", "result": None}


def backtest(days, conf):
    bt_state.update(running=True, progress="Veri indiriliyor…", result=None)
    try:
        wl = [s.upper() for s in conf["watchlist"]]
        series = {}
        futures = [(s, POOL.submit(fetch_chart, s, "5d")) for s in wl]
        for n, (sym, f) in enumerate(futures):
            try:
                series[sym] = Series(f.result())
            except Exception:
                pass
            bt_state["progress"] = f"Veri indiriliyor… {n + 1}/{len(wl)}"
        if not series:
            raise RuntimeError("Hiç veri alınamadı")
        # son N günü seç
        all_days = sorted({s.ts[s.day[i]] for s in series.values() for i in range(len(s.ts))})
        day_keys = sorted({datetime.datetime.fromtimestamp(t - 5 * 3600, datetime.timezone.utc).date() for t in all_days})
        use = set(day_keys[-days:])
        # zaman çizelgesi: (ts, sym, index)
        events = []
        for sym, s in series.items():
            for i, t in enumerate(s.ts):
                if datetime.datetime.fromtimestamp(t - 5 * 3600, datetime.timezone.utc).date() in use:
                    events.append((t, sym, i))
        events.sort()
        bt_state["progress"] = "Simülasyon çalışıyor…"
        cash = float(conf["startCash"])
        pos, trades, cd = {}, [], {}
        amount, sp = float(conf["amount"]), float(conf["spread"]) / 100
        conf2 = dict(conf, newsBoost=False)          # geçmiş haber yok: sadece fiyat
        for t, sym, i in events:
            s = series[sym]
            last_of_day = (i + 1 >= len(s.ts)) or (s.day[i + 1] != s.day[i])
            if sym in pos:
                p = pos[sym]
                held = (t - p["t"]) / 60
                reason, at = exit_reason(p, s.h[i], s.l[i], s.c[i], held, conf2)
                if not reason and last_of_day:
                    reason, at = "GÜN SONU", s.c[i]
                if reason:
                    ex = at * (1 - sp)
                    pnl = (ex - p["entry"]) * p["qty"]
                    cash += ex * p["qty"]
                    trades.append({"symbol": sym, "buyTime": p["t"] * 1000, "sellTime": t * 1000, "entry": p["entry"],
                                   "exit": ex, "qty": p["qty"], "pnl": pnl, "pnlPct": (ex - p["entry"]) / p["entry"] * 100,
                                   "reason": reason, "news": p["why"]})
                    del pos[sym]
                    cd[sym] = t + float(conf["cooldownMin"]) * 60
                continue
            if last_of_day or len(pos) >= int(conf["maxPos"]) or cash < amount or cd.get(sym, 0) > t:
                continue
            m = s.metrics(i)
            ok, total, mom, why = evaluate(m, 0, conf2)
            if not ok and conf2.get("always") and is_candidate(m, 0, conf2):
                ok = True
            if ok:
                fill = s.c[i] * (1 + sp)
                cash -= amount
                pos[sym] = {"entry": fill, "qty": amount / fill, "t": t, "peak": 0.0,
                            "why": f"İvme %{m['ret5']:.2f}/5dk · hacim {m['vr']:.1f}x"}
        # sonuç
        eq, peak, dd = 0.0, 0.0, 0.0
        curve = []
        for tr in trades:
            eq += tr["pnl"]
            peak = max(peak, eq)
            dd = min(dd, eq - peak)
            curve.append(round(eq, 2))
        per_day = {}
        for tr in trades:
            k = datetime.datetime.fromtimestamp(tr["sellTime"] / 1000 - 5 * 3600, datetime.timezone.utc).strftime("%d.%m")
            dct = per_day.setdefault(k, {"day": k, "pnl": 0.0, "n": 0, "win": 0})
            dct["pnl"] += tr["pnl"]; dct["n"] += 1; dct["win"] += tr["pnl"] > 0
        wins = sum(1 for x in trades if x["pnl"] > 0)
        bt_state["result"] = {
            "days": len(use), "symbols": len(series), "trades": trades[-400:], "count": len(trades),
            "total": sum(x["pnl"] for x in trades), "wins": wins, "rate": wins / len(trades) * 100 if trades else 0,
            "avg": sum(x["pnl"] for x in trades) / len(trades) if trades else 0, "maxdd": dd, "curve": curve,
            "perDay": list(per_day.values()),
            "reasons": {r: sum(1 for x in trades if x["reason"] == r) for r in {x["reason"] for x in trades}},
        }
        bt_state["progress"] = "Bitti"
    except Exception as e:
        bt_state["progress"] = "Hata: " + str(e)
    finally:
        bt_state["running"] = False


# ================= Ekran için =================
def snapshot():
    with lock:
        positions, equity = [], wallet["cash"]
        for sym, p in wallet["positions"].items():
            q = state["quotes"].get(sym)
            cur = q["price"] if q else p["entry"]
            equity += cur * p["qty"]
            positions.append({"symbol": sym, "qty": p["qty"], "entry": p["entry"], "current": cur,
                              "plpc": (cur * (1 - float(cfg["spread"]) / 100) - p["entry"]) / p["entry"] * 100,
                              "peak": p.get("peak", 0.0), "opened": p["opened"], "news": p["news"]})
        radar = sorted(state["radar"].values(), key=lambda r: (r["signal"], r["score"], r["ret5"]), reverse=True)
        return {"running": state["running"], "market_open": state["market_open"], "error": state["error"],
                "scans": state["scans"], "news": state["news"][:60], "quotes": state["quotes"], "radar": radar[:25],
                "signals": [r["symbol"] for r in radar if r["signal"]],
                "cash": wallet["cash"], "equity": equity, "positions": positions, "trades": wallet["trades"],
                "settings": {k: cfg[k] for k in DEFAULTS}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/status":
            self.send_json({"ok": True, "mode": "live"})
        elif self.path == "/api/state":
            self.send_json(snapshot())
        elif self.path == "/api/backtest":
            self.send_json(bt_state)
        else:
            self.send_json({"error": "yok"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        if self.path == "/api/settings":
            for k in NUM_KEYS:
                if k in body:
                    try:
                        cfg[k] = float(body[k])
                    except (TypeError, ValueError):
                        pass
            if "newsBoost" in body:
                cfg["newsBoost"] = bool(body["newsBoost"])
            if "always" in body:
                cfg["always"] = bool(body["always"])
            if "watchlist" in body:
                wl = body["watchlist"]
                if isinstance(wl, str):
                    wl = wl.replace(",", " ").split()
                cfg["watchlist"] = [s.strip().upper() for s in wl if s.strip()][:80] or DEFAULTS["watchlist"]
            save_json(CONFIG_FILE, cfg)
            self.send_json({"ok": True})
        elif self.path == "/api/start":
            state["running"] = True
            print("> Bot BAŞLADI")
            self.send_json({"ok": True})
        elif self.path == "/api/stop":
            state["running"] = False
            print("> Bot DURDU")
            if body.get("sell_all"):
                def go():
                    for sym in list(wallet["positions"]):
                        try:
                            sell(sym, "ELLE SATIŞ", fetch_chart(sym)["price"])
                        except Exception as e:
                            state["error"] = str(e)
                threading.Thread(target=go, daemon=True).start()
            self.send_json({"ok": True})
        elif self.path == "/api/reset":
            state["running"] = False
            with lock:
                wallet.clear()
                wallet.update({"cash": float(cfg["startCash"]), "positions": {}, "trades": []})
                save_wallet()
            self.send_json({"ok": True})
        elif self.path == "/api/backtest":
            if bt_state["running"]:
                self.send_json({"ok": False, "error": "Test zaten çalışıyor"})
                return
            days = max(1, min(5, int(body.get("days", 5))))
            conf = dict(cfg)
            threading.Thread(target=backtest, args=(days, conf), daemon=True).start()
            self.send_json({"ok": True})
        else:
            self.send_json({"error": "yok"}, 404)


def open_ui(url):
    """Macar Ofis gibi Microsoft Edge'de aç; Edge yoksa varsayılan tarayıcı."""
    if os.name == "nt":
        try:
            subprocess.Popen(["cmd", "/c", "start", "", "msedge", url], creationflags=0x08000000)
            return
        except Exception:
            pass
    webbrowser.open(url)


def main():
    print("=" * 60)
    print("  HİSSE BOTU  ·  momentum + haber desteği  ·  SAHTE PARA")
    print(f"  Ekran: http://127.0.0.1:{PORT}")
    print("  Kapatmak için bu pencerede Ctrl+C")
    print("=" * 60)
    threading.Thread(target=loop, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Timer(1.0, lambda: open_ui(f"http://127.0.0.1:{PORT}")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    if wallet["positions"]:
        print(f"\nDİKKAT: {len(wallet['positions'])} açık pozisyon var: {', '.join(wallet['positions'])}")
        if input("Hepsini satayım mı? (e/h): ").strip().lower().startswith("e"):
            for sym in list(wallet["positions"]):
                try:
                    sell(sym, "ELLE SATIŞ", fetch_chart(sym)["price"])
                except Exception as e:
                    print("  ! " + str(e))
    print("Görüşürüz patron!")


if __name__ == "__main__":
    main()
