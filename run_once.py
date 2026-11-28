"""
GitHub Actions uchun: botni BIR MARTA ishga tushiradi.
- Yangiliklar, transferlar, mashg'ulot videolari, o'yinlar jadvali, e'lonlar, chat javoblari: shu fayl.
- football_bot.py dan faqat yordamchi funksiyalar olinadi (o'zgarmaydi). Tokenlar GitHub Secrets'dan olinadi.
Faqat standart kutubxona + python-telegram-bot kerak.
"""
import asyncio
import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from types import SimpleNamespace

from telegram import Bot

import football_bot as fb


# ---------------------------------------------------------------- sozlamalar
MAX_PER_SOURCE = 3        # bir saytdan bir tekshirishda eng ko'pi bilan
MAX_NEWS_PER_RUN = 6      # bir ishga tushishda jami yangilik
MAX_VIDEO_PER_RUN = 3     # bir ishga tushishda jami video
NEWS_MAX_AGE_H = 6        # shundan eski yangilik yuborilmaydi
VIDEO_MAX_AGE_H = 72

# Yangilik manbalari. Ishlamagan havola log'ga yoziladi va o'tkazib yuboriladi.
NEWS_FEEDS = [
    ("BBC", "https://feeds.bbci.co.uk/sport/football/rss.xml"),
    ("Guardian", "https://www.theguardian.com/football/rss"),
    ("Sky Sports", "https://www.skysports.com/rss/12040"),
    ("ESPN", "https://www.espn.com/espn/rss/soccer/news"),
    # Transfer uchun qo'shimcha:
    ("Sky Transfer", "https://www.skysports.com/rss/11095"),
    ("TEAMtalk", "https://www.teamtalk.com/feed"),
    ("Football365", "https://www.football365.com/feed"),
]

# Klublarning rasmiy YouTube kanallari (channel_id). Xato ID bo'lsa log'da ko'rinadi.
YOUTUBE = [
    ("Real Madrid", "UCWV3obpZVGgJ3j9FVhEjF2Q"),
    ("Barcelona", "UC14UlmYlSNiQCBe9Eookf_A"),
    ("Man City", "UCkzCjdRMrW2vXLx8mvPVLdQ"),
    ("Liverpool", "UC9LQwHZoucFT94I2h6JOcjw"),
    ("Man United", "UC6yW44UGJJBvYTlfC7CRg2Q"),
    ("Arsenal", "UCpryVRk_VDudG8SHXgWcG0w"),
    ("Chelsea", "UCU2PacFf99vhb3hNiYDmxww"),
]

# ---------------------------------------------------------------- ro'yxatlar
# Premier Liga katta klublari: har qanday yangilik o'tadi
ENGLISH_CLUBS = [
    "manchester city", "man city", "manchester united", "man united", "man utd",
    "liverpool", "arsenal", "chelsea", "tottenham", "spurs",
    # Ronaldo klubi: har qanday yangilik o'tadi
    "al nassr", "al-nassr", "alnassr", "cristiano ronaldo",
]
# Boshqa top ligalar: faqat transfer/shartnoma/mashg'ulot bo'lsa
OTHER_CLUBS = [
    "real madrid", "barcelona", "barca", "atletico madrid", "atletico",
    "bayern", "borussia dortmund", "dortmund", "leverkusen",
    "juventus", "inter milan", "internazionale", "ac milan", "napoli",
    "paris saint-germain", "psg", "marseille",
    # Saudiya ligasi: faqat transfer/shartnoma/mashg'ulot
    "saudi pro league", "al hilal", "al-hilal", "al ittihad", "al-ittihad", "al ahli", "al-ahli",
]
STARS = [
    "mbappe", "haaland", "salah", "bellingham", "vinicius", "yamal", "lewandowski",
    "kane", "rodri", "saka", "palmer", "foden", "de bruyne", "messi", "ronaldo",
    "raphinha", "pedri", "gavi", "rodrygo", "musiala", "wirtz", "osimhen",
    "lautaro", "dembele", "van dijk", "alisson", "bruno fernandes", "rashford",
    "isak", "gyokeres", "olise", "camavinga", "valverde", "modric",
]
# Har doim rad etiladi
BAD_WORDS = [
    "women", "women's", "womens", "wsl", "feminin", "femenin", "lionesses", "ladies",
    "u23", "u21", "u20", "u19", "u18", "u17", "under-21", "under-19", "under-18",
    "youth", "academy", "nba", "nfl", "nhl", "mlb", "tennis", "cricket", "rugby",
    "formula 1", "f1", "golf", "boxing", "ufc", "wwe", "olympic", "basketball",
    "inter miami", "mls", "darts", "snooker", "cycling", "athletics",
    "girls", "femeni", "feminine", "frauen", "w-league", "nwsl", "futsal", "esports",
    "volleyball", "handball", "baseball", "hockey", "motogp", "nascar", "mma", "wrestling",
    "horse racing", "swimming", "gymnastics", "netball", "badminton", "table tennis",
    "euroleague", "hoops",
]
TRANSFER_WORDS = [
    "transfer", "sign", "signing", "signs", "deal", "contract", "extend", "extension",
    "renew", "bid", "offer", "loan", "agree", "agreed", "medical", "here we go",
    "target", "linked", "rumour", "rumor", "interested", "release clause", "fee",
    "swap", "join", "joins", "unveil", "sold", "sell", "buy", "bought", "talks",
    "negotiat", "exit", "leave", "depart", "future", "official", "announce",
    "talk", "approach", "pursue", "sale",
]
TRAIN_WORDS = [
    "training", "train ", "session", "warm-up", "warm up", "behind the scenes",
    "inside", "preparation", "pre-match", "back in", "drills", "gym",
]


def _rx(words):
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(w.strip()) for w in words) + r")", re.I)


RX_ENGLISH = _rx(ENGLISH_CLUBS)
RX_OTHER = _rx(OTHER_CLUBS)
RX_STARS = _rx(STARS)
RX_BAD = _rx(BAD_WORDS)
RX_TRANSFER = _rx(TRANSFER_WORDS)
RX_TRAIN = _rx(TRAIN_WORDS)


# ---------------------------------------------------------------- yordamchilar
def _local(tag):
    return tag.split("}")[-1].lower()


def _parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def parse_feed(data):
    root = ET.fromstring(data)
    out = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        it = {"title": "", "link": "", "id": "", "date": None, "desc": ""}
        for ch in el:
            n = _local(ch.tag)
            txt = (ch.text or "").strip()
            if n == "title":
                it["title"] = txt
            elif n == "link":
                href = ch.attrib.get("href")
                if href and not it["link"]:
                    it["link"] = href
                elif txt:
                    it["link"] = txt
            elif n in ("guid", "id"):
                it["id"] = txt
            elif n in ("pubdate", "published", "updated") and not it["date"]:
                it["date"] = _parse_date(txt)
            elif n in ("description", "summary") and not it["desc"]:
                it["desc"] = re.sub(r"<[^>]+>", " ", html.unescape(txt))[:400]
        if it["title"] and it["link"]:
            it["id"] = it["id"] or it["link"]
            out.append(it)
    return out


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; FootballBot/1.0)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


async def fetch_feed(name, url):
    try:
        data = await asyncio.to_thread(_fetch, url)
        return parse_feed(data)
    except Exception as e:
        print(f"[{name}] o'qib bo'lmadi: {e!r}")
        return []


def classify_news(it):
    """Yuboriladigan bo'lsa yorliq (label) qaytaradi, bo'lmasa None."""
    title = it["title"]
    text = f"{title} {it['desc']}"
    if RX_BAD.search(text):
        return None
    transfer = bool(RX_TRANSFER.search(text))
    train = bool(RX_TRAIN.search(text))
    if RX_ENGLISH.search(title):
        pass  # Premier Liga top: hamma yangilik o'tadi
    elif RX_OTHER.search(text) or RX_STARS.search(text):
        if not (transfer or train):
            return None
    else:
        return None
    if transfer:
        return "🔄 Transfer"
    if train:
        return "⚽ Mashg'ulot"
    return "📰 Yangilik"


def fmt(label, title, link, source):
    return f"{label}\n<b>{html.escape(title)}</b>\n\n{html.escape(source)} · <a href=\"{html.escape(link)}\">Batafsil</a>"



# ---------------------------------------------------------------- tarjima (o'zbekcha)
_tr_cache = {}
_mm_dead = False  # MyMemory limiti tugasa, shu ishga tushishda boshqa urinmaymiz


def _gemini(text):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.0-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = (
        "Translate this football news headline from English to Uzbek (Latin script). "
        "Keep player, club and league names in their usual Latin spelling. Use natural football "
        "terms (transfer, shartnoma, mashg'ulot). Reply with ONLY the translation, nothing else.\n\n" + text
    )
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=25) as r:
        d = json.loads(r.read())
    out = d["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"')
    return out or None


def _mymemory(text):
    global _mm_dead
    if _mm_dead:
        return None
    q = {"q": text, "langpair": "en|uz"}
    email = os.environ.get("MYMEMORY_EMAIL", "").strip()
    if email:
        q["de"] = email
    url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode(q)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
        d = json.loads(r.read())
    out = (d.get("responseData") or {}).get("translatedText", "") or ""
    status = str(d.get("responseStatus"))
    if status != "200" or "MYMEMORY WARNING" in out.upper() or "QUERY LENGTH LIMIT" in out.upper():
        _mm_dead = True
        print("MyMemory limiti tugadi yoki xato:", status)
        return None
    return html.unescape(out).strip() or None


def _translate_sync(text):
    for fn in (_gemini, _mymemory):
        try:
            out = fn(text)
            if out:
                return out
        except Exception as e:
            print(f"Tarjima xatosi ({fn.__name__}):", repr(e)[:150])
    return None


async def to_uz(text):
    """O'zbekchaga tarjima; bo'lmasa asl matn (inglizcha) qaytadi."""
    if text in _tr_cache:
        return _tr_cache[text]
    out = await asyncio.to_thread(_translate_sync, text) or text
    _tr_cache[text] = out
    return out

# ---------------------------------------------------------------- yangiliklar
async def news_once(bot, cfg, state):
    seen = state.setdefault("seen2", [])
    seen_set = set(seen)
    now = datetime.now(timezone.utc)
    channel = cfg["channel"]
    sent_news = 0
    sent_video = 0

    # --- yangiliklar
    results = await asyncio.gather(*[fetch_feed(n, u) for n, u in NEWS_FEEDS])
    for (name, _), items in zip(NEWS_FEEDS, results):
        per_source = 0
        for it in items:
            if it["id"] in seen_set:
                continue
            if it["date"] and now - it["date"] > timedelta(hours=NEWS_MAX_AGE_H):
                seen.append(it["id"]); seen_set.add(it["id"])
                continue
            label = classify_news(it)
            if label is None:
                seen.append(it["id"]); seen_set.add(it["id"])
                continue
            if per_source >= MAX_PER_SOURCE or sent_news >= MAX_NEWS_PER_RUN:
                continue  # keyingi safar yuboriladi
            try:
                await bot.send_message(chat_id=channel, text=fmt(label, await to_uz(it["title"]), it["link"], name),
                                       parse_mode="HTML")
                per_source += 1
                sent_news += 1
                await asyncio.sleep(1)
            except Exception as e:
                print(f"[{name}] yuborib bo'lmadi: {e!r}")
            seen.append(it["id"]); seen_set.add(it["id"])

    # --- mashg'ulot videolari
    vres = await asyncio.gather(*[
        fetch_feed(n, f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}") for n, cid in YOUTUBE
    ])
    for (club, _), items in zip(YOUTUBE, vres):
        for it in items:
            if it["id"] in seen_set:
                continue
            if it["date"] and now - it["date"] > timedelta(hours=VIDEO_MAX_AGE_H):
                seen.append(it["id"]); seen_set.add(it["id"])
                continue
            if RX_BAD.search(it["title"]) or not RX_TRAIN.search(it["title"]):
                seen.append(it["id"]); seen_set.add(it["id"])
                continue
            if sent_video >= MAX_VIDEO_PER_RUN:
                continue
            try:
                text = f"🎥 Mashg'ulot lavhasi · {html.escape(club)}\n<b>{html.escape(await to_uz(it['title']))}</b>\n\n{html.escape(it['link'])}"
                await bot.send_message(chat_id=channel, text=text, parse_mode="HTML")
                sent_video += 1
                await asyncio.sleep(1)
            except Exception as e:
                print(f"[{club}] video yuborib bo'lmadi: {e!r}")
            seen.append(it["id"]); seen_set.add(it["id"])

    state["seen2"] = seen[-1500:]
    print(f"Yangilik: {sent_news}, video: {sent_video}")


# ---------------------------------------------------------------- o'yinlar
LINK_MIN_BEFORE = 10   # jonli efir havolasi o'yindan necha daqiqa oldin tashlanadi
MAX_WAIT_MIN = 25      # shu ishga tushish ichida eng ko'pi bilan necha daqiqa kutadi

# Jonli efir faqat shu klublar ishtirok etgan o'yinlar uchun
IMPORTANT = re.compile(
    r"real madrid|fc barcelona|barça|barca\b|arsenal|manchester city|man city|liverpool|"
    r"manchester united|man united|chelsea|tottenham|bayern|paris saint|psg|atl[eé]tico|"
    r"internazionale|\binter\b|ac milan|juventus|dortmund|napoli|leverkusen",
    re.I,
)

# football-data.org dan tashqari qo'shimcha turnirlar (ESPN ochiq ma'lumoti).
# Faqat jadvalga qo'shiladi, jonli efir yo'q. Ishlamasa log'ga yoziladi.
ESPN_LEAGUES = [
    ("uefa.nations", "Millatlar ligasi", "UNL"),
    ("fifa.friendly", "Terma jamoalar do'stlik o'yini", "TERMA"),
    ("uzb.1", "O'zbekiston chempionati", "UZB"),
]


def _fd_matches(cfg, today):
    params = {
        "competitions": cfg["competitions"],
        "dateFrom": (today - timedelta(days=1)).isoformat(),
        "dateTo": (today + timedelta(days=1)).isoformat(),
    }
    data = fb.fd_get(cfg, "/matches", params)
    out = []
    for m in data.get("matches", []):
        if m.get("status") in ("POSTPONED", "CANCELLED", "SUSPENDED"):
            continue
        h, a = m["homeTeam"], m["awayTeam"]
        comp = m.get("competition", {})
        full = f"{h.get('name', '')} {h.get('shortName', '')} {a.get('name', '')} {a.get('shortName', '')}"
        out.append({
            "key": str(m["id"]), "src": "fd", "raw": m,
            "utc": fb.parse_utc(m["utcDate"]),
            "home": fb.team_name(h), "away": fb.team_name(a),
            "comp": comp.get("name", ""), "code": comp.get("code") or comp.get("name", "")[:10],
            "important": bool(IMPORTANT.search(full)),
        })
    return out


def _espn_matches(slug, label, code, today):
    d1 = (today - timedelta(days=1)).strftime("%Y%m%d")
    d2 = (today + timedelta(days=1)).strftime("%Y%m%d")
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={d1}-{d2}&limit=100"
    data = json.loads(_fetch(url))
    out = []
    for ev in data.get("events", []):
        try:
            if ev["status"]["type"]["state"] != "pre":
                continue
            comps = ev["competitions"][0]["competitors"]
            home = next(c for c in comps if c.get("homeAway") == "home")["team"]
            away = next(c for c in comps if c.get("homeAway") == "away")["team"]
            hn = home.get("shortDisplayName") or home.get("displayName")
            an = away.get("shortDisplayName") or away.get("displayName")
            if RX_BAD.search(f"{hn} {an}"):
                continue
            out.append({
                "key": f"espn{ev['id']}", "src": "espn", "raw": ev,
                "utc": _parse_date(ev["date"]), "home": hn, "away": an,
                "comp": label, "code": code, "important": False,
            })
        except Exception:
            continue
    return out


async def collect_matches(cfg, today):
    matches = []
    try:
        matches += await asyncio.to_thread(_fd_matches, cfg, today)
    except Exception as e:
        print("football-data xatosi:", repr(e)[:200])
    for slug, label, code in ESPN_LEAGUES:
        try:
            got = await asyncio.to_thread(_espn_matches, slug, label, code, today)
            print(f"ESPN {slug}: {len(got)} ta o'yin")
            matches += got
        except Exception as e:
            print(f"ESPN {slug} o'qib bo'lmadi:", repr(e)[:150])
    return [m for m in matches if m["utc"]]


async def post_schedule(bot, cfg, matches, local_now):
    rows, lines = [], []
    for m in matches:
        ko = m["utc"].astimezone(fb.TZ).strftime("%H:%M")
        mark = "🔥 " if m["important"] else ""
        rows.append((ko, m["home"], m["away"], m["code"]))
        lines.append(f"🕒 {ko} — {mark}{m['home']} vs {m['away']} ({m['comp']})")
    date_text = fb.uz_date(local_now)
    photo = None
    try:
        photo = fb.make_schedule_image(rows[:12], date_text)
    except Exception as e:
        print("Jadval rasmi yaratilmadi:", e)
    head = f"📅 Bugungi o'yinlar — {date_text}"
    footer = fb.footer_channel(cfg)
    text = head + "\n\n" + "\n".join(lines) + "\n\n" + footer
    if photo is not None and len(text) <= 1024:
        await fb.send(bot, cfg, text, photo)
    else:
        if photo is not None:
            await fb.send(bot, cfg, head + "\n\n" + footer, photo)
        await bot.send_message(chat_id=cfg["channel"], text=text[:4096])


async def announce(bot, cfg, m, mins):
    raw = m["raw"]
    hname, aname = m["home"], m["away"]
    ko = m["utc"].astimezone(fb.TZ).strftime("%H:%M")
    hform = await asyncio.to_thread(fb.team_form, cfg, raw["homeTeam"]["id"])
    await asyncio.sleep(7)  # bepul limit: daqiqasiga 10 ta so'rov
    aform = await asyncio.to_thread(fb.team_form, cfg, raw["awayTeam"]["id"])
    photo = None
    if hform or aform:
        try:
            photo = fb.make_form_image(hname, aname, hform, aform, m["comp"], ko)
        except Exception as e:
            print("Rasm yaratilmadi:", e)
    first = (f"⏰ {LINK_MIN_BEFORE} daqiqadan keyin o'yin boshlanadi!" if mins >= LINK_MIN_BEFORE - 2
             else "⏰ O'yin tez orada boshlanadi!")
    lines = [first, "", f"🏟 {hname} — {aname}", f"🏆 {m['comp']}", f"🕒 Boshlanishi: {ko} (Toshkent vaqti)"]
    if hform or aform:
        lines += [
            "",
            "📊 Oxirgi 5 o'yin (G - g'alaba, D - durang, M - mag'lubiyat):",
            f"🏠 {hname}: {' '.join(g['res'] for g in hform) or '-'}",
            f"✈️ {aname}: {' '.join(g['res'] for g in aform) or '-'}",
        ]
    lines += ["", fb.footer_full(cfg)]
    await fb.send(bot, cfg, "\n".join(lines), photo)


async def matches_once(bot, cfg, state):
    state.setdefault("announced", [])
    now = datetime.now(timezone.utc)
    local_now = datetime.now(fb.TZ)
    today = local_now.date()
    matches = await collect_matches(cfg, today)

    # 1) ertalabki jadval: hamma turnirlar, jonli efir havolasisiz
    if local_now.hour >= cfg["morning_hour"] and state.get("morning") != today.isoformat():
        todays = sorted(
            [m for m in matches if m["utc"].astimezone(fb.TZ).date() == today and m["utc"] > now],
            key=lambda m: m["utc"],
        )
        if todays:
            try:
                await post_schedule(bot, cfg, todays, local_now)
            except Exception as e:
                print("Jadval xatosi:", repr(e))
        state["morning"] = today.isoformat()

    # 2) faqat mashhur klublar o'yini: havola o'yindan LINK_MIN_BEFORE daqiqa oldin
    pending = sorted(
        [m for m in matches
         if m["src"] == "fd" and m["important"] and m["key"] not in state["announced"]
         and 0 < (m["utc"] - datetime.now(timezone.utc)).total_seconds() / 60 <= LINK_MIN_BEFORE + MAX_WAIT_MIN],
        key=lambda m: m["utc"],
    )
    for m in pending:
        mins = (m["utc"] - datetime.now(timezone.utc)).total_seconds() / 60
        if mins <= 0:
            continue
        wait = (mins - LINK_MIN_BEFORE) * 60
        if wait > 0:
            print(f"{m['home']} - {m['away']}: {wait / 60:.1f} daqiqa kutiladi")
            await asyncio.sleep(wait)
        mins = (m["utc"] - datetime.now(timezone.utc)).total_seconds() / 60
        try:
            await announce(bot, cfg, m, mins)
        except Exception as e:
            print("E'lon xatosi:", repr(e))
        state["announced"].append(m["key"])
        fb.save_json(fb.STATE_FILE, state)
    state["announced"] = state["announced"][-500:]


# ---------------------------------------------------------------- chat javoblari
OWNER = "Qodirbek"
MAX_REPLIES_PER_RUN = 15

GREETING = (
    f"Salom! Men {OWNER}ning yordamchisiman 🤖\n"
    "Kanal va futbol haqida savollarga o'zim javob beraman. "
    f"Boshqa masalalarda {OWNER} online bo'lganda o'zi kirib javob beradi."
)
REPLY_PERSONAL = f"Bu savolga {OWNER} online bo'lganda o'zi kirib javob beradi 🙌"
REPLY_AD = f"Reklama bo'yicha xabaringiz {OWNER}ka yetkazildi. U online bo'lganda o'zi kirib javob beradi 🙌"
REPLY_OTHER = (
    f"Men faqat kanal va futbol bo'yicha yordam bera olaman. "
    f"Bu masalada {OWNER} online bo'lganda o'zi kirib javob beradi 🙌"
)
HELLO_RX = re.compile(r"^\s*(salom|assalom\w*|hi|hello|hey|привет|/start)\W*$", re.I)
AD_RX = re.compile(
    r"reklam|hamkor|homiy|sponsor|promo|\bad\b|\bads\b|advert|narx|necha pul|qancha tur|post qo'?y|pulli|"
    r"сотрудн|реклам|цена",
    re.I,
)
PERSONAL_RX = re.compile(
    r"qodirbek|abdurakhim|admin|egasi|kim\s+(siz|sen)|sen kim|siz kim|yoshi|telefon|raqam|instagram|"
    r"uchrash|tanish|aloqa|bog'?lan",
    re.I,
)


def _gemini_classify(question, cfg):
    """Gemini: savolni turlarga ajratadi. Qaytaradi {'category': ..., 'reply': ...} yoki None."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.0-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    system = (
        f"Sen {OWNER} ismli kanal egasining yordamchi botisan. Kanal: {cfg['channel']}. Kanalda futbol yangiliklari, "
        "transfer xabarlari, o'yinlar jadvali va katta o'yinlar uchun jonli efir guruhi bor. "
        f"Jonli efir guruhi havolasi: {cfg.get('group_link', '')}. "
        "Foydalanuvchi xabarini shu toifalardan biriga ajrat: "
        "'ad' (reklama, hamkorlik, homiylik, narx, post joylash haqida), "
        f"'personal' ({OWNER} yoki kanal egasi haqida, uning shaxsiy ma'lumotlari, u bilan bog'lanish, shaxsiy so'rovlar), "
        "'channel' (shu kanal haqida: nima joylaydi, qanday ishlaydi, jonli efir qayerda, o'yin jadvali qachon), "
        "'football' (umumiy futbol savollari: klublar, o'yinchilar, qoidalar, tarix), "
        "'other' (qolgan hamma narsa). "
        "Faqat JSON qaytar: {\"category\": \"...\", \"reply\": \"...\"}. "
        "'reply' faqat 'channel' va 'football' uchun to'ldiriladi: o'zbek tilida (lotin), 2-5 gap, do'stona javob. "
        "Aniq bilmagan narsani (oxirgi natijalar, bugungi o'yinlar, yangi transferlar) o'ylab topma, "
        f"'Aniq ma'lumot uchun kanalimizni kuzating: {cfg['channel']}' de. Boshqa toifalar uchun reply bo'sh qatorda bo'lsin."
    )
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": question[:600]}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read())
    txt = d["candidates"][0]["content"]["parts"][0]["text"].strip()
    txt = re.sub(r"^```(?:json)?|```$", "", txt).strip()
    res = json.loads(txt)
    if res.get("category") not in ("ad", "personal", "channel", "football", "other"):
        return None
    return res


def _keyword_classify(text):
    if AD_RX.search(text):
        return {"category": "ad", "reply": ""}
    if PERSONAL_RX.search(text):
        return {"category": "personal", "reply": ""}
    return {"category": "other", "reply": ""}


def _who(msg):
    u = msg.from_user
    name = " ".join(x for x in (u.first_name, u.last_name) if x) or "Noma'lum"
    return f"{name} (@{u.username})" if u.username else f"{name} (ID {u.id})"


async def chat_once(bot, cfg, state):
    """Botga shaxsiy yozilgan xabarlarga javob. Har ishga tushishda bir marta tekshiradi."""
    try:
        info = await bot.get_webhook_info()
        if getattr(info, "url", ""):
            print("DIQQAT: botda webhook o'rnatilgan, xabarlarni olib bo'lmaydi. Webhook o'chirilmoqda.")
            await bot.delete_webhook()
    except Exception as e:
        print("Webhook tekshiruvi xatosi:", repr(e)[:150])
    updates = await bot.get_updates(offset=state.get("tg_offset"), timeout=0, allowed_updates=["message", "business_message"])
    print(f"Chat: {len(updates)} ta yangi xabar, admin_id {'bor' if str(cfg.get('admin_id', '')).strip() else 'YOQ'}")
    admin = str(cfg.get("admin_id", "")).strip()
    greeted = state.setdefault("greeted", [])
    replies = 0
    for u in updates:
        state["tg_offset"] = u.update_id + 1
        msg = u.message or getattr(u, "business_message", None)
        if not msg or not msg.text or msg.chat.type != "private":
            continue
        bc_id = getattr(msg, "business_connection_id", None)  # Telegram Business orqali kelgan xabar

        async def say(t, msg=msg, bc_id=bc_id):
            if bc_id:  # sizning akkauntingiz nomidan, shaxsiy chatga javob
                await bot.send_message(chat_id=msg.chat_id, text=t, business_connection_id=bc_id)
            else:
                await msg.reply_text(t)

        text = msg.text.strip()
        uid = str(msg.from_user.id)
        is_admin = bool(admin) and uid == admin
        if bc_id and is_admin:
            continue  # akkaunt egasining o'z xabarlariga bot javob bermaydi
        try:
            if text.startswith("/id"):
                await say(f"Sizning Telegram ID: {uid}")
                continue
            if text.startswith("/reset") and is_admin:
                if uid in greeted:
                    greeted.remove(uid)
                await say("Tayyor: keyingi xabaringizga yana birinchi marta yozgandek javob beraman.")
                continue
            if replies >= MAX_REPLIES_PER_RUN:
                continue  # juda ko'p xabar bo'lsa, ortig'i o'tkazib yuboriladi (spamdan himoya)
            replies += 1

            first = uid not in greeted
            if first:
                greeted.append(uid)
                await say(GREETING)
                if HELLO_RX.match(text):
                    continue
            elif HELLO_RX.match(text):
                await say("Salom! Savolingizni yozing 🙂")
                continue

            res = None
            try:
                res = await asyncio.to_thread(_gemini_classify, text, cfg)
            except Exception as e:
                print("Gemini chat xatosi:", repr(e)[:150])
            res = res or _keyword_classify(text)
            cat, reply = res["category"], (res.get("reply") or "").strip()

            if cat in ("channel", "football") and reply:
                await say(reply)
                continue
            if cat == "ad":
                await say(REPLY_AD)
                label = "📢 REKLAMA so'rovi"
            elif cat == "personal":
                await say(REPLY_PERSONAL)
                label = "👤 Shaxsiy savol"
            else:
                await say(REPLY_OTHER)
                label = "❓ Boshqa xabar"
            if admin and not is_admin:
                await bot.send_message(
                    chat_id=int(admin),
                    text=f"{label}\nKimdan: {_who(msg)}\n\n{text[:3500]}",
                )
        except Exception as e:
            print("Chat javobi xatosi:", repr(e)[:150])
    state["greeted"] = greeted[-3000:]


# ---------------------------------------------------------------- asosiy
def build_config():
    cfg = dict(fb.DEFAULTS)
    cfg["bot_token"] = os.environ["BOT_TOKEN"]
    cfg["football_token"] = os.environ["FOOTBALL_TOKEN"]
    cfg["group_link"] = os.environ.get("GROUP_LINK", "")
    cfg["admin_id"] = os.environ.get("ADMIN_ID", "")
    cfg["channel"] = os.environ.get("CHANNEL") or cfg["channel"]
    cfg["setup_done"] = True
    return cfg


async def main():
    cfg = build_config()
    state = fb.load_state()
    async with Bot(cfg["bot_token"]) as bot:
        # eng oxirida o'yin e'loni (u kutishi mumkin), shuning uchun tez ishlar oldin
        for fn in (news_once, chat_once, matches_once):
            try:
                await fn(bot, cfg, state)
            except Exception as e:
                print(f"Xato ({fn.__name__}):", repr(e))
            fb.save_json(fb.STATE_FILE, state)
    print("Tayyor.")


asyncio.run(main())
