# -*- coding: utf-8 -*-
"""
HİSSE BOTU - momentum + açılış kırılımı + 11 trader skill, SAHTE para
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
import araclar as A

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
    # strateji (skill: entry / exit / time machine)
    "strategy": "both",      # momentum | orb | both
    "orMinutes": 15,         # açılış aralığı (dk)
    "rMult": 2.0,            # ORB hedefi = kaç R
    "orbVolCheck": True,     # kırılım mumunda hacim kontrolü
    "tmFilter": True,        # her girişten önce Time Machine
    "tmMinEdge": 0.0,        # hedef payı, başabaş payını en az kaç puan geçmeli (%)
    # risk (skill: risk)
    "maxDailyLoss": 150, "maxTradesPerDay": 30, "minRR": 1.0,
    "noEntriesBefore": "09:45", "noEntriesAfter": "15:30", "flatBy": "15:55", "blocked": [],
    # bütçe (skill: budget)
    "sizing": "fixed",       # fixed | risk
    "maxLossPerTrade": 50, "maxOrderUsd": 4000, "cashBuffer": 10,
    # haber / bilanço / kongre
    "secUA": "",             # SEC kimliği: "Ad Soyad eposta@ornek.com"
    "avoidEarnings": True,   # bugün bilanço (8-K madde 2.02) açıklayan hisseye girme
    "congressMembers": [],
    "watchlist": ["AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META", "GOOGL", "AMD", "NFLX", "PLTR",
                  "AVGO", "INTC", "COIN", "UBER", "DIS", "BA", "JPM", "NKE", "SHOP", "SMCI",
                  "MU", "ARM", "TSM", "QCOM", "ORCL", "CRM", "ADBE", "PYPL", "SQ", "HOOD",
                  "MSTR", "RIVN", "LCID", "NIO", "F", "GM", "SNAP", "PINS", "RBLX", "ABNB",
                  "WMT", "COST", "TGT", "SBUX", "MCD", "PFE", "LLY", "NVO", "XOM", "BAC"],
}
NUM_KEYS = ["momThr", "volMult", "buyScore", "maxChase", "cooldownMin", "tp", "sl", "trailStart", "trail",
            "maxHoldMin", "amount", "maxPos", "spread", "startCash", "orMinutes", "rMult", "tmMinEdge",
            "maxDailyLoss", "maxTradesPerDay", "minRR", "maxLossPerTrade", "maxOrderUsd", "cashBuffer"]
STR_KEYS = ["strategy", "noEntriesBefore", "noEntriesAfter", "flatBy", "sizing", "secUA"]
BOOL_KEYS = ["newsBoost", "always", "orbVolCheck", "tmFilter", "avoidEarnings"]
LIST_KEYS = ["watchlist", "blocked", "congressMembers"]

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
         "scans": 0, "backoff_until": 0, "scanner": {}, "scanner_at": 0, "risk_note": "", "events": []}
seen = set()
cooldown = {}                  # sym -> bu zamana kadar alma
orb_done = {}                  # sym -> gün (ORB günde bir kez)
earnings_day = {}              # sym -> gün (8-K 2.02)
tm_cache = {}                  # sym -> (gün, pool)
cache = {"cik": None, "congress": (0, None), "analyst": {}}
cursor = {"radar": 0, "news": 0, "sec": 0, "scan": 0}
POOL = ThreadPoolExecutor(max_workers=WORKERS)


def event(kind, text):
    """Ekrandaki bildirimler için (alım, satım, limit, açılış zili)."""
    with lock:
        state["events"].append({"id": now_ms() + len(state["events"]), "kind": kind, "text": text, "time": now_ms()})
        state["events"] = state["events"][-50:]


# ================= Yahoo / SEC / Meclis =================
def http_get(url, ua=None, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": ua or UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429 and "yahoo" in url:
            state["backoff_until"] = time.time() + 30
            raise RuntimeError("Yahoo çok fazla istek dedi, 30 sn yavaşlıyorum")
        raise


def fetch_chart(sym, rng="1d", interval="1m"):
    last = None
    for host in ("query1", "query2"):
        try:
            raw = http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
                           f"?interval={interval}&range={rng}")
            res = json.loads(raw)["chart"]["result"][0]
            meta = res["meta"]
            q = (res.get("indicators") or {}).get("quote") or [{}]
            q = q[0] if q else {}
            data = {"ts": res.get("timestamp") or [], "o": q.get("open") or [], "c": q.get("close") or [],
                    "h": q.get("high") or [], "l": q.get("low") or [], "v": q.get("volume") or []}
            price = float(meta["regularMarketPrice"])
            prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or price)
            reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
            t = time.time()
            is_open = bool(reg) and reg.get("start", 0) <= t <= reg.get("end", 0)
            data.update(price=price, prev=prev, open=is_open)
            if rng == "1d" and interval == "1m":
                with lock:
                    state["quotes"][sym] = {"price": price, "change": (price - prev) / prev * 100 if prev else 0,
                                            "time": now_ms(), "open": is_open}
                    if state["market_open"] is False and is_open:
                        event("bell", "Borsa açıldı 🔔")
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
                      "link": (it.findtext("link") or "").strip(), "score": score_headline(title, summary),
                      "tags": A.news_tags(title + " " + summary), "source": "Yahoo"})
    return items


def pick_symbol(feed_sym, text):
    t = " " + text.lower() + " "
    if any(n in t for n in NAMES.get(feed_sym, [])) or f"({feed_sym.lower()})" in t:
        return feed_sym
    for sym in cfg["watchlist"]:
        if any(n in t for n in NAMES.get(sym, [])) or f"({sym.lower()})" in t:
            return sym
    return feed_sym


def sec_ua():
    ua = (cfg.get("secUA") or "").strip()
    return ua if "@" in ua else None


def cik_map():
    if cache["cik"] is None:
        raw = http_get("https://www.sec.gov/files/company_tickers.json", ua=sec_ua(), timeout=20)
        cache["cik"] = {v["ticker"].upper(): int(v["cik_str"]) for v in json.loads(raw).values()}
    return cache["cik"]


def fetch_sec_8k(sym):
    cik = cik_map().get(sym.upper())
    if not cik:
        return []
    raw = http_get(f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=8-K"
                   f"&dateb=&owner=include&count=10&output=atom", ua=sec_ua(), timeout=15)
    return A.parse_sec_atom(raw, sym)


# ================= Momentum sinyali (canlı ve test aynı) =================
class Series:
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
        self.et = [A.et_of_ts(t) for t in ts]
        self.day = []
        start = 0
        for i in range(len(ts)):
            if i and self.et[i].date() != self.et[i - 1].date():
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
            return None
        p = price if price is not None else self.c[i]
        c5, c1 = self.c[i - 5], self.c[i - 1]
        recent, base = self.v[i - 2:i + 1], self.v[i - 32:i - 2]
        b = sum(base) / len(base) if base else 0
        r = sum(recent) / len(recent) if recent else 0
        vs = self.cv[i + 1] - self.cv[ds]
        vwap = (self.cpv[i + 1] - self.cpv[ds]) / vs if vs else p
        return {"ret5": (p / c5 - 1) * 100, "ret1": (p / c1 - 1) * 100, "vr": r / b if b else 0.0,
                "vwap": vwap, "above": p > vwap, "price": p}


def is_candidate(m, news_score=0, conf=None):
    conf = conf or cfg
    if not m:
        return False
    if conf.get("newsBoost", True) and news_score <= -2:
        return False
    return m["ret5"] > 0.05 and m["ret1"] >= 0 and m["ret5"] <= float(conf["maxChase"]) and m["vr"] >= 0.8


def evaluate(m, news_score=0, conf=None):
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


def exit_reason(pos, hi, lo, close, held_min, now_min, conf=None):
    """Döner: (sebep, satış fiyatı) ya da (None, None). Aynı mumda stop ve hedef varsa stop (temkinli)."""
    conf = conf or cfg
    sp = float(conf["spread"]) / 100
    e = pos["entry"]
    stop, target = pos.get("stop"), pos.get("target")
    pos["peak"] = max(pos.get("peak", 0.0), (hi * (1 - sp) - e) / e * 100)
    if stop and lo <= stop:
        return "ZARAR KES", (close if hi < stop else stop)     # mum tamamen stopun altındaysa boşluk: kapanıştan
    if target and hi >= target:
        return ("HEDEF (2R)" if pos.get("strategy") == "ORB" else "KÂR AL"), target
    if A.flat_time(conf, A.et_now() if now_min is None else _fake_et(now_min)):
        return "GÜN SONU", close
    if pos.get("strategy") != "ORB":
        cl_pl = (close * (1 - sp) - e) / e * 100
        if pos["peak"] >= float(conf["trailStart"]) and cl_pl <= pos["peak"] - float(conf["trail"]):
            return "İVME BİTTİ", close
        if held_min >= float(conf["maxHoldMin"]):
            return "SÜRE DOLDU", close
    return None, None


def _fake_et(m):
    return datetime.datetime(2000, 1, 3, m // 60, m % 60)


def news_score_for(sym, at_ms=None):
    at_ms = at_ms or now_ms()
    best, worst = 0, 0
    for n in state["news"]:
        if n["symbols"] and n["symbols"][0] == sym and 0 <= at_ms - n["time"] <= NEWS_WINDOW_MIN * 60000:
            best, worst = max(best, n["score"]), min(worst, n["score"])
    return worst if worst <= -2 else best


# ================= Time Machine (skill) =================
def tm_for(sym, entry, stop, target):
    today = A.et_now().date()
    c = tm_cache.get(sym)
    if not c or c[0] != today:
        try:
            pool = A.build_pool(A.sessions_5m_from(fetch_chart(sym, "60d", "5m")))
        except Exception as e:
            print(f"  ! TM {sym}: {e}")
            pool = None
        tm_cache[sym] = (today, pool)
    pool = tm_cache[sym][1]
    if not pool:
        return None
    now_m = A.minutes(A.et_now())
    k = max(1, min(A.SESSION_BARS - 2, (now_m - A.OPEN_MIN) // 5))
    last = max(k + 1, min(A.SESSION_BARS - 1, (A.hhmm_to_min(cfg["flatBy"], 955) - A.OPEN_MIN) // 5 - 1))
    return A.simulate(pool, entry, stop, target, k, last)


# ================= Sahte cüzdan (skill: broker) =================
def save_wallet():
    save_json(WALLET_FILE, wallet)


def today_trades():
    d = A.et_now().date()
    return [t for t in wallet["trades"] if A.et_of_ts(t["sellTime"] / 1000).date() == d]


def try_enter(sym, price, why, score, strategy, stop, target):
    """Risk -> bilanço -> bütçe -> Time Machine kapıları. Geçerse sahte alım."""
    if sym in wallet["positions"] or len(wallet["positions"]) >= int(cfg["maxPos"]):
        return False
    if cooldown.get(sym, 0) > time.time():
        return False
    now_et = A.et_now()
    block = A.risk_check(cfg, today_trades(), len(wallet["positions"]), now_et, sym, price, stop, target)
    if block:
        state["risk_note"] = f"{sym}: {block}"
        return False
    if cfg.get("avoidEarnings") and earnings_day.get(sym) == now_et.date():
        state["risk_note"] = f"{sym}: bugün bilanço günü"
        return False
    qty, amount, size_why = A.size_position(cfg, wallet["cash"], price, stop)
    if qty <= 0:
        state["risk_note"] = f"{sym}: bütçe ({size_why})"
        return False
    tm = None
    if cfg.get("tmFilter"):
        tm = tm_for(sym, price, stop, target)
        if tm and (tm["lean"] is None or tm["lean"] * 100 < float(cfg["tmMinEdge"])):
            state["risk_note"] = f"{sym}: Time Machine reddetti ({A.tm_verdict(tm)})"
            cooldown[sym] = time.time() + 300
            return False
    fill = price * (1 + float(cfg["spread"]) / 100)
    qty = amount / fill if cfg.get("sizing") != "risk" else qty
    with lock:
        wallet["cash"] -= qty * fill
        wallet["positions"][sym] = {"qty": qty, "entry": fill, "opened": now_ms(), "peak": 0.0, "news": why,
                                    "score": score, "strategy": strategy, "stop": round(stop, 2),
                                    "target": round(target, 2),
                                    "tm": {"p_target": tm["p_target"], "p_stop": tm["p_stop"],
                                           "verdict": A.tm_verdict(tm)} if tm else None}
        save_wallet()
    msg = f"ALIM {sym} [{strategy}] ${qty * fill:.0f} @ {fill:.2f} stop {stop:.2f} hedef {target:.2f}"
    if tm:
        msg += f" · TM hedef %{tm['p_target'] * 100:.0f} / stop %{tm['p_stop'] * 100:.0f}"
    print("  " + msg)
    event("buy", msg)
    return True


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
                                 "news": p["news"], "strategy": p.get("strategy", "MOM")})
        save_wallet()
    cooldown[sym] = time.time() + float(cfg["cooldownMin"]) * 60
    msg = f"SATIŞ {sym} {reason} ${pnl:+.2f}"
    print("  " + msg)
    event("sell", msg)
    lost = -sum(t["pnl"] for t in today_trades())
    if float(cfg["maxDailyLoss"]) > 0 and lost >= float(cfg["maxDailyLoss"]):
        event("limit", f"Günlük zarar limiti doldu (−${lost:.0f}), bugün yeni giriş yok")


def manage_positions():
    syms = list(wallet["positions"])
    now_et = A.et_now()
    for sym, f in [(s, POOL.submit(fetch_chart, s)) for s in syms]:
        try:
            d = f.result()
        except Exception as e:
            print("  ! " + str(e))
            continue
        p = wallet["positions"].get(sym)
        if not p or not (state["running"] and state["market_open"]):
            continue
        px = d["price"]
        if not p.get("stop"):     # eski sürüm pozisyonu
            p["stop"] = p["entry"] * (1 - float(cfg["sl"]) / 100)
            p["target"] = p["entry"] * (1 + float(cfg["tp"]) / 100)
        reason, at = exit_reason(p, px, px, px, (now_ms() - p["opened"]) / 60000, A.minutes(now_et))
        if reason:
            sell(sym, reason, px)


# ================= Tarayıcı (skill: scanner) =================
def run_scanner():
    wl = [s.upper() for s in cfg["watchlist"]]
    res = {}
    for sym, f in [(s, POOL.submit(fetch_chart, s, "3mo", "1d")) for s in wl]:
        try:
            d = f.result()
        except Exception:
            continue
        closes = A.daily_closes(d)
        tags, nums = A.find_setups(closes)
        res[sym] = {"symbol": sym, "price": d["price"], "change": (d["price"] / d["prev"] - 1) * 100 if d["prev"] else 0,
                    "setups": [A.SETUP_TR[t] for t in tags], "rsi": nums.get("rsi"), "high20": nums.get("high20"),
                    "ma20": nums.get("ma20")}
    with lock:
        state["scanner"] = res
        state["scanner_at"] = now_ms()


# ================= Ana döngü =================
def step():
    if time.time() < state["backoff_until"]:
        return
    wl = [s.upper() for s in cfg["watchlist"]] or DEFAULTS["watchlist"]
    now_et = A.et_now()
    now_m = A.minutes(now_et)
    strat = cfg.get("strategy", "both")

    # tarayıcı: açılışta ve 30 dakikada bir
    if now_ms() - state["scanner_at"] > 30 * 60000:
        state["scanner_at"] = now_ms()
        threading.Thread(target=run_scanner, daemon=True).start()

    # 1) radar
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

    # 2) haberler (Yahoo) + SEC 8-K
    if cfg.get("newsBoost", True):
        ns = []
        for _ in range(min(NEWS_PER_LOOP, len(wl))):
            ns.append(wl[cursor["news"] % len(wl)])
            cursor["news"] += 1
        jobs = [(s, POOL.submit(fetch_news, s)) for s in ns]
        if sec_ua():
            s8 = wl[cursor["sec"] % len(wl)]
            cursor["sec"] += 1
            jobs.append((s8, POOL.submit(fetch_sec_8k, s8)))
        fresh = []
        for sym, f in jobs:
            try:
                items = f.result()
            except Exception:
                continue
            for i in items:
                if i.get("earnings") and now_ms() - i["time"] < 24 * 3600 * 1000:
                    earnings_day[i["symbols"][0]] = now_et.date()
            new = [i for i in items if i["id"] not in seen]
            for i in new:
                seen.add(i["id"])
            fresh += new
        if fresh:
            with lock:
                state["news"] = sorted(fresh + state["news"], key=lambda i: i["time"], reverse=True)[:150]

    trading = state["running"] and state["market_open"]

    # 3) sinyaller
    for sym, d in charts.items():
        s = Series(d)
        last_done = len(s.c) - 2
        m = s.metrics(last_done, d["price"])
        ns_ = news_score_for(sym)
        ok, total, mom, why = evaluate(m, ns_)
        cand = is_candidate(m, ns_)
        if strat == "orb":
            ok = False
        if not ok and cand and cfg.get("always") and strat != "orb":
            why = "ADAY"
        # ORB (skill: entry + exit)
        bars = [b for b in A.bars_from_chart(d) if b["et"].date() == now_et.date()
                and A.OPEN_MIN <= A.minutes(b["et"]) < A.CLOSE_MIN]
        orb = A.orb_signal(bars, int(cfg["orMinutes"]), cfg.get("orbVolCheck", True), complete_upto=now_m) if bars else {"state": "aralık", "or": None}
        orb_info = {"state": orb["state"]}
        if orb.get("or"):
            orb_info.update(high=orb["or"]["high"], low=orb["or"]["low"])
        if orb["state"] == "kırıldı":
            fresh_bar = orb["index"] == orb["count"] - 1 and d["price"] <= orb["bar"]["c"] * 1.005
            orb_info["fresh"] = fresh_bar
            if strat in ("orb", "both") and fresh_bar and orb_done.get(sym) != now_et.date():
                plan, err = A.exit_plan(d["price"], orb["or"]["high"], orb["or"]["low"], float(cfg["rMult"]))
                orb_done[sym] = now_et.date()
                if plan and trading:
                    txt = f"Açılış kırılımı · aralık {orb['or']['low']:.2f}–{orb['or']['high']:.2f}"
                    try_enter(sym, d["price"], txt, total, "ORB", plan["stop"], plan["target"])
                elif err:
                    orb_info["err"] = err
        state["radar"][sym] = {"symbol": sym, "price": d["price"], "cand": cand, "orb": orb_info,
                               "ret1": m["ret1"] if m else 0, "ret5": m["ret5"] if m else 0,
                               "vr": m["vr"] if m else 0, "above": m["above"] if m else False,
                               "news": ns_, "score": total, "mom": mom, "why": why, "signal": ok, "time": now_ms()}
        if ok and trading:
            txt = f"İvme %{m['ret5']:.2f}/5dk · hacim {m['vr']:.1f}x" + (f" · haber +{ns_}" if ns_ > 0 else "")
            p = d["price"]
            try_enter(sym, p, txt, total, "MOM", p * (1 - float(cfg["sl"]) / 100), p * (1 + float(cfg["tp"]) / 100))
    state["scans"] += 1

    # 3b) sürekli mod (sadece momentum)
    if cfg.get("always") and trading and strat != "orb":
        fresh_cut = now_ms() - 45000
        cands = [r for r in state["radar"].values()
                 if r.get("cand") and r["time"] >= fresh_cut and r["symbol"] not in wallet["positions"]
                 and cooldown.get(r["symbol"], 0) <= time.time()]
        cands.sort(key=lambda r: (r["score"], r["ret5"]), reverse=True)
        for r in cands[:2]:
            p = r["price"]
            txt = f"Sürekli mod · %{r['ret5']:.2f}/5dk · hacim {r['vr']:.1f}x"
            try_enter(r["symbol"], p, txt, r["score"], "MOM", p * (1 - float(cfg["sl"]) / 100), p * (1 + float(cfg["tp"]) / 100))

    # 4) pozisyonlar + gün sonu (skill: risk, flat by close)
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


def _summary(trades, n_days, n_syms):
    eq, peak, dd, curve = 0.0, 0.0, 0.0, []
    for tr in sorted(trades, key=lambda x: x["sellTime"]):
        eq += tr["pnl"]; peak = max(peak, eq); dd = min(dd, eq - peak); curve.append(round(eq, 2))
    per_day = {}
    for tr in trades:
        k = A.et_of_ts(tr["sellTime"] / 1000).strftime("%d.%m")
        dct = per_day.setdefault(k, {"day": k, "pnl": 0.0, "n": 0, "win": 0})
        dct["pnl"] += tr["pnl"]; dct["n"] += 1; dct["win"] += tr["pnl"] > 0
    wins = sum(1 for x in trades if x["pnl"] > 0)
    tot = sum(x["pnl"] for x in trades)
    return {"days": n_days, "symbols": n_syms, "trades": sorted(trades, key=lambda x: x["sellTime"])[-400:],
            "count": len(trades), "total": tot, "wins": wins, "rate": wins / len(trades) * 100 if trades else 0,
            "avg": tot / len(trades) if trades else 0, "maxdd": dd, "curve": curve,
            "perDay": sorted(per_day.values(), key=lambda d: d["day"]),
            "reasons": {r: sum(1 for x in trades if x["reason"] == r) for r in {x["reason"] for x in trades}}}


def bt_momentum(series, use, conf):
    sp = float(conf["spread"]) / 100
    c2 = dict(conf, newsBoost=False)
    events = sorted((t, sym, i) for sym, s in series.items() for i, t in enumerate(s.ts) if s.et[i].date() in use)
    cash, pos, trades, cd = float(conf["startCash"]), {}, [], {}
    for t, sym, i in events:
        s = series[sym]
        m_et = A.minutes(s.et[i])
        if not (A.OPEN_MIN <= m_et < A.CLOSE_MIN):
            continue
        last_of_day = (i + 1 >= len(s.ts)) or (s.et[i + 1].date() != s.et[i].date())
        if sym in pos:
            p = pos[sym]
            reason, at = exit_reason(p, s.h[i], s.l[i], s.c[i], (t - p["t"]) / 60, m_et, c2)
            if not reason and last_of_day:
                reason, at = "GÜN SONU", s.c[i]
            if reason:
                ex = at * (1 - sp)
                pnl = (ex - p["entry"]) * p["qty"]
                cash += ex * p["qty"]
                trades.append({"symbol": sym, "buyTime": p["t"] * 1000, "sellTime": t * 1000, "entry": p["entry"],
                               "exit": ex, "qty": p["qty"], "pnl": pnl, "pnlPct": (ex - p["entry"]) / p["entry"] * 100,
                               "reason": reason, "news": p["why"], "strategy": "MOM"})
                del pos[sym]
                cd[sym] = t + float(conf["cooldownMin"]) * 60
            continue
        if last_of_day or len(pos) >= int(conf["maxPos"]) or cd.get(sym, 0) > t:
            continue
        m = s.metrics(i)
        ok, total, mom, why = evaluate(m, 0, c2)
        if not ok and c2.get("always") and is_candidate(m, 0, c2):
            ok = True
        if not ok:
            continue
        day_tr = [x for x in trades if A.et_of_ts(x["sellTime"] / 1000).date() == s.et[i].date()]
        if A.risk_check(conf, day_tr, len([1 for q in pos.values() if A.et_of_ts(q["t"]).date() == s.et[i].date()]),
                        s.et[i], sym):
            continue
        price = s.c[i]
        stop, target = price * (1 - float(conf["sl"]) / 100), price * (1 + float(conf["tp"]) / 100)
        qty, amount, _ = A.size_position(conf, cash, price, stop)
        if qty <= 0:
            continue
        fill = price * (1 + sp)
        qty = amount / fill if conf.get("sizing") != "risk" else qty
        cash -= qty * fill
        pos[sym] = {"entry": fill, "qty": qty, "t": t, "peak": 0.0, "stop": stop, "target": target, "strategy": "MOM",
                    "why": f"İvme %{m['ret5']:.2f}/5dk · hacim {m['vr']:.1f}x"}
    return trades


def bt_orb(series, use, conf):
    sp = float(conf["spread"]) / 100
    orm = int(conf["orMinutes"])
    flat = A.hhmm_to_min(conf.get("flatBy"), 955)
    cands = []
    for sym, s in series.items():
        bars_all = [{"t": s.ts[i], "et": s.et[i], "o": s.c[i - 1] if i else s.c[i], "h": s.h[i], "l": s.l[i],
                     "c": s.c[i], "v": s.v[i]} for i in range(len(s.ts))]
        for day, bars in A.sessions_of(bars_all):
            if day not in use:
                continue
            sig = A.orb_signal(bars, orm, conf.get("orbVolCheck", True), complete_upto=A.CLOSE_MIN)
            if sig["state"] != "kırıldı":
                continue
            entry_min = sig["bar"]["start"] + 5
            entry = sig["bar"]["c"]
            plan, err = A.exit_plan(entry, sig["or"]["high"], sig["or"]["low"], float(conf["rMult"]))
            if not plan:
                continue
            # çıkış: giriş mumundan sonraki 1 dk mumlar
            rest = [b for b in bars if A.minutes(b["et"]) >= entry_min]
            reason, at, t_out = None, None, None
            for b in rest:
                mm = A.minutes(b["et"])
                if b["l"] <= plan["stop"]:
                    reason, at, t_out = "ZARAR KES", plan["stop"], b["t"]; break
                if b["h"] >= plan["target"]:
                    reason, at, t_out = "HEDEF (2R)", plan["target"], b["t"]; break
                if mm >= flat:
                    reason, at, t_out = "GÜN SONU", b["c"], b["t"]; break
            if not reason and rest:
                reason, at, t_out = "GÜN SONU", rest[-1]["c"], rest[-1]["t"]
            if not reason:
                continue
            t_in = sig["bar"]["t"] + (5 - 1) * 60
            cands.append({"sym": sym, "t_in": t_in, "et_in": A.et_of_ts(t_in), "plan": plan, "reason": reason,
                          "at": at, "t_out": t_out, "why": f"Açılış kırılımı · aralık {sig['or']['low']:.2f}–{sig['or']['high']:.2f}"})
    cands.sort(key=lambda c: c["t_in"])
    cash, trades, open_ = float(conf["startCash"]), [], []
    for c in cands:
        open_ = [o for o in open_ if o["t_out"] > c["t_in"]]
        closed_today = [x for x in trades if A.et_of_ts(x["sellTime"] / 1000).date() == c["et_in"].date()
                        and x["sellTime"] <= c["t_in"] * 1000]
        if len(open_) >= int(conf["maxPos"]):
            continue
        if A.risk_check(conf, closed_today, len(open_), c["et_in"], c["sym"], c["plan"]["entry"], c["plan"]["stop"], c["plan"]["target"]):
            continue
        qty, amount, _ = A.size_position(conf, cash, c["plan"]["entry"], c["plan"]["stop"])
        if qty <= 0:
            continue
        fill = c["plan"]["entry"] * (1 + sp)
        qty = amount / fill if conf.get("sizing") != "risk" else qty
        ex = c["at"] * (1 - sp)
        pnl = (ex - fill) * qty
        trades.append({"symbol": c["sym"], "buyTime": c["t_in"] * 1000, "sellTime": c["t_out"] * 1000, "entry": fill,
                       "exit": ex, "qty": qty, "pnl": pnl, "pnlPct": (ex - fill) / fill * 100, "reason": c["reason"],
                       "news": c["why"], "strategy": "ORB"})
        open_.append({"t_out": c["t_out"]})
    return trades


def backtest(days, conf):
    bt_state.update(running=True, progress="Veri indiriliyor…", result=None)
    try:
        wl = [s.upper() for s in conf["watchlist"]]
        series = {}
        futures = [(s, POOL.submit(fetch_chart, s, "5d", "1m")) for s in wl]
        for n, (sym, f) in enumerate(futures):
            try:
                series[sym] = Series(f.result())
            except Exception:
                pass
            bt_state["progress"] = f"Veri indiriliyor… {n + 1}/{len(wl)}"
        if not series:
            raise RuntimeError("Hiç veri alınamadı")
        day_keys = sorted({e.date() for s in series.values() for e in s.et})
        use = set(day_keys[-days:])
        bt_state["progress"] = "Momentum deneniyor…"
        mom = bt_momentum(series, use, conf)
        bt_state["progress"] = "Açılış kırılımı deneniyor…"
        orb = bt_orb(series, use, conf)
        runs = {"Momentum": _summary(mom, len(use), len(series)), "Açılış kırılımı": _summary(orb, len(use), len(series)),
                "İkisi birden": _summary(mom + orb, len(use), len(series))}
        bt_state["result"] = {"runs": runs, "active": {"momentum": "Momentum", "orb": "Açılış kırılımı",
                                                       "both": "İkisi birden"}.get(conf.get("strategy"), "İkisi birden")}
        bt_state["progress"] = "Bitti"
    except Exception as e:
        bt_state["progress"] = "Hata: " + str(e)
    finally:
        bt_state["running"] = False


# ================= Bilanço analisti / Kongre =================
def analyst(sym):
    if not sec_ua():
        raise RuntimeError("Ayarlar'a SEC kimliğini gir (Ad Soyad + e-posta)")
    sym = sym.upper()
    c = cache["analyst"].get(sym)
    if c and time.time() - c[0] < 3600:
        return c[1]
    cik = cik_map().get(sym)
    if not cik:
        raise RuntimeError(f"{sym} SEC listesinde bulunamadı")
    raw = http_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", ua=sec_ua(), timeout=30)
    res = A.analyse(json.loads(raw))
    res["symbol"] = sym
    res["earnings_today"] = earnings_day.get(sym) == A.et_now().date()
    cache["analyst"][sym] = (time.time(), res)
    return res


def congress():
    t, rows = cache["congress"]
    if rows is None or time.time() - t > 3600:
        y = A.et_now().year
        rows = []
        for yy in (y, y - 1):
            try:
                rows += A.parse_ptr_index(http_get(A.INDEX_URL % yy, timeout=40), yy)
            except Exception as e:
                print(f"  ! Kongre {yy}: {e}")
            if len(rows) > 60:
                break
        uniq = {r["doc_id"]: r for r in rows}
        rows = sorted(uniq.values(), key=lambda r: (r["filed"], r["doc_id"]), reverse=True)
        cache["congress"] = (time.time(), rows)
    mem = [m.lower() for m in cfg.get("congressMembers", []) if m]
    out = [r for r in rows if not mem or any(m in r["name"].lower() for m in mem)]
    return out[:80]


def congress_detail(doc, year):
    pdf = http_get(A.PTR_URL % (int(year), doc), timeout=40)
    ticks = A.ptr_tickers(pdf)
    wl = set(s.upper() for s in cfg["watchlist"]) | set(wallet["positions"])
    return {"tickers": ticks, "watched": [t for t in ticks if t in wl]}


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
                              "peak": p.get("peak", 0.0), "opened": p["opened"], "news": p["news"],
                              "strategy": p.get("strategy", "MOM"), "stop": p.get("stop"), "target": p.get("target"),
                              "tm": p.get("tm")})
        radar = sorted(state["radar"].values(), key=lambda r: (r["signal"], r["orb"].get("state") == "kırıldı",
                                                               r["score"], r["ret5"]), reverse=True)
        tt = today_trades()
        risk = {"trades": len(tt), "maxTrades": cfg["maxTradesPerDay"], "pnl": sum(t["pnl"] for t in tt),
                "maxLoss": cfg["maxDailyLoss"], "note": state["risk_note"],
                "window": f"{cfg['noEntriesBefore']}–{cfg['noEntriesAfter']} NY · kapanış {cfg['flatBy']}",
                "nyTime": A.et_now().strftime("%H:%M")}
        return {"running": state["running"], "market_open": state["market_open"], "error": state["error"],
                "scans": state["scans"], "news": state["news"][:60], "quotes": state["quotes"], "radar": radar[:30],
                "signals": [r["symbol"] for r in radar if r["signal"]], "scanner": list(state["scanner"].values()),
                "scannerAt": state["scanner_at"], "risk": risk, "events": state["events"][-20:],
                "cash": wallet["cash"], "equity": equity, "positions": positions, "trades": wallet["trades"],
                "settings": {k: cfg[k] for k in DEFAULTS}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(data)
            elif u.path == "/api/status":
                self.send_json({"ok": True, "mode": "live"})
            elif u.path == "/api/state":
                self.send_json(snapshot())
            elif u.path == "/api/backtest":
                self.send_json(bt_state)
            elif u.path == "/api/analyst":
                self.send_json(analyst(q.get("sym", [""])[0]))
            elif u.path == "/api/congress":
                self.send_json({"rows": congress()})
            elif u.path == "/api/congress/detail":
                self.send_json(congress_detail(q.get("doc", [""])[0], q.get("year", ["2026"])[0]))
            elif u.path == "/api/scan":
                threading.Thread(target=run_scanner, daemon=True).start()
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "yok"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 400)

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
            for k in STR_KEYS:
                if k in body:
                    cfg[k] = str(body[k]).strip()
            for k in BOOL_KEYS:
                if k in body:
                    cfg[k] = bool(body[k])
            for k in LIST_KEYS:
                if k in body:
                    v = body[k]
                    if isinstance(v, str):
                        v = v.replace(",", " ").split() if k != "congressMembers" else v.split(",")
                    v = [x.strip() for x in v if x.strip()]
                    cfg[k] = [x.upper() for x in v][:80] if k != "congressMembers" else v
            if not cfg["watchlist"]:
                cfg["watchlist"] = DEFAULTS["watchlist"]
            cache["cik"] = cache["cik"] if sec_ua() else None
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
            threading.Thread(target=backtest, args=(days, dict(cfg)), daemon=True).start()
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
    print("=" * 64)
    print("  HİSSE BOTU  ·  momentum + açılış kırılımı + 11 trader skill  ·  SAHTE PARA")
    print(f"  Ekran: http://127.0.0.1:{PORT}")
    print("  Kapatmak için bu pencerede Ctrl+C")
    print("=" * 64)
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
