# -*- coding: utf-8 -*-
"""
HİSSE BOTU · skill motorları
Day Trader Skill (github.com/Jakeschincariol/day-trader-skill, MIT) paketindeki 11 skill'in yöntemleri,
bu bota uyacak şekilde yeniden yazıldı:

  tarayıcı (scanner)  · günlük kurulumlar: 20 gün zirve kırılımı, boğa bayrağı, 20 gün ortalamayı geri alma, RSI
  giriş (entry)       · açılış aralığı kırılımı: ilk N dakikanın tepesinin üstünde KAPANAN ilk 5 dk mum
  çıkış (exit)        · stop = aralığın ortası (kuruşa aşağı yuvarlı), hedef = 2R; dar stop reddedilir
  time machine        · son 60 günün 5 dk mumlarından 'gün kalanı'nı binlerce kez yeniden kurup oran çıkarır
  risk                · günlük zarar limiti, günlük işlem sayısı, giriş saatleri, kapanış öncesi kapatma, yasaklı hisse
  bütçe (budget)      · işlem başı en fazla kayba göre tam adet; pozisyon/emir sınırı, nakit tamponu
  haber (news)        · başlık etiketleri + SEC 8-K bildirimleri (önemli maddeler, bilanço günü)
  uyarılar (alerts)   · New York saati, borsa açılış/kapanış (ekranda bildirim + ses)
  analist (analyst)   · SEC XBRL verisinden çeyrek çeyrek gelir, marj, net kâr, EPS, yıllık değişim
  pelosi              · ABD Meclisi hisse işlem bildirimleri (PTR) listesi, izleme listesiyle eşleşme
  broker              · bu botta sahte cüzdan; gerçek kuruma bağlanmaz
"""
import datetime
import io
import json
import math
import random
import re
import zipfile
import zlib
import xml.etree.ElementTree as ET

# ======================================================== New York saati (tzdata gerekmez)
OPEN_MIN, CLOSE_MIN = 9 * 60 + 30, 16 * 60


def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    """ABD yaz saati: Mart'ın 2. pazarı 2:00 – Kasım'ın 1. pazarı 2:00."""
    y = utc.year
    start = datetime.datetime.combine(_nth_sunday(y, 3, 2), datetime.time(7, 0))   # 2:00 EST = 7:00 UTC
    end = datetime.datetime.combine(_nth_sunday(y, 11, 1), datetime.time(6, 0))    # 2:00 EDT = 6:00 UTC
    return -4 if start <= utc.replace(tzinfo=None) < end else -5


def to_eastern(utc):
    utc = utc.replace(tzinfo=None)
    return utc + datetime.timedelta(hours=eastern_offset(utc))


def et_of_ts(ts):
    return to_eastern(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))


def et_now():
    return to_eastern(datetime.datetime.now(datetime.timezone.utc))


def minutes(et):
    return et.hour * 60 + et.minute


def hhmm_to_min(s, default):
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return default


def floor_cent(x):
    return math.floor(x * 100 + 1e-9) / 100


# ======================================================== mum yardımcıları
def bars_from_chart(d):
    """Yahoo chart verisi -> [{t, et, o, h, l, c, v}] (boş mumlar atılır)."""
    out = []
    ts = d.get("ts") or []
    for i, t in enumerate(ts):
        c = d["c"][i] if i < len(d["c"]) else None
        if c is None:
            continue
        o = (d.get("o") or [None] * len(ts))[i] if i < len(d.get("o") or []) else None
        h = d["h"][i] if i < len(d["h"]) and d["h"][i] is not None else c
        l = d["l"][i] if i < len(d["l"]) and d["l"][i] is not None else c
        v = d["v"][i] if i < len(d["v"]) and d["v"][i] else 0
        out.append({"t": t, "et": et_of_ts(t), "o": o if o is not None else c, "h": h, "l": l, "c": c, "v": v})
    return out


def sessions_of(bars):
    """Mumları New York gününe göre grupla, sadece 9:30-16:00 arası."""
    days = {}
    for b in bars:
        m = minutes(b["et"])
        if OPEN_MIN <= m < CLOSE_MIN:
            days.setdefault(b["et"].date(), []).append(b)
    return [(d, days[d]) for d in sorted(days)]


def to_5m(bars):
    """1 dk mumları seans başından itibaren 5 dk mumlara topla."""
    out, cur = [], None
    for b in bars:
        m = minutes(b["et"])
        slot = (m - OPEN_MIN) // 5
        if cur is None or cur["slot"] != slot:
            if cur:
                out.append(cur)
            cur = {"slot": slot, "start": m - (m - OPEN_MIN) % 5, "o": b["o"], "h": b["h"], "l": b["l"],
                   "c": b["c"], "v": b["v"], "t": b["t"], "n": 1}
        else:
            cur["h"] = max(cur["h"], b["h"]); cur["l"] = min(cur["l"], b["l"])
            cur["c"] = b["c"]; cur["v"] += b["v"]; cur["n"] += 1
    if cur:
        out.append(cur)
    return out


# ======================================================== TARAYICI (scanner)
def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    g = [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    lo = [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    ag, al = sum(g[:n]) / n, sum(lo[:n]) / n
    for i in range(n, len(g)):
        ag = (ag * (n - 1) + g[i]) / n
        al = (al * (n - 1) + lo[i]) / n
    return 100 - 100 / (1 + ag / al) if al else 100.0


SETUP_TR = {"breakout_20d": "20 gün zirve kırılımı", "bull_flag": "boğa bayrağı",
            "reclaim_ma20": "20 gün ort. geri alındı", "oversold": "aşırı satım (RSI<30)",
            "oversold_bounce": "aşırı satımdan dönüş"}


def find_setups(c):
    """Günlük kapanışlar (eskiden yeniye, en az 30) -> (kurulumlar, sayılar)."""
    if len(c) < 30:
        return [], {}
    last = c[-1]
    hi20 = max(c[-21:-1])
    ma20 = sum(c[-20:]) / 20.0
    ma20_prev = sum(c[-21:-1]) / 20.0
    run = c[-6] / c[-16] - 1
    rng5 = (max(c[-5:]) - min(c[-5:])) / last
    r, r_prev = rsi(c), rsi(c[:-1])
    tags = []
    if last > hi20:
        tags.append("breakout_20d")
    if run > 0.10 and rng5 < 0.05:
        tags.append("bull_flag")
    if c[-2] < ma20_prev and last > ma20:
        tags.append("reclaim_ma20")
    if r is not None and r < 30:
        tags.append("oversold")
    if r_prev is not None and r_prev < 30 and last > c[-2]:
        tags.append("oversold_bounce")
    return tags, {"rsi": r, "high20": hi20, "ma20": ma20, "run": run * 100, "range5": rng5 * 100}


def daily_closes(d, now_et=None):
    """Günlük grafikten tamamlanmış kapanışlar (seans bitmeden bugünkü mum sayılmaz)."""
    now_et = now_et or et_now()
    out = {}
    for i, t in enumerate(d.get("ts") or []):
        c = d["c"][i] if i < len(d["c"]) else None
        if c is None:
            continue
        day = et_of_ts(t).date()
        if day > now_et.date() or (day == now_et.date() and minutes(now_et) < CLOSE_MIN):
            continue
        out[day] = float(c)
    return [out[k] for k in sorted(out)]


# ======================================================== GİRİŞ (entry) · açılış aralığı kırılımı
def opening_range(session_bars_1m, or_minutes=15):
    rng = [b for b in session_bars_1m if minutes(b["et"]) < OPEN_MIN + or_minutes]
    if len(rng) < max(3, or_minutes // 2):
        return None
    return {"high": max(b["h"] for b in rng), "low": min(b["l"] for b in rng),
            "vol": sum(b["v"] for b in rng) / max(1, len(rng)) * 5}      # 5 dk eşdeğeri ortalama hacim


def orb_signal(session_bars_1m, or_minutes=15, vol_check=True, complete_upto=None):
    """İlk N dakikadan sonra, aralık tepesinin üstünde KAPANAN ilk tamamlanmış 5 dk mum.
    Döner: {'state': 'bekliyor'|'kırıldı'|'aralık', 'or':..., 'bar':...}"""
    orr = opening_range(session_bars_1m, or_minutes)
    if not orr:
        return {"state": "aralık", "or": None}
    after = [b for b in session_bars_1m if minutes(b["et"]) >= OPEN_MIN + or_minutes]
    b5 = to_5m(after)
    if complete_upto is not None:
        b5 = [b for b in b5 if b["start"] + 5 <= complete_upto]
    else:
        b5 = [b for b in b5 if b["n"] >= 5]
    for i, b in enumerate(b5):
        if b["c"] > orr["high"] and (not vol_check or b["v"] >= orr["vol"] * 0.8):
            return {"state": "kırıldı", "or": orr, "bar": b, "index": i, "count": len(b5)}
    gap = (orr["high"] / session_bars_1m[-1]["c"] - 1) * 100 if session_bars_1m else 0
    return {"state": "bekliyor", "or": orr, "gap": gap}


# ======================================================== ÇIKIŞ (exit)
MIN_RISK_PCT = 0.05


def exit_plan(entry, or_high, or_low, r_mult=2.0):
    """Stop = aralığın ortası (kuruşa aşağı), hedef = entry + r_mult × risk. Hata varsa (None, sebep)."""
    stop = floor_cent((or_high + or_low) / 2)
    if stop >= entry:
        return None, "stop girişin üstünde"
    risk = entry - stop
    if risk / entry * 100 < MIN_RISK_PCT:
        return None, "stop fiyat farkı (spread) içinde kalacak kadar dar"
    target = round(entry + r_mult * risk, 2)
    return {"entry": round(entry, 2), "stop": stop, "target": target, "risk": risk, "r": r_mult}, None


# ======================================================== TIME MACHINE
SESSION_BARS = 78


def build_pool(sessions_5m):
    """pool[i] = geçmiş her seansın i. mumu (o,h,l,c) / (i-1). mumun kapanışı."""
    pool = [[] for _ in range(SESSION_BARS)]
    for D in sessions_5m:
        if len(D) < SESSION_BARS:
            continue
        for i in range(1, SESSION_BARS):
            pc = D[i - 1]["c"]
            if pc:
                pool[i].append((D[i]["o"] / pc, D[i]["h"] / pc, D[i]["l"] / pc, D[i]["c"] / pc))
    return pool


def sessions_5m_from(d60):
    """60 günlük 5 dk grafikten tam seanslar (78 mum)."""
    out = []
    for day, bars in sessions_of(bars_from_chart(d60)):
        if len(bars) >= SESSION_BARS:
            out.append(bars[:SESSION_BARS])
    return out


def simulate(pool, entry, stop, target, k, last, replays=2000, seed=19, window=2):
    """k. mumdan sonra son mum 'last'a kadar binlerce gün kalanı. Aynı mumda stop ve hedef: stop sayılır."""
    if k >= last or not pool or not pool[min(last, SESSION_BARS - 1)]:
        return None
    risk = entry - stop
    r_t = (target - entry) / risk if risk > 0 else 1.0
    rng = random.Random(seed)
    tgt = stp = green = 0
    sumR = 0.0
    for _ in range(replays):
        p, out = entry, None
        for i in range(k + 1, last + 1):
            j = min(SESSION_BARS - 1, max(1, i + rng.randint(-window, window)))
            if not pool[j]:
                continue
            o, h, l, c = rng.choice(pool[j])
            if out is None:
                if p * l <= stop:
                    out = "s"
                elif p * h >= target:
                    out = "t"
            p *= c
        if out == "t":
            tgt += 1; green += 1; sumR += r_t
        elif out == "s":
            stp += 1; sumR -= 1
        else:
            green += p > entry
            sumR += (p - entry) / risk if risk > 0 else 0
    pt, ps = tgt / replays, stp / replays
    lean = None
    if pt + ps > 0:
        lean = pt / (pt + ps) - 1 / (1 + r_t)       # başabaş payının üstünde mi
    return {"p_target": pt, "p_stop": ps, "p_neither": 1 - pt - ps, "p_green": green / replays,
            "avg_r": sumR / replays, "lean": lean, "r": r_t, "replays": replays}


def tm_verdict(mc):
    if not mc:
        return "veri yok"
    lv = mc["lean"]
    if lv is None:
        return "ne hedef ne stop"
    if abs(lv) < 0.05:
        return "yazı tura"
    if abs(lv) < 0.15:
        return "hedefe yakın" if lv > 0 else "stopa yakın"
    return "güçlü hedef" if lv > 0 else "güçlü stop"


# ======================================================== RİSK
def risk_check(cfg, today_trades, open_count, now_et, symbol, entry=None, stop=None, target=None):
    """None = geçti, metin = engel sebebi. Çıkışlar asla engellenmez."""
    m = minutes(now_et)
    if symbol.upper() in [s.upper() for s in cfg.get("blocked", [])]:
        return "yasaklı hisse"
    if m < hhmm_to_min(cfg.get("noEntriesBefore"), 585):
        return "giriş saati gelmedi"
    if m > hhmm_to_min(cfg.get("noEntriesAfter"), 930):
        return "giriş saati geçti"
    if len(today_trades) + open_count >= int(cfg.get("maxTradesPerDay", 999)):
        return "günlük işlem limiti doldu"
    lost = -sum(t["pnl"] for t in today_trades)
    if float(cfg.get("maxDailyLoss", 0)) > 0 and lost >= float(cfg["maxDailyLoss"]):
        return "günlük zarar limiti doldu"
    if entry and stop and target and stop < entry:
        rr = (target - entry) / (entry - stop)
        if rr + 1e-9 < float(cfg.get("minRR", 1.0)):
            return f"ödül/risk {rr:.2f} < {cfg.get('minRR')}"
    return None


def flat_time(cfg, now_et):
    return minutes(now_et) >= hhmm_to_min(cfg.get("flatBy"), 955)


# ======================================================== BÜTÇE
def size_position(cfg, cash, entry, stop=None):
    """Döner: (adet, harcanacak $, sebep). Risk modunda tam adet."""
    buffer = float(cfg.get("startCash", 100000)) * float(cfg.get("cashBuffer", 10)) / 100
    usable = max(0.0, cash - buffer)
    max_order = float(cfg.get("maxOrderUsd", 1e12))
    if cfg.get("sizing", "fixed") == "risk" and stop and stop < entry:
        per = entry - stop
        qty = math.floor(float(cfg.get("maxLossPerTrade", 50)) / per)
        why = "işlem başı en fazla kayıp"
        for cap, label in ((max_order, "emir sınırı"), (usable, "nakit tamponu")):
            if qty * entry > cap:
                qty = math.floor(cap / entry)
                why = label
        if qty < 1:
            return 0, 0.0, "stop çok uzak ya da para yetmiyor"
        return qty, qty * entry, why
    amt = min(float(cfg.get("amount", 1000)), max_order, usable)
    if amt < 5:
        return 0, 0.0, "nakit tamponu"
    return amt / entry, amt, "sabit tutar"


# ======================================================== HABER etiketleri + SEC 8-K
NEWS_TAGS = [
    ("bilanço", r"\bearnings\b|\bresults\b|\bEPS\b|\bguidance\b|\bforecast\b"),
    ("analist", r"\bupgrade[sd]?\b|\bdowngrade[sd]?\b|price target|\boutperform\b|\bunderperform\b"),
    ("hukuk", r"\blawsuit\b|\bsued\b|\bprobe\b|\binvestigation\b|\bSEC charges\b|\bantitrust\b|\bcourt\b"),
    ("birleşme", r"\bacqui(?:re|res|red|sition)\b|\bmerger\b|\bbuyout\b|\btakeover\b"),
    ("sermaye", r"\bdividend\b|\bbuyback\b|\brepurchase\b|\bstock split\b|\boffering\b"),
    ("yönetim", r"\bCEO\b|\bCFO\b|\bresign|\bsteps down\b|\bappoint"),
    ("risk", r"\brecall\b|\bbankrupt|\bdefault\b|\bdelist|\bhack|\bbreach\b|\boutage\b"),
    ("durdurma", r"\bhalt(?:s|ed)?\b|\btrading (?:pause|suspen)"),
    ("düzenleyici", r"\bFDA\b|\bapproval\b|\bapproves\b|\bclinical\b|\bFTC\b|\bDOJ\b"),
    ("makro", r"\bFed\b|\bFOMC\b|\bCPI\b|\binflation\b|\bjobs report\b|\bpayrolls\b|\btariffs?\b"),
]
_TAG_RX = [(t, re.compile(rx, re.I)) for t, rx in NEWS_TAGS]
IMPORTANT_ITEMS = {"1.03": "iflas", "1.05": "siber olay", "2.02": "bilanço", "2.04": "borç tetiklendi",
                   "2.06": "değer düşüklüğü", "3.01": "borsadan çıkarılma", "4.02": "mali tablo düzeltmesi",
                   "5.01": "kontrol değişikliği", "5.02": "yönetici değişikliği"}


def news_tags(text):
    return [t for t, rx in _TAG_RX if rx.search(text or "")]


def parse_sec_atom(raw, ticker):
    """EDGAR 8-K atom beslemesi -> haber satırları."""
    out = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return out
    ns = "{http://www.w3.org/2005/Atom}"
    for e in root.iter(ns + "entry"):
        title = (e.findtext(ns + "title") or "").strip()
        upd = e.findtext(ns + "updated") or ""
        link = e.find(ns + "link")
        summ = re.sub(r"<[^>]+>", " ", e.findtext(ns + "summary") or "")
        items = re.findall(r"Item\s+(\d\.\d\d)", summ)
        try:
            t = int(datetime.datetime.fromisoformat(upd.replace("Z", "+00:00")).timestamp() * 1000)
        except Exception:
            continue
        imp = [IMPORTANT_ITEMS[i] for i in items if i in IMPORTANT_ITEMS]
        head = f"SEC 8-K: {', '.join(imp) if imp else 'şirket bildirimi'}"
        out.append({"id": "sec-" + (e.findtext(ns + "id") or title), "time": t, "symbols": [ticker],
                    "headline": head + (f" (madde {', '.join(items)})" if items else ""),
                    "link": link.get("href") if link is not None else "", "source": "SEC",
                    "score": -2 if any(x in imp for x in ("iflas", "borsadan çıkarılma", "mali tablo düzeltmesi")) else 0,
                    "tags": ["SEC"] + (["bilanço"] if "2.02" in items else []), "earnings": "2.02" in items})
    return out


# ======================================================== ANALİST (SEC XBRL)
CONCEPTS = {
    "revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenuesNetOfInterestExpense",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"],
    "cost": ["CostOfGoodsAndServicesSold", "CostOfRevenue", "CostOfGoodsSold"],
    "gross": ["GrossProfit"],
    "operating": ["OperatingIncomeLoss"],
    "net": ["NetIncomeLoss", "ProfitLoss"],
    "eps": ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"],
}


def _quarters(facts_list):
    """Bir kavramın tüm değerlerinden çeyreklik seri (dönem sonu -> değer). Q4 = yıllık - ilk 3 çeyrek."""
    q, fy = {}, {}
    for f in facts_list:
        if "start" not in f or "end" not in f:
            continue
        try:
            s = datetime.date.fromisoformat(f["start"]); e = datetime.date.fromisoformat(f["end"])
        except Exception:
            continue
        days = (e - s).days
        key = (e, f.get("filed", ""))
        if 80 <= days <= 100:
            if e not in q or key[1] > q[e][1]:
                q[e] = (f["val"], key[1], s)
        elif 350 <= days <= 380:
            if e not in fy or key[1] > fy[e][1]:
                fy[e] = (f["val"], key[1], s)
    out = {e: v[0] for e, v in q.items()}
    for e, (val, _, s) in fy.items():
        if e in out:
            continue
        inside = [v for qe, v in out.items() if s < qe < e]
        if len(inside) == 3:
            out[e] = val - sum(inside)
    return out


def analyse(companyfacts, n=6):
    g = (companyfacts.get("facts") or {}).get("us-gaap") or {}
    series = {}
    for key, names in CONCEPTS.items():
        best = {}
        for nm in names:
            node = g.get(nm)
            if not node:
                continue
            units = node.get("units") or {}
            vals = units.get("USD") or units.get("USD/shares") or next(iter(units.values()), [])
            qs = _quarters(vals)
            for e, v in qs.items():
                best.setdefault(e, v)
        series[key] = best
    ends = sorted(series["revenue"] or series["net"], reverse=True)[:n]
    rows = []
    for e in ends:
        rev = series["revenue"].get(e)
        gross = series["gross"].get(e)
        if gross is None and rev is not None and series["cost"].get(e) is not None:
            gross = rev - series["cost"][e]
        op, net, eps = series["operating"].get(e), series["net"].get(e), series["eps"].get(e)

        def yoy(s):
            cands = [k for k in s if 355 <= (e - k).days <= 375]
            if not cands or s.get(e) in (None, 0):
                return None
            prev = s[cands[0]]
            return (s[e] / prev - 1) * 100 if prev else None

        rows.append({"end": e.isoformat(), "revenue": rev, "rev_yoy": yoy(series["revenue"]),
                     "gross_m": gross / rev * 100 if gross is not None and rev else None,
                     "op_m": op / rev * 100 if op is not None and rev else None,
                     "net": net, "net_yoy": yoy(series["net"]), "net_m": net / rev * 100 if net is not None and rev else None,
                     "eps": eps, "eps_yoy": yoy(series["eps"])})
    return {"name": companyfacts.get("entityName", ""), "rows": rows}


# ======================================================== PELOSI (Meclis PTR)
PTR_URL = "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/%d/%s.pdf"
INDEX_URL = "https://disclosures-clerk.house.gov/public_disc/financial-pdfs/%dFD.zip"


def parse_ptr_index(zip_bytes, year):
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".xml"))
        root = ET.fromstring(z.read(name))
    out = []
    for m in root.iter("Member"):
        f = {c.tag: (c.text or "").strip() for c in m}
        if f.get("FilingType") != "P":
            continue
        try:
            mm, dd, yy = f.get("FilingDate", "").split("/")
            filed = f"{yy}-{int(mm):02d}-{int(dd):02d}"
        except Exception:
            filed = ""
        doc = f.get("DocID", "")
        out.append({"doc_id": doc, "name": " ".join(x for x in (f.get("First"), f.get("Last")) if x),
                    "last": f.get("Last", ""), "district": f.get("StateDst", ""), "filed": filed,
                    "url": PTR_URL % (int(f.get("Year") or year), doc)})
    out.sort(key=lambda r: (r["filed"], r["doc_id"]), reverse=True)
    return out


def pdf_text_guess(pdf_bytes):
    """pdftotext olmadan: PDF içindeki sıkıştırılmış metin akışlarını açıp düz yazıyı toplar (en iyi çaba)."""
    chunks = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S):
        data = m.group(1)
        try:
            data = zlib.decompress(data)
        except Exception:
            pass
        parts = re.findall(rb"\((.*?)(?<!\\)\)", data)
        if parts:
            txt = b"".join(parts).replace(b"\\(", b"(").replace(b"\\)", b")")
            chunks.append(txt.decode("latin-1", "ignore"))
    return " ".join(chunks)


def ptr_tickers(pdf_bytes):
    """PTR içinden '(AAPL)' gibi hisse kodları ve işlem türleri (P alım / S satış)."""
    txt = pdf_text_guess(pdf_bytes)
    ticks = re.findall(r"\(([A-Z]{1,5}(?:\.[A-Z])?)\)", txt)
    seen, out = set(), []
    for t in ticks:
        if t not in seen and t not in ("ST", "OP", "SP", "JT", "DC", "PDF"):
            seen.add(t); out.append(t)
    return out[:30]
