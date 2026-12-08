# -*- coding: utf-8 -*-
"""
HİSSE BOTU - gerçek haber + gerçek fiyat, SAHTE para
Çalıştır:  python bot.py   (ya da baslat.bat'a çift tıkla)
Ekran otomatik açılır: http://127.0.0.1:8765

- Haberler: Yahoo Finance RSS (hesap / anahtar gerekmez)
- Fiyatlar: Yahoo Finance (ABD hisseleri)
- Alım satım: bilgisayarındaki sahte cüzdanda (wallet.json). Hiçbir aracı kuruma bağlanmaz,
  gerçek para ile işlem yapması mümkün değil.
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
NEWS_PER_LOOP = 10         # her turda aynı anda kaç hissenin haberine bakılsın
QUOTES_PER_LOOP = 6        # her turda kaç hissenin fiyatı yenilensin (bant için)
WORKERS = 10               # aynı anda kaç bağlantı açılsın
MAX_NEWS_AGE_MIN = 30      # bundan eski haberle alım yapma

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.json")
WALLET_FILE = os.path.join(HERE, "wallet.json")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

DEFAULTS = {
    "threshold": 2, "amount": 1000, "tp": 0.5, "sl": 0.3, "maxPos": 10, "maxHoldMin": 10,
    "spread": 0.05, "startCash": 100000,
    "watchlist": ["AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META", "GOOGL", "AMD", "NFLX", "PLTR",
                  "AVGO", "INTC", "COIN", "UBER", "DIS", "BA", "JPM", "NKE", "SHOP", "SMCI",
                  "MU", "ARM", "TSM", "QCOM", "ORCL", "CRM", "ADBE", "PYPL", "SQ", "HOOD",
                  "MSTR", "RIVN", "LCID", "NIO", "F", "GM", "SNAP", "PINS", "RBLX", "ABNB",
                  "WMT", "COST", "TGT", "SBUX", "MCD", "PFE", "LLY", "NVO", "XOM", "BAC"],
}

# Başlıkta başka bir şirket geçiyorsa haberi doğru hisseye bağlamak için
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

# Haber puanlama sözlüğü (index.html ile aynı)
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
    # ek kelimeler
    "gains": 1, "rises": 1, "climbs": 1, "rebound": 1, "boost": 1, "boosts": 1, "upbeat": 1, "optimistic": 1,
    "price target raised": 2, "raises price target": 2, "top pick": 2, "buy rating": 2, "strong buy": 2,
    "exceeds": 2, "better-than-expected": 2, "blowout": 2, "all-time high": 2, "new high": 1, "skyrocket": 2,
    "rockets": 2, "spikes": 1, "pops": 1, "accelerat": 1, "launches": 1, "unveils": 1, "acquire": 1,
    "acquisition": 1, "dividend": 1, "milestone": 1, "demand": 1, "expansion": 1, "beat": 1,
    "sinks": -2, "tumbles": -2, "slides": -1, "slumps": -2, "crash": -2, "worse-than-expected": -2,
    "price target cut": -2, "cuts price target": -2, "sell rating": -2, "underperform": -1, "lawsuits": -2,
    "sued": -2, "subpoena": -2, "antitrust": -1, "fine": -1, "fined": -2, "resigns": -1, "outage": -1,
    "disappoint": -2, "concern": -1, "risk": -1, "tariff": -1, "selloff": -2, "lowers guidance": -2,
}


def score_headline(text, summary=""):
    s = " " + text.lower() + " "
    sc = sum(v for w, v in LEX.items() if (" " + w) in s)
    if summary:   # özet de olumlu/olumsuzsa 1 puan ekle/çıkar
        ss = " " + summary.lower() + " "
        d = sum(v for w, v in LEX.items() if (" " + w) in ss)
        sc += (d > 0) - (d < 0)
    return max(-5, min(5, sc))


def pick_symbol(feed_sym, text):
    """Haber başka bir izlenen şirketten bahsediyorsa onu seç, yoksa beslemenin hissesi."""
    t = " " + text.lower() + " "
    if any(n in t for n in NAMES.get(feed_sym, [])) or f"({feed_sym.lower()})" in t:
        return feed_sym
    for sym in cfg["watchlist"]:
        if any(n in t for n in NAMES.get(sym, [])) or f"({sym.lower()})" in t:
            return sym
    return feed_sym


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
state = {"running": False, "market_open": None, "news": [], "quotes": {}, "error": None, "scans": 0}
seen = set()        # görülen haber id'leri
primed = set()      # ilk taraması yapılmış hisseler (eski haberle işlem yapmamak için)
cursor = {"news": 0, "quote": 0}
POOL = ThreadPoolExecutor(max_workers=WORKERS)


# ---------------- Yahoo ----------------
def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def fetch_quote(sym):
    """Gerçek fiyat + günlük değişim + piyasa açık mı."""
    last_err = None
    for host in ("query1", "query2"):
        try:
            raw = http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1m&range=1d")
            meta = json.loads(raw)["chart"]["result"][0]["meta"]
            price = float(meta["regularMarketPrice"])
            prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or price)
            reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
            t = time.time()
            is_open = bool(reg) and reg.get("start", 0) <= t <= reg.get("end", 0)
            q = {"price": price, "change": (price - prev) / prev * 100 if prev else 0.0, "time": now_ms(), "open": is_open}
            with lock:
                state["quotes"][sym] = q
                state["market_open"] = is_open
            return q
        except Exception as e:
            last_err = e
    raise RuntimeError(f"{sym} fiyatı alınamadı ({last_err})")


def fetch_news(sym):
    raw = http_get(f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={urllib.parse.quote(sym)}&region=US&lang=en-US")
    root = ET.fromstring(raw)
    items = []
    for it in root.iter("item"):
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


# ---------------- Sahte cüzdan ----------------
def save_wallet():
    save_json(WALLET_FILE, wallet)


def buy(sym, item):
    if sym in wallet["positions"]:
        return
    if len(wallet["positions"]) >= int(cfg["maxPos"]):
        print(f"  Pozisyon dolu, {sym} atlandı")
        return
    amount = float(cfg["amount"])
    if wallet["cash"] < amount:
        print("  Nakit yetersiz")
        return
    q = fetch_quote(sym)
    price = q["price"] * (1 + float(cfg["spread"]) / 100)   # alırken biraz pahalıya al (gerçekçi)
    with lock:
        wallet["cash"] -= amount
        wallet["positions"][sym] = {"qty": amount / price, "entry": price, "opened": now_ms(),
                                    "news": item["headline"], "score": item["score"]}
        item["bought"] = True
        save_wallet()
    print(f"  ALIM  {sym}  ${amount:.0f} @ {price:.2f}  (puan +{item['score']})  {item['headline'][:60]}")


def sell(sym, reason, price=None):
    p = wallet["positions"].get(sym)
    if not p:
        return
    if price is None:
        price = fetch_quote(sym)["price"]
    exit_ = price * (1 - float(cfg["spread"]) / 100)        # satarken biraz ucuza sat
    pnl = (exit_ - p["entry"]) * p["qty"]
    with lock:
        wallet["cash"] += exit_ * p["qty"]
        del wallet["positions"][sym]
        wallet["trades"].append({"symbol": sym, "buyTime": p["opened"], "sellTime": now_ms(), "entry": p["entry"],
                                 "exit": exit_, "qty": p["qty"], "pnl": pnl,
                                 "pnlPct": (exit_ - p["entry"]) / p["entry"] * 100, "reason": reason, "news": p["news"]})
        save_wallet()
    print(f"  SATIŞ {sym}  {reason}  ${pnl:.2f}")


def manage_positions():
    syms = list(wallet["positions"])
    quotes = {}
    for sym, f in [(s, POOL.submit(fetch_quote, s)) for s in syms]:
        try:
            quotes[sym] = f.result()
        except Exception as e:
            print("  ! " + str(e))
    for sym, q in quotes.items():
        p = wallet["positions"].get(sym)
        if not p:
            continue
        exit_ = q["price"] * (1 - float(cfg["spread"]) / 100)
        pl = (exit_ - p["entry"]) / p["entry"] * 100
        held = (now_ms() - p["opened"]) / 60000
        reason = None
        if pl >= float(cfg["tp"]):
            reason = "KÂR AL"
        elif pl <= -float(cfg["sl"]):
            reason = "ZARAR KES"
        elif held >= float(cfg["maxHoldMin"]):
            reason = "SÜRE DOLDU"
        if reason:
            sell(sym, reason, q["price"])


def step():
    wl = [s.upper() for s in cfg["watchlist"]] or DEFAULTS["watchlist"]

    # 1) fiyat bandı (paralel)
    qsyms = []
    for _ in range(min(QUOTES_PER_LOOP, len(wl))):
        qsyms.append(wl[cursor["quote"] % len(wl)])
        cursor["quote"] += 1
    for f in [POOL.submit(fetch_quote, s) for s in qsyms]:
        try:
            f.result()
        except Exception as e:
            print("  ! " + str(e))

    # 2) haberler (paralel)
    nsyms = []
    for _ in range(min(NEWS_PER_LOOP, len(wl))):
        nsyms.append(wl[cursor["news"] % len(wl)])
        cursor["news"] += 1
    results = []
    for sym, f in [(s, POOL.submit(fetch_news, s)) for s in nsyms]:
        try:
            results.append((sym, f.result()))
        except Exception as e:
            print(f"  ! {sym} haberleri alınamadı: {e}")
    fresh = []
    for sym, items in results:
        new = [i for i in items if i["id"] not in seen]
        for i in new:
            seen.add(i["id"])
        if sym not in primed:
            primed.add(sym)
            for i in new:
                i["old"] = True          # açılışta gelen eski haber, işlem yok
        fresh += new
    state["scans"] += 1
    if fresh:
        fresh.sort(key=lambda i: i["time"], reverse=True)
        with lock:
            state["news"] = sorted(fresh + state["news"], key=lambda i: i["time"], reverse=True)[:120]

    # 3) alım
    if state["running"] and state["market_open"]:
        for i in sorted(fresh, key=lambda i: i["time"]):
            if i.get("old") or i["score"] < float(cfg["threshold"]):
                continue
            if now_ms() - i["time"] > MAX_NEWS_AGE_MIN * 60000:
                continue
            try:
                buy(i["symbols"][0], i)
            except Exception as e:
                print("  ! alım hatası: " + str(e))

    # 4) pozisyon yönetimi (kâr al / zarar kes / süre) - her turda, paralel fiyatla
    if wallet["positions"]:
        if state["running"] and state["market_open"]:
            manage_positions()
        else:
            list(POOL.map(lambda s: fetch_quote(s), list(wallet["positions"])))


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
        time.sleep(LOOP_SECONDS)


def snapshot():
    with lock:
        positions = []
        equity = wallet["cash"]
        for sym, p in wallet["positions"].items():
            q = state["quotes"].get(sym)
            cur = q["price"] if q else p["entry"]
            equity += cur * p["qty"]
            positions.append({"symbol": sym, "qty": p["qty"], "entry": p["entry"], "current": cur,
                              "plpc": (cur * (1 - float(cfg["spread"]) / 100) - p["entry"]) / p["entry"] * 100,
                              "opened": p["opened"], "news": p["news"]})
        return {"running": state["running"], "market_open": state["market_open"], "error": state["error"],
                "scans": state["scans"], "news": state["news"][:60], "quotes": state["quotes"],
                "cash": wallet["cash"], "equity": equity, "positions": positions, "trades": wallet["trades"],
                "settings": {k: cfg[k] for k in DEFAULTS}}


# ---------------- Yerel sunucu ----------------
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
        else:
            self.send_json({"error": "yok"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        if self.path == "/api/settings":
            for k in ("threshold", "amount", "tp", "sl", "maxPos", "maxHoldMin", "spread", "startCash"):
                if k in body:
                    cfg[k] = float(body[k])
            if "watchlist" in body:
                wl = body["watchlist"]
                if isinstance(wl, str):
                    wl = wl.replace(",", " ").split()
                cfg["watchlist"] = [s.strip().upper() for s in wl if s.strip()][:60] or DEFAULTS["watchlist"]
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
                            sell(sym, "ELLE SATIŞ")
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
            print("> Cüzdan sıfırlandı")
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
    print("=" * 56)
    print("  HİSSE BOTU  ·  gerçek haber + gerçek fiyat · SAHTE PARA")
    print(f"  Ekran: http://127.0.0.1:{PORT}")
    print("  Kapatmak için bu pencerede Ctrl+C")
    print("=" * 56)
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
                    sell(sym, "ELLE SATIŞ")
                except Exception as e:
                    print("  ! " + str(e))
    print("Görüşürüz patron!")


if __name__ == "__main__":
    main()
