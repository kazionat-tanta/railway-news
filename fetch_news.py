#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""يجمع أخبار السكة الحديد من مصادر عامة (بدون تسجيل دخول) ويكتب data/news.json

الكلمات المفتاحية في KEYWORDS تحت: أي كلمة تضيفها هنا هي اللي الـAction بيجمع عليها.
"""
import json, os, re, sys, html, urllib.request, urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
TIMEOUT = 25

# ===== الكلمات المفتاحية الافتراضية (التجميع مبني عليها) =====
KEYWORDS = [
    "السكة الحديد",
    "سكك حديد مصر",
    "هيئة السكة الحديد",
    "نادي السكة الحديد",
    "معهد تدريب طنطا",
]

# كلمات تستخدم لفلترة الخلاصات العامة (عربي + إنجليزي)
CORE_AR = ["السكة الحديد", "السكه الحديد", "سكك حديد", "سكة حديد", "هيئة السكة",
           "القطارات", "قطار", "قطارات", "مزلقان", "محطة مصر", "مترو الأنفاق", "مترو الانفاق"]
CORE_EN = ["railway", "railroads", "rail ", "train", "trains", "metro", "locomotive"]

TELEGRAM_CHANNELS = [("صدى البلد", "elbaladnews"), ("اخبار مصر", "egypt_news")]
TG_PAGES = 8  # كام صفحة معاينة نرجع لورا في كل قناة

ITEMS = {"news": [], "youtube": [], "telegram": []}
STATUS = {}
ERRORS = []


def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                              "Accept-Language": "ar,en;q=0.8",
                                              **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


def strip_tags(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_railway(text):
    t = (text or "").lower()
    return any(k in t for k in CORE_AR) or any(k in t for k in CORE_EN)


def match_keywords(text):
    t = text or ""
    return [k for k in KEYWORDS if k in t]


def norm_title(t):
    t = strip_tags(t).lower()
    t = re.sub(r"[^\w\u0600-\u06FF ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:120]


def add(kind, item):
    ITEMS[kind].append(item)


def parse_rss(xml):
    out = []
    for m in re.finditer(r"<item>(.*?)</item>", xml, re.S):
        b = m.group(1)

        def f(tag):
            mm = re.search(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), b, re.S)
            return mm.group(1) if mm else ""

        out.append({"title": strip_tags(f("title")), "url": strip_tags(f("link")),
                    "date": strip_tags(f("pubDate")), "source": strip_tags(f("source")),
                    "desc": strip_tags(f("description"))})
    return out


# ---------- 1) Google News RSS لكل كلمة مفتاحية ----------
def fetch_google_news():
    got = 0
    for kw in KEYWORDS:
        url = ("https://news.google.com/rss/search?q=%s&hl=ar&gl=EG&ceid=EG:ar"
               % urllib.parse.quote('"%s"' % kw))
        try:
            rows = parse_rss(get(url))
        except Exception as e:
            ERRORS.append("google_news [%s]: %s" % (kw, e))
            continue
        n = 0
        for r in rows:
            if not r["title"] or not r["url"]:
                continue
            src = r["source"] or "Google News"
            title = re.sub(r"\s*-\s*" + re.escape(src) + r"\s*$", "", r["title"]).strip()
            try:
                dt = parsedate_to_datetime(r["date"])
            except Exception:
                dt = datetime.now(timezone.utc)
            add("news", {"title": title, "url": r["url"], "source": src,
                         "published": iso(dt), "via": "Google News", "kw": [kw]})
            n += 1
        got += n
        STATUS["google_news:" + kw] = n
    STATUS["google_news"] = got


# ---------- 2) خلاصات RSS لمواقع مصرية ----------
DIRECT_FEEDS = [
    ("المصري اليوم", "https://www.almasryalyoum.com/rss/rssfeeds"),
    ("Egypt Independent", "https://www.egyptindependent.com/feed/"),
    ("Daily News Egypt", "https://www.dailynewsegypt.com/feed/"),
    ("Enterprise", "https://enterprise.news/feed"),
]


def fetch_direct_feeds():
    got = 0
    for name, url in DIRECT_FEEDS:
        try:
            rows = parse_rss(get(url))
        except Exception as e:
            ERRORS.append("feed [%s]: %s" % (name, e))
            continue
        n = 0
        for r in rows:
            blob = r["title"] + " " + r["desc"]
            if not is_railway(blob):
                continue
            try:
                dt = parsedate_to_datetime(r["date"])
            except Exception:
                dt = datetime.now(timezone.utc)
            kws = match_keywords(blob)
            add("news", {"title": r["title"], "url": r["url"], "source": name,
                         "published": iso(dt), "via": "RSS", "kw": kws or ["السكة الحديد"]})
            n += 1
        got += n
        STATUS["rss:" + name] = n
    STATUS["direct_feeds"] = got


# ---------- 3) يوتيوب (صفحة نتائج البحث العامة) ----------
def fetch_youtube():
    got = 0
    for kw in KEYWORDS:
        url = ("https://www.youtube.com/results?search_query=%s&hl=ar&gl=EG"
               % urllib.parse.quote(kw))
        try:
            page = get(url)
            m = re.search(r"var ytInitialData = (\{.*?\});</script>", page, re.S)
            if not m:
                ERRORS.append("youtube [%s]: لا توجد بيانات في الصفحة" % kw)
                continue
            data = json.loads(m.group(1))
            found = []

            def walk(o):
                if isinstance(o, dict):
                    if "videoRenderer" in o:
                        found.append(o["videoRenderer"])
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)

            walk(data)
            n = 0
            for v in found:
                vid = v.get("videoId")
                if not vid:
                    continue
                title = "".join(r.get("text", "") for r in v.get("title", {}).get("runs", []))
                ch = "".join(r.get("text", "") for r in v.get("ownerText", {}).get("runs", []))
                rel = (v.get("publishedTimeText", {}) or {}).get("simpleText", "")
                add("youtube", {"title": title, "url": "https://www.youtube.com/watch?v=%s" % vid,
                                "source": ch or "YouTube", "published_text": rel,
                                "published": None, "via": "YouTube", "kw": [kw]})
                n += 1
            got += n
            STATUS["youtube:" + kw] = n
        except Exception as e:
            ERRORS.append("youtube [%s]: %s" % (kw, e))
    STATUS["youtube"] = got


# ---------- 4) تيليجرام (معاينة القنوات العامة) ----------
def fetch_telegram():
    got = 0
    for name, ch in TELEGRAM_CHANNELS:
        before, n = None, 0
        seen = set()
        for _ in range(TG_PAGES):
            try:
                page = get("https://t.me/s/%s%s" % (ch, "?before=%s" % before if before else ""))
            except Exception as e:
                ERRORS.append("telegram [%s]: %s" % (name, e))
                break
            ids = [int(x) for x in re.findall(r'data-post="[^/]+/(\d+)"', page)]
            if not ids:
                break
            posts = re.findall(r"tgme_widget_message_wrap.*?(?=tgme_widget_message_wrap|$)", page, re.S)
            for p in posts:
                txt_m = re.findall(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', p, re.S)
                text = strip_tags(txt_m[0]) if txt_m else ""
                if not text or not is_railway(text):
                    continue
                link = re.search(r'data-post="([^"]+)"', p)
                if not link or link.group(1) in seen:
                    continue
                seen.add(link.group(1))
                d = re.search(r'datetime="([^"]+)"', p)
                add("telegram", {"title": tg_snippet(text), "text": text,
                                 "url": "https://t.me/" + link.group(1), "source": name,
                                 "published": d.group(1) if d else None, "via": "Telegram",
                                 "kw": match_keywords(text) or ["السكة الحديد"]})
                n += 1
            before = min(ids)
        got += n
        STATUS["telegram:" + name] = n
    STATUS["telegram"] = got


def tg_snippet(text, width=170):
    """مقتطف حوالين أول كلمة عن السكة الحديد بدل أول الكلام"""
    low = text.lower()
    pos = -1
    for k in CORE_AR:
        i = low.find(k.lower())
        if i >= 0 and (pos < 0 or i < pos):
            pos = i
    if pos < 0 or pos < width:
        return text[:width]
    start = max(0, pos - 60)
    return "…" + text[start:start + width]


def dedupe(items, key="title"):
    seen, out = set(), []
    for it in items:
        k = norm_title(it.get(key, ""))
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


def merge_keywords(items):
    """يدمج الكلمة المفتاحية لو نفس الخبر جاي من أكتر من استعلام"""
    by = {}
    out = []
    for it in items:
        k = norm_title(it.get("title", ""))
        if k in by:
            tgt = by[k]
            for kw in it.get("kw", []):
                if kw not in tgt["kw"]:
                    tgt["kw"].append(kw)
            continue
        by[k] = it
        out.append(it)
    return out


def main():
    os.makedirs("data", exist_ok=True)
    fetch_google_news()
    fetch_direct_feeds()
    fetch_youtube()
    fetch_telegram()

    news = merge_keywords(dedupe(ITEMS["news"]))
    news.sort(key=lambda it: it.get("published") or "", reverse=True)
    yt = merge_keywords(dedupe(ITEMS["youtube"]))
    tg = merge_keywords(dedupe(ITEMS["telegram"], "text"))
    tg.sort(key=lambda it: it.get("published") or "", reverse=True)

    news_out, yt_out, tg_out = news[:180], yt[:60], tg[:60]
    data = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "keywords": KEYWORDS,
        "counts": {"news": len(news_out), "youtube": len(yt_out), "telegram": len(tg_out)},
        "source_status": STATUS,
        "errors": ERRORS,
        "news": news_out,
        "youtube": yt_out,
        "telegram": tg_out,
    }
    with open("data/news.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("counts:", data["counts"])
    print("status:", json.dumps(STATUS, ensure_ascii=False))
    print("errors:", ERRORS[:5])
    if sum(data["counts"].values()) == 0:
        sys.exit(2)


if __name__ == "__main__":
    main()
