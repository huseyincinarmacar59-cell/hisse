# -*- coding: utf-8 -*-
"""
HİSSE · 7 ajanlı borsa sistemi · SAHTE PARA
Çalıştır: baslat.bat  (ya da: python bot.py)  ->  Edge'de http://127.0.0.1:8765

  1 Gözcü      ABD borsasındaki hisseleri sürekli izler (Yahoo Finance, 1 dk mumlar)
  2 Kâhin      her hisse için 5.000 senaryo simüle eder
  3 Sıralayıcı senaryoları ve fırsatları en olasıdan en olasısıza dizer
  4 Tüccar     sahte cüzdanda alır-satar (stop, hedef, süre, gün sonu, kaldıraç)
  5 Eleştirmen her karara "lehine / aleyhine" yazar
  6 Denetçi    kararların doğruluğunu sorgular, Kâhin'in tutma oranını ölçer
  7 Haberci    haberleri takip eder

Hiçbir aracı kuruma bağlanmaz. Ek kütüphane gerekmez (Python 3.9+).
"""
import email.utils
import json
import math
import os
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ajanlar as A

PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.json")
WALLET_FILE = os.path.join(HERE, "wallet.json")
REPLAY_FILE = os.path.join(HERE, "prova.json")
MANUAL_FILE = os.path.join(HERE, "hesabim.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

DEFAULTS = {
    "leverage": 1.0,          # 1 = kaldıraçsız
    "riskPct": 0.5,           # stopta kaybedilecek para = özsermayenin %'si
    "maxPos": 8,
    "minProb": 0.50,          # hedefe gitme olasılığı (Denetçi düzeltmesiyle) en az
    "minEV": 0.0,             # masraflar düşüldükten sonra beklenen getiri en az (%)
    "horizon": 30,            # Kâhin kaç dakika ileri bakar = en uzun tutma
    "sims": 5000,
    "stopAtr": 3.0, "rMult": 1.2,
    "spread": 0.02,           # büyük ABD hisselerinde gerçekçi alış-satış farkı (her yön)
    "cooldownMin": 10,
    "maxDailyLossPct": 2.0,   # günlük zarar özsermayenin bu %'sine ulaşınca yeni giriş yok
    "noEntriesBefore": "09:45", "noEntriesAfter": "15:30", "flatBy": "15:55",
    "startCash": 100000,
    "watchlist": ["AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META", "GOOGL", "AMD", "NFLX", "PLTR",
                  "AVGO", "INTC", "COIN", "UBER", "DIS", "BA", "JPM", "NKE", "SHOP", "SMCI",
                  "MU", "ARM", "TSM", "QCOM", "ORCL", "CRM", "ADBE", "PYPL", "HOOD", "MSTR",
                  "RIVN", "LCID", "NIO", "F", "GM", "SNAP", "PINS", "RBLX", "ABNB", "WMT",
                  "COST", "SBUX", "MCD", "PFE", "LLY", "XOM", "BAC", "SOFI", "MARA", "RIOT"],
}
NUM_KEYS = ["leverage", "riskPct", "maxPos", "minProb", "minEV", "horizon", "sims", "stopAtr", "rMult", "spread",
            "cooldownMin", "maxDailyLossPct", "startCash"]
STR_KEYS = ["noEntriesBefore", "noEntriesAfter", "flatBy"]
LIMITS = {"leverage": (1, 5), "riskPct": (0.05, 5), "maxPos": (1, 30), "minProb": (0.3, 0.9), "minEV": (-1, 2),
          "horizon": (5, 120), "sims": (500, 5000), "stopAtr": (0.5, 10), "rMult": (0.5, 5), "spread": (0, 1),
          "cooldownMin": (0, 240), "maxDailyLossPct": (0, 50), "startCash": (1000, 10_000_000)}


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def now_ms():
    return int(time.time() * 1000)


cfg = {**DEFAULTS, **load_json(CONFIG_FILE, {})}
wallet = load_json(WALLET_FILE, None) or {"cash": float(cfg["startCash"]), "positions": {}, "trades": [], "feed": []}
wallet.setdefault("feed", [])
lock = threading.RLock()
POOL = ThreadPoolExecutor(max_workers=8)

AGENTS = ["Gözcü", "Kâhin", "Sıralayıcı", "Tüccar", "Eleştirmen", "Denetçi", "Haberci"]
state = {
    "running": False, "market_open": None, "error": None, "backoff": 0,
    "watch": {},        # sym -> {price, change, metrics, time}
    "bars": {},         # sym -> bugünkü mumlar
    "hist": {},         # sym -> (gün, geçmiş mumlar)
    "oracle": {},       # sym -> Kâhin sonucu
    "news": [], "seen": set(),
    "cooldown": {}, "calib": A.calibration([]), "risk_note": "",
    "agents": {a: {"status": "hazırlanıyor", "stat": "", "busy": False, "time": 0} for a in AGENTS},
}


def agent(name, status, stat=None, busy=False):
    a = state["agents"][name]
    a["status"], a["busy"], a["time"] = status, busy, now_ms()
    if stat is not None:
        a["stat"] = stat


def save_wallet():
    with lock:
        wallet["feed"] = wallet["feed"][-200:]
        save_json(WALLET_FILE, wallet)


# ===================================================== Yahoo
def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            state["backoff"] = time.time() + 30
            raise RuntimeError("Yahoo yavaşla dedi, 30 sn bekleniyor")
        raise


def fetch_chart(sym, rng="1d"):
    last = None
    for host in ("query1", "query2"):
        try:
            raw = http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1m&range={rng}")
            res = json.loads(raw)["chart"]["result"][0]
            meta = res["meta"]
            q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
            d = {"ts": res.get("timestamp") or [], "c": q.get("close") or [], "h": q.get("high") or [],
                 "l": q.get("low") or [], "v": q.get("volume") or []}
            d["price"] = float(meta["regularMarketPrice"])
            d["prev"] = float(meta.get("chartPreviousClose") or meta.get("previousClose") or d["price"])
            reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
            d["open"] = bool(reg) and reg.get("start", 0) <= time.time() <= reg.get("end", 0)
            return d
        except RuntimeError:
            raise
        except Exception as e:
            last = e
    raise RuntimeError(f"{sym}: veri alınamadı ({type(last).__name__})")


def wl():
    return [s.upper() for s in cfg["watchlist"]] or DEFAULTS["watchlist"]


# ===================================================== 1 GÖZCÜ
def gozcu():
    cur = 0
    while True:
        try:
            if time.time() < state["backoff"]:
                agent("Gözcü", "Yahoo yavaşla dedi, bekliyorum"); time.sleep(3); continue
            syms = wl()
            batch = [syms[(cur + i) % len(syms)] for i in range(min(8, len(syms)))]
            cur += len(batch)
            held = list(wallet["positions"])
            jobs = [(s, POOL.submit(fetch_chart, s)) for s in dict.fromkeys(batch + held)]
            ok = 0
            for sym, f in jobs:
                try:
                    d = f.result()
                except Exception as e:
                    state["error"] = str(e); continue
                bars = A.bars_from_chart(d)
                if len(bars) < 40:
                    # piyasa kapalı / yeni açıldı: son tam seansın mumlarıyla devam et
                    h = history(sym)
                    if h:
                        last = h[-1]["day"]
                        bars = [b for b in h if b["day"] == last] + bars
                wm = A.watch_metrics(bars, d["price"])
                with lock:
                    if state["market_open"] is False and d["open"]:
                        feed("Gözcü", "info", "Borsa açıldı 🔔", None)
                    state["market_open"] = d["open"]
                    state["bars"][sym] = bars
                    state["watch"][sym] = {"symbol": sym, "price": d["price"],
                                           "change": (d["price"] / d["prev"] - 1) * 100 if d["prev"] else 0,
                                           "m": wm, "time": now_ms()}
                ok += 1
            if ok:
                state["error"] = None
            movers = sorted(state["watch"].values(), key=lambda w: (w["m"] or {}).get("active", 0), reverse=True)[:3]
            agent("Gözcü", f"{len(state['watch'])} hisse izleniyor · en hareketli: " +
                  ", ".join(f"{w['symbol']} %{w['m']['ret5']:+.2f}" for w in movers if w["m"]), f"{len(state['watch'])}/{len(syms)}")
        except Exception as e:
            state["error"] = f"Gözcü: {e}"
        time.sleep(2)


# ===================================================== 2 KÂHİN + 3 SIRALAYICI
def history(sym):
    today = A.et_now().date()
    h = state["hist"].get(sym)
    if not h or h[0] != today:
        try:
            past = [b for b in A.bars_from_chart(fetch_chart(sym, "5d")) if b["day"] != today]
        except Exception:
            past = h[1] if h else []
        state["hist"][sym] = (today, past)
    return state["hist"][sym][1]


def kahin_run(sym):
    w = state["watch"].get(sym)
    bars_today = state["bars"].get(sym) or []
    if not w or not w["m"]:
        return None
    hist = history(sym)
    model = A.build_model(hist + bars_today)
    if not model:
        return None
    price = w["price"]
    closes = [b["c"] for b in bars_today[-(A.STATE_LB + 1):]] + [price]
    recent = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1]]
    rr = [math.log(bars_today[i]["c"] / bars_today[i - 1]["c"]) for i in range(max(1, len(bars_today) - 30), len(bars_today))]
    vol_scale = 1.0
    if len(rr) >= 15:
        sd = math.sqrt(sum(r * r for r in rr) / len(rr))
        vol_scale = max(0.6, min(2.0, sd / model["sd"])) if model["sd"] else 1.0
    stop, target = A.plan_trade(price, w["m"]["atr"], float(cfg["stopAtr"]), float(cfg["rMult"]))
    sim = A.simulate(model, recent, price, stop, target, int(cfg["horizon"]), int(cfg["sims"]), vol_scale)
    buckets = A.scenario_buckets(sim.pop("finals"), price)
    trust = current_trust()
    p_adj = sim["p_target"] * (trust or 1.0)
    cost = 2 * float(cfg["spread"])
    ev = sim["exp_ret"] - cost
    news = news_for(sym)
    reasons = []
    if p_adj < float(cfg["minProb"]):
        reasons.append("olasılık düşük")
    if ev < float(cfg["minEV"]):
        reasons.append("beklenen getiri düşük")
    if sim["p_target"] <= sim["p_stop"]:
        reasons.append("stop ihtimali daha yüksek")
    if news <= -2:
        reasons.append("olumsuz haber")
    return {"symbol": sym, "price": price, "stop": stop, "target": target, **sim, "ev": ev, "p_adj": p_adj,
            "buckets": buckets, "model_days": model["days"], "vol_scale": vol_scale, "news": news,
            "candidate": not reasons, "reasons": reasons, "time": now_ms(),
            "score": ev * (0.5 + p_adj)}


def kahin():
    while True:
        try:
            syms = list(state["watch"])
            if not syms:
                agent("Kâhin", "Gözcü'den veri bekliyorum"); time.sleep(2); continue
            # öncelik: hiç bakılmamış ya da en eski + hareketliler
            def prio(s):
                o = state["oracle"].get(s)
                age = (now_ms() - o["time"]) / 1000 if o else 9999
                act = (state["watch"][s]["m"] or {}).get("active", 0)
                return age + act * 60
            sym = max(syms, key=prio)
            agent("Kâhin", f"{sym} için {int(cfg['sims']):,} senaryo hesaplanıyor…".replace(",", "."), busy=True)
            t0 = time.time()
            res = kahin_run(sym)
            if res:
                with lock:
                    state["oracle"][sym] = res
                top = res["buckets"][0]
                agent("Kâhin", f"{sym}: en olası senaryo \"{top['name']}\" (%{top['p'] * 100:.0f}) · "
                      f"hedef %{res['p_target'] * 100:.0f} / stop %{res['p_stop'] * 100:.0f} · {(time.time() - t0) * 1000:.0f} ms",
                      f"{len(state['oracle'])} hisse")
                ranked = ranking()
                c = [r for r in ranked if r["candidate"]]
                agent("Sıralayıcı", (f"1. {c[0]['symbol']} (getiri %{c[0]['ev']:+.2f}, hedef %{c[0]['p_adj'] * 100:.0f})"
                                     if c else "şu an eşiği geçen fırsat yok") + f" · {len(ranked)} hisse sıralandı",
                      f"{len(c)} aday")
            else:
                agent("Kâhin", f"{sym}: yeterli geçmiş veri yok, atlandı")
                with lock:
                    state["oracle"].pop(sym, None)
                time.sleep(0.5)
        except Exception as e:
            state["error"] = f"Kâhin: {e}"
            time.sleep(2)
        time.sleep(0.2)


def ranking():
    fresh = now_ms() - 5 * 60000
    rows = [o for o in state["oracle"].values() if o["time"] >= fresh]
    return sorted(rows, key=lambda r: (r["candidate"], r["score"]), reverse=True)


# ===================================================== 7 HABERCİ
def news_for(sym, window_min=60):
    best, worst = 0, 0
    cut = now_ms() - window_min * 60000
    for n in state["news"]:
        if n["symbol"] == sym and n["time"] >= cut:
            best, worst = max(best, n["score"]), min(worst, n["score"])
    return worst if worst <= -2 else best


def haberci():
    cur = 0
    first = set()
    while True:
        try:
            syms = wl()
            batch = [syms[(cur + i) % len(syms)] for i in range(2)]
            cur += 2
            new = []
            for sym in batch:
                try:
                    raw = http_get(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={urllib.parse.quote(sym)}&region=US&lang=en-US")
                except Exception:
                    continue
                for it in ET.fromstring(raw).iter("item"):
                    title = (it.findtext("title") or "").strip()
                    gid = (it.findtext("guid") or it.findtext("link") or title).strip()
                    if not title or gid in state["seen"]:
                        continue
                    state["seen"].add(gid)
                    try:
                        dt = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
                        t = int(dt.timestamp() * 1000)
                    except Exception:
                        t = now_ms()
                    new.append({"id": gid, "symbol": sym, "headline": title, "link": (it.findtext("link") or "").strip(),
                                "time": t, "score": A.news_score(title + " " + (it.findtext("description") or ""))})
                first.add(sym)
            if new:
                with lock:
                    state["news"] = sorted(new + state["news"], key=lambda n: n["time"], reverse=True)[:150]
                strong = [n for n in new if abs(n["score"]) >= 2 and now_ms() - n["time"] < 3600000]
                if strong:
                    n = strong[0]
                    agent("Haberci", f"{n['symbol']}: {'olumlu' if n['score'] > 0 else 'olumsuz'} haber ({n['score']:+d}) · {n['headline'][:70]}",
                          f"{len(state['news'])} haber")
                else:
                    agent("Haberci", f"{', '.join(batch)} tarandı · {len(new)} yeni başlık", f"{len(state['news'])} haber")
            else:
                agent("Haberci", f"{', '.join(batch)} tarandı · yeni haber yok", f"{len(state['news'])} haber")
        except Exception as e:
            state["error"] = f"Haberci: {e}"
        time.sleep(4)


# ===================================================== 4 TÜCCAR + 5 ELEŞTİRMEN
def feed(who, kind, text, extra):
    with lock:
        wallet["feed"].append({"id": now_ms() + len(wallet["feed"]), "who": who, "kind": kind, "text": text,
                               "time": now_ms(), **(extra or {})})


def equity_now():
    eq, gross = wallet["cash"], 0.0
    for sym, p in wallet["positions"].items():
        px = (state["watch"].get(sym) or {}).get("price", p["entry"])
        eq += p["qty"] * px
        gross += p["qty"] * px
    return eq, gross


def today_trades():
    d = A.et_now().date()
    return [t for t in wallet["trades"] if A.et_of_ts(t["sellTime"] / 1000).date() == d]


def can_enter(now_et):
    m = A.minutes(now_et)
    if m < A.hhmm(cfg["noEntriesBefore"], 585):
        return f"giriş saati {cfg['noEntriesBefore']} (New York)"
    if m > A.hhmm(cfg["noEntriesAfter"], 930):
        return "giriş saati geçti"
    eq, _ = equity_now()
    lost = -sum(t["pnl"] for t in today_trades())
    if float(cfg["maxDailyLossPct"]) > 0 and lost >= float(cfg["startCash"]) * float(cfg["maxDailyLossPct"]) / 100:
        return "günlük zarar limiti doldu"
    if len(wallet["positions"]) >= int(cfg["maxPos"]):
        return "pozisyon sayısı dolu"
    return None


def buy(o):
    sym, price = o["symbol"], o["price"]
    eq, gross = equity_now()
    lev = float(cfg["leverage"])
    free = max(0.0, eq * lev - gross)
    qty = A.size(eq, free, price, o["stop"], float(cfg["riskPct"]), lev)
    if qty * price < 50:
        state["risk_note"] = f"{sym}: alım gücü yetmiyor"
        return
    fill = price * (1 + float(cfg["spread"]) / 100)
    rec = [t for t in wallet["trades"] if t["symbol"] == sym][-5:]
    crit = A.critique(sym, o, (state["watch"].get(sym) or {}).get("m"), o["news"], current_trust(),
                      A.minutes(A.et_now()), lev, rec)
    with lock:
        wallet["cash"] -= qty * fill
        wallet["positions"][sym] = {"qty": qty, "entry": fill, "stop": o["stop"], "target": o["target"],
                                    "opened": now_ms(), "horizon": int(cfg["horizon"]), "p_target": o["p_target"],
                                    "p_stop": o["p_stop"], "p_adj": o["p_adj"], "exp_ret": o["ev"],
                                    "scenario": o["buckets"][0]["name"], "critique": crit, "lev": lev}
    feed("Tüccar", "buy", f"ALDI {sym} · {qty:.2f} adet @ ${fill:.2f} · stop ${o['stop']:.2f} · hedef ${o['target']:.2f}",
         {"symbol": sym, "p_target": o["p_target"], "p_stop": o["p_stop"], "ev": o["ev"], "critique": crit})
    agent("Tüccar", f"{sym} aldı: ${qty * fill:,.0f} · hedef %{o['p_adj'] * 100:.0f} ihtimal", f"{len(wallet['positions'])} açık")
    agent("Eleştirmen", f"{sym}: {crit['verdict']} · {len(crit['pro'])} lehine, {len(crit['con'])} aleyhine")
    save_wallet()


def sell(sym, reason, price):
    p = wallet["positions"].get(sym)
    if not p:
        return
    ex = price * (1 - float(cfg["spread"]) / 100)
    pnl = (ex - p["entry"]) * p["qty"]
    tr = {"symbol": sym, "buyTime": p["opened"], "sellTime": now_ms(), "entry": p["entry"], "exit": ex, "qty": p["qty"],
          "pnl": pnl, "pnlPct": (ex - p["entry"]) / p["entry"] * 100, "reason": reason, "p_target": p["p_target"],
          "p_stop": p["p_stop"], "p_adj": p.get("p_adj", p["p_target"]), "exp_ret": p["exp_ret"],
          "scenario": p.get("scenario", ""), "verdict": p["critique"]["verdict"], "lev": p.get("lev", 1)}
    tr["judge"] = A.judge(tr)
    with lock:
        wallet["cash"] += p["qty"] * ex
        del wallet["positions"][sym]
        wallet["trades"].append(tr)
        state["cooldown"][sym] = time.time() + float(cfg["cooldownMin"]) * 60
    # Eleştirmen satış yorumu
    if reason == "HEDEF":
        c = "Hedefe ulaştı. Kâhin'in en güçlü senaryosu gerçekleşti."
    elif reason == "STOP":
        c = "Stop çalıştı. Kâhin'in aleyhine senaryosu gerçekleşti, zarar planlanan seviyede kesildi."
    elif reason == "SÜRE":
        c = f"Kâhin'in {p['horizon']} dakikalık ufku doldu, ne hedef ne stop. Sonuç rastlantısal sayılır."
    elif reason == "TASFİYE":
        c = "Kaldıraçlı zarar sınırı aşıldı, sistem pozisyonu zorla kapattı."
    else:
        c = "Gün sonu: gece pozisyon taşınmaz."
    feed("Tüccar", "sell", f"SATTI {sym} · {reason} · ${pnl:+.2f} (%{tr['pnlPct']:+.2f})",
         {"symbol": sym, "pnl": pnl, "comment": c, "judge": tr["judge"]})
    agent("Tüccar", f"{sym} sattı: {reason} ${pnl:+.2f}", f"{len(wallet['positions'])} açık")
    agent("Eleştirmen", f"{sym} satışı: {c}")
    lost = -sum(t["pnl"] for t in today_trades())
    lim = float(cfg["startCash"]) * float(cfg["maxDailyLossPct"]) / 100
    if lim > 0 and lost >= lim:
        feed("Tüccar", "info", f"Günlük zarar limiti doldu (−${lost:.0f}). Bugün yeni alım yok.", None)
    save_wallet()


def manage():
    now_et = A.et_now()
    flat = A.minutes(now_et) >= A.hhmm(cfg["flatBy"], 955)
    eq, gross = equity_now()
    if gross > 0 and float(cfg["leverage"]) > 1 and eq < 0.30 * gross:
        for sym in list(wallet["positions"]):
            sell(sym, "TASFİYE", state["watch"].get(sym, {}).get("price", wallet["positions"][sym]["entry"]))
        return
    for sym, p in list(wallet["positions"].items()):
        w = state["watch"].get(sym)
        if not w or now_ms() - w["time"] > 60000:
            continue
        px = w["price"]
        if px <= p["stop"]:
            sell(sym, "STOP", px)
        elif px >= p["target"]:
            sell(sym, "HEDEF", px)
        elif flat:
            sell(sym, "GÜN SONU", px)
        elif now_ms() - p["opened"] >= p["horizon"] * 60000:
            sell(sym, "SÜRE", px)


def tuccar():
    while True:
        try:
            if not state["running"]:
                agent("Tüccar", "durduruldu · Başlat'a basınca işlem yapar", f"{len(wallet['positions'])} açık")
            elif not state["market_open"]:
                agent("Tüccar", f"piyasa kapalı · açılışa {A.next_open_text(A.et_now())}", f"{len(wallet['positions'])} açık")
            else:
                manage()
                block = can_enter(A.et_now())
                if block:
                    agent("Tüccar", f"yeni alım yok: {block}", f"{len(wallet['positions'])} açık")
                else:
                    fresh = now_ms() - 60000
                    for o in ranking():
                        if not o["candidate"] or o["time"] < fresh:
                            continue
                        s = o["symbol"]
                        if s in wallet["positions"] or state["cooldown"].get(s, 0) > time.time():
                            continue
                        w = state["watch"].get(s)
                        if not w or abs(w["price"] / o["price"] - 1) > 0.003:
                            continue          # fiyat kaçtı, Kâhin'in hesabı eskidi
                        buy(o)
                        break
                    else:
                        agent("Tüccar", "eşiği geçen taze fırsat bekleniyor", f"{len(wallet['positions'])} açık")
        except Exception as e:
            state["error"] = f"Tüccar: {e}"
            traceback.print_exc()
        time.sleep(1)


# ===================================================== 6 DENETÇİ
# ===================================================== 6b DENETÇİ · GECE PROVASI
replay = load_json(REPLAY_FILE, None) or {}


def current_trust():
    """Canlıda 15+ işlem varsa onun güveni, yoksa gece provasının güveni."""
    t = state["calib"].get("trust")
    if t:
        return t
    return (replay.get("summary") or {}).get("trust")


def run_replay(force=False):
    today = str(A.et_now().date())
    if replay.get("busy") or (not force and replay.get("date") == today):
        return
    replay["busy"] = True
    try:
        samples, syms = [], wl()
        for i, sym in enumerate(syms):
            agent("Denetçi", f"Gece provası: {sym} geçmiş günlerde tekrar oynatılıyor ({i + 1}/{len(syms)})", busy=True)
            try:
                bars = history(sym)
                for x in A.replay_symbol(bars, cfg):
                    x["symbol"] = sym
                    samples.append(x)
            except Exception as e:
                print(f"  ! prova {sym}: {e}")
        summ = A.replay_summary(samples, cfg)
        replay.clear()
        replay.update({"date": today, "time": now_ms(), "summary": summ, "symbols": len(syms),
                       "settings": {k: cfg[k] for k in ("minProb", "minEV", "horizon", "stopAtr", "rMult", "spread")}})
        save_json(REPLAY_FILE, replay)
        feed("Denetçi", "audit", f"Gece provası bitti: {summ['all']['n']} geçmiş tahmin denetlendi. {summ['verdict']}", None)
        save_wallet()
    finally:
        replay["busy"] = False


def denetci():
    while True:
        try:
            state["calib"] = A.calibration(wallet["trades"])
            c = state["calib"]
            # satıştan 15 dk sonra fiyata bak: erken mi çıktık, doğru mu?
            for t in wallet["trades"][-60:]:
                if t.get("after") is not None or now_ms() - t["sellTime"] < 15 * 60000:
                    continue
                if now_ms() - t["sellTime"] > 6 * 3600000:
                    t["after"] = "yok"; continue
                w = state["watch"].get(t["symbol"])
                if not w:
                    continue
                move = (w["price"] / t["exit"] - 1) * 100
                if t["reason"] == "STOP":
                    note = "stop doğruydu, düşüş sürdü" if move < 0 else f"stop sonrası %{move:+.2f} döndü, stop dar kalmış olabilir"
                elif t["reason"] in ("HEDEF", "SÜRE", "GÜN SONU"):
                    note = f"satıştan sonra %{move:+.2f} daha gitti, erken çıkıldı" if move > 0.5 else "çıkış zamanı iyiydi"
                else:
                    note = f"sonrasında %{move:+.2f}"
                t["after"] = note
                feed("Denetçi", "audit", f"{t['symbol']} · {t['judge']} · 15 dk sonra: {note}", {"symbol": t["symbol"]})
                save_wallet()
            if not state["market_open"] and state["market_open"] is not None and not replay.get("busy"):
                run_replay()
            if c["n"]:
                msg = (f"{c['n']} işlem denetlendi · Kâhin ortalama %{c['pred'] * 100:.0f} dedi, gerçekleşen %{c['actual'] * 100:.0f}"
                       + (f" · güven ×{c['trust']:.2f}" if c["trust"] else " · güven katsayısı için 15 işlem gerekiyor"))
            else:
                rs = (replay.get("summary") or {})
                msg = (f"canlı işlem yok · gece provası: {rs['all']['n']} tahmin, Kâhin %{rs['all']['pred'] * 100:.0f} dedi, "
                       f"gerçekleşen %{rs['all']['actual'] * 100:.0f}" if rs.get("all", {}).get("n") else "henüz kapanmış işlem yok, ilk karar bekleniyor")
            agent("Denetçi", msg, f"{c['n']} işlem")
        except Exception as e:
            state["error"] = f"Denetçi: {e}"
        time.sleep(5)



# ===================================================== SENİN HESABIN · elle BUY / SELL (aracı kurum gibi)
MANUAL_START = 100000.0
manual = load_json(MANUAL_FILE, None) or {"cash": MANUAL_START, "positions": {}, "orders": [], "trades": []}
mlock = threading.RLock()


def save_manual():
    with mlock:
        manual["orders"] = manual["orders"][-300:]
        save_json(MANUAL_FILE, manual)


def quote(sym):
    """Canlı fiyat + alış/satış fiyatı + bugünkü (ya da son seansın) dakikalık grafiği."""
    sym = sym.upper().strip()
    d = fetch_chart(sym)
    bars = A.bars_from_chart(d)
    session = "bugün"
    if len(bars) < 2:
        try:
            past = [b for b in A.bars_from_chart(fetch_chart(sym, "5d")) if b["day"] != A.et_now().date()]
            if past:
                last = past[-1]["day"]
                bars = [b for b in past if b["day"] == last]
                session = f"son seans ({last.strftime('%d.%m')})"
        except Exception:
            pass
    px = d["price"]
    sp = float(cfg["spread"]) / 100
    with lock:
        state["watch"].setdefault(sym, {"symbol": sym, "price": px, "change": 0, "m": None, "time": now_ms()})
        state["watch"][sym].update(price=px, time=now_ms())
    return {"symbol": sym, "price": px, "bid": round(px * (1 - sp), 2), "ask": round(px * (1 + sp), 2),
            "prev": d["prev"], "change": (px / d["prev"] - 1) * 100 if d["prev"] else 0, "open": d["open"],
            "session": session, "bars": [{"m": b["m"], "c": b["c"]} for b in bars][-400:],
            "high": max((b["h"] for b in bars), default=px), "low": min((b["l"] for b in bars), default=px)}


def manual_equity():
    eq, gross = manual["cash"], 0.0
    for sym, p in manual["positions"].items():
        px = (state["watch"].get(sym) or {}).get("price", p["avg"])
        eq += p["qty"] * px          # açığa satışta qty eksidir
        gross += abs(p["qty"]) * px
    return eq, gross


def manual_order(sym, side, qty, sl=None, tp=None, reason="ELLE"):
    """Piyasa emri. BUY alış fiyatından (ask), SELL satış fiyatından (bid) dolar.
    Pozisyon yokken SELL = açığa satış. Ters yönde emir pozisyonu azaltır / kapatır / çevirir."""
    sym = sym.upper().strip()
    qty = float(qty)
    if qty <= 0:
        raise ValueError("Adet sıfırdan büyük olmalı")
    q = quote(sym)
    fill = q["ask"] if side == "buy" else q["bid"]
    signed = qty if side == "buy" else -qty
    with mlock:
        eq, gross = manual_equity()
        p = manual["positions"].get(sym)
        cur = p["qty"] if p else 0.0
        new = cur + signed
        add = max(0.0, abs(new) - abs(cur)) if (cur == 0 or (cur > 0) == (new > 0)) else abs(new)
        if add * fill > max(0.0, eq - gross) + 1e-6 and add > 0:
            raise ValueError(f"Alım gücü yetmiyor (gereken ${add * fill:,.0f}, kullanılabilir ${max(0, eq - gross):,.0f})")
        realized = 0.0
        if p and (cur > 0) != (signed > 0):                      # kapatma kısmı
            closed = min(abs(cur), abs(signed))
            realized = (fill - p["avg"]) * closed * (1 if cur > 0 else -1)
            manual["trades"].append({"symbol": sym, "side": "long" if cur > 0 else "short", "qty": closed,
                                     "entry": p["avg"], "exit": fill, "pnl": realized,
                                     "pnlPct": (fill / p["avg"] - 1) * 100 * (1 if cur > 0 else -1),
                                     "openTime": p["opened"], "closeTime": now_ms(), "reason": reason})
        manual["cash"] -= signed * fill
        if abs(new) < 1e-9:
            manual["positions"].pop(sym, None)
        elif p and (cur > 0) == (new > 0) and abs(new) <= abs(cur):   # sadece azaldı
            p["qty"] = new
        elif p and (cur > 0) == (new > 0):                            # ekleme: ortalama maliyet
            p["avg"] = (p["avg"] * abs(cur) + fill * abs(signed)) / abs(new)
            p["qty"] = new
        else:                                                          # yeni ya da yön değişti
            manual["positions"][sym] = {"qty": new, "avg": fill, "opened": now_ms(), "sl": None, "tp": None}
        pos = manual["positions"].get(sym)
        if pos is not None:
            if sl is not None:
                pos["sl"] = float(sl) if sl else None
            if tp is not None:
                pos["tp"] = float(tp) if tp else None
        o = {"id": now_ms(), "time": now_ms(), "symbol": sym, "side": side, "qty": qty, "fill": fill,
             "value": qty * fill, "realized": realized, "reason": reason, "marketOpen": q["open"]}
        manual["orders"].append(o)
    save_manual()
    return o


def manual_watch():
    """Stop / hedef emirleri: fiyat değince otomatik kapatır (gerçek kurumlardaki gibi)."""
    while True:
        try:
            for sym, p in list(manual["positions"].items()):
                try:
                    px = quote(sym)["price"] if sym not in state["watch"] or now_ms() - state["watch"][sym]["time"] > 5000 \
                        else state["watch"][sym]["price"]
                except Exception:
                    continue
                long = p["qty"] > 0
                hit = None
                if p.get("sl") and ((long and px <= p["sl"]) or (not long and px >= p["sl"])):
                    hit = "STOP"
                elif p.get("tp") and ((long and px >= p["tp"]) or (not long and px <= p["tp"])):
                    hit = "HEDEF"
                if hit and state["market_open"]:
                    manual_order(sym, "sell" if long else "buy", abs(p["qty"]), reason=hit)
        except Exception as e:
            print("  ! hesabım:", e)
        time.sleep(3)


def manual_snapshot():
    with mlock:
        eq, gross = manual_equity()
        pos = []
        for sym, p in manual["positions"].items():
            px = (state["watch"].get(sym) or {}).get("price", p["avg"])
            pos.append({"symbol": sym, "qty": p["qty"], "avg": p["avg"], "price": px, "sl": p.get("sl"), "tp": p.get("tp"),
                        "value": abs(p["qty"]) * px, "pl": (px - p["avg"]) * p["qty"],
                        "plpc": (px / p["avg"] - 1) * 100 * (1 if p["qty"] > 0 else -1), "opened": p["opened"]})
        d = A.et_now().date()
        today = [t for t in manual["trades"] if A.et_of_ts(t["closeTime"] / 1000).date() == d]
        return {"equity": eq, "cash": manual["cash"], "gross": gross, "buyingPower": max(0.0, eq - gross),
                "positions": pos, "orders": manual["orders"][-60:], "trades": manual["trades"][-200:],
                "realizedToday": sum(t["pnl"] for t in today), "start": MANUAL_START,
                "total": eq - MANUAL_START}

# ===================================================== ekran
def snapshot():
    with lock:
        eq, gross = equity_now()
        pos = []
        for sym, p in wallet["positions"].items():
            px = (state["watch"].get(sym) or {}).get("price", p["entry"])
            pos.append({**{k: v for k, v in p.items()}, "symbol": sym, "price": px,
                        "pl": (px * (1 - float(cfg["spread"]) / 100) - p["entry"]) * p["qty"],
                        "plpc": (px / p["entry"] - 1) * 100})
        ranked = [{k: v for k, v in r.items() if k != "buckets"} | {"top": r["buckets"][0]} for r in ranking()[:30]]
        tt = today_trades()
        now_et = A.et_now()
        return {
            "running": state["running"], "market_open": state["market_open"], "error": state["error"],
            "ny": now_et.strftime("%H:%M"), "nextOpen": A.next_open_text(now_et),
            "agents": state["agents"], "equity": eq, "cash": wallet["cash"], "gross": gross,
            "positions": pos, "trades": wallet["trades"][-300:], "feed": wallet["feed"][-80:],
            "ranking": ranked, "news": state["news"][:40], "calib": state["calib"], "trust": current_trust(),
            "replay": {k: v for k, v in replay.items() if k != "busy"} | {"busy": bool(replay.get("busy"))},
            "tape": [{"symbol": w["symbol"], "price": w["price"], "change": w["change"]} for w in state["watch"].values()],
            "today": {"n": len(tt), "pnl": sum(t["pnl"] for t in tt)}, "riskNote": state["risk_note"],
            "settings": {k: cfg[k] for k in DEFAULTS},
        }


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
            elif u.path == "/api/state":
                self.send_json(snapshot())
            elif u.path == "/api/replay":
                threading.Thread(target=run_replay, args=(True,), daemon=True).start()
                self.send_json({"ok": True})
            elif u.path == "/api/quote":
                self.send_json(quote(q.get("sym", [""])[0]))
            elif u.path == "/api/hesabim":
                self.send_json(manual_snapshot())
            elif u.path == "/api/oracle":
                o = state["oracle"].get(q.get("sym", [""])[0].upper())
                self.send_json(o or {"error": "Kâhin bu hisseye henüz bakmadı"})
            else:
                self.send_json({"error": "yok"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        if self.path == "/api/settings":
            for k in NUM_KEYS:
                if k in body:
                    try:
                        lo, hi = LIMITS[k]
                        cfg[k] = max(lo, min(hi, float(body[k])))
                    except (TypeError, ValueError):
                        pass
            for k in STR_KEYS:
                if k in body and A.hhmm(body[k], None) is not None:
                    cfg[k] = str(body[k]).strip()
            if "watchlist" in body:
                v = body["watchlist"]
                v = v.replace(",", " ").split() if isinstance(v, str) else v
                cfg["watchlist"] = [x.strip().upper() for x in v if x.strip()][:80] or DEFAULTS["watchlist"]
            save_json(CONFIG_FILE, cfg)
            feed("Sistem", "info", "Ayarlar güncellendi", None)
            self.send_json({"ok": True})
        elif self.path == "/api/order":
            try:
                o = manual_order(body.get("symbol", ""), "buy" if body.get("side") == "buy" else "sell",
                                 body.get("qty", 0), body.get("sl"), body.get("tp"))
                self.send_json({"ok": True, "order": o})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, 400)
        elif self.path == "/api/close":
            sym = str(body.get("symbol", "")).upper()
            p = manual["positions"].get(sym)
            if not p:
                self.send_json({"ok": False, "error": "Pozisyon yok"}, 400)
                return
            try:
                o = manual_order(sym, "sell" if p["qty"] > 0 else "buy", abs(p["qty"]), reason="KAPAT")
                self.send_json({"ok": True, "order": o})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, 400)
        elif self.path == "/api/hesabim/reset":
            with mlock:
                manual.clear()
                manual.update({"cash": MANUAL_START, "positions": {}, "orders": [], "trades": []})
            save_manual()
            self.send_json({"ok": True})
        elif self.path == "/api/start":
            state["running"] = True
            feed("Sistem", "info", "Sistem başlatıldı", None)
            self.send_json({"ok": True})
        elif self.path == "/api/stop":
            state["running"] = False
            if body.get("sell_all"):
                for sym in list(wallet["positions"]):
                    sell(sym, "ELLE", (state["watch"].get(sym) or {}).get("price", wallet["positions"][sym]["entry"]))
            feed("Sistem", "info", "Sistem durduruldu", None)
            self.send_json({"ok": True})
        elif self.path == "/api/reset":
            state["running"] = False
            with lock:
                wallet.clear()
                wallet.update({"cash": float(cfg["startCash"]), "positions": {}, "trades": [], "feed": []})
            state["calib"] = A.calibration([])
            save_wallet()
            self.send_json({"ok": True})
        else:
            self.send_json({"error": "yok"}, 404)


def open_ui(url):
    if os.name == "nt":
        try:
            subprocess.Popen(["cmd", "/c", "start", "", "msedge", url], creationflags=0x08000000)
            return
        except Exception:
            pass
    webbrowser.open(url)


def start_agents():
    for fn in (gozcu, kahin, haberci, tuccar, denetci, manual_watch):
        threading.Thread(target=fn, daemon=True).start()
    agent("Sıralayıcı", "Kâhin'in sonuçlarını bekliyorum")
    agent("Eleştirmen", "ilk kararı bekliyorum")


def main():
    print("=" * 60)
    print("  HİSSE · 7 ajanlı borsa sistemi · SAHTE PARA")
    print(f"  Ekran: http://127.0.0.1:{PORT}   ·   Kapatmak için Ctrl+C")
    print("=" * 60)
    start_agents()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print("\n  Program zaten açık görünüyor, ekranı açıyorum.")
        open_ui(f"http://127.0.0.1:{PORT}")
        time.sleep(3)
        return
    threading.Timer(1.0, lambda: open_ui(f"http://127.0.0.1:{PORT}")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    save_wallet()
    print("Görüşürüz patron!")


if __name__ == "__main__":
    main()
