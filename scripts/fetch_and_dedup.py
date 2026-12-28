import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import feedparser
import requests
from bs4 import BeautifulSoup

TST = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; EpiRadarBot/1.0)",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8,ja;q=0.7,ko;q=0.6",
}
BLOCKED_EXTS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip")
OLD_YEAR_PATTERN = re.compile(r"\b(201\d|202[0-3])\b")
ISO_DATE_PATTERN = re.compile(r"\b(202\d[-/]\d{1,2}[-/]\d{1,2})\b")

NOISE_BLOCKLIST = (
    "nba", "湖人", "灰熊", "籃球", "棒球", "足球", "賽事", "比分", "季後賽", "奧運",
    "薪資", "調薪", "幼教", "勞動", "房價", "股票", "台股", "選舉", "文化標章", "觀光補助",
    "reaves", "lakers", "grizzlies", "box office", "movie", "concert",
    "クラスター計画", "産業クラスター", "メータークラスター", "cve-", "cvss", "脆弱性",
    "セキュリティ", "openshift", "kubernetes", "インフラ", "戦略産業", "勉強会", "株", "車",
)

EPI_SIGNAL_TERMS = (
    "疫情", "群聚", "確診", "通報", "檢疫", "隔離", "陽性", "死亡", "重症", "流行",
    "疫苗", "抗病毒", "疾管署", "cdc", "who", "感染管制", "院感", "呼吸道", "腸胃炎",
    "諾羅", "流感", "新冠", "covid", "rsv", "登革熱", "麻疹", "百日咳", "結核", "m痘",
    "猴痘", "mers", "不明肺炎", "sars", "ebola", "nipah", "outbreak", "cluster",
    "surveillance", "epidemic", "pandemic", "pathogen",
)

JP_MEDICAL_TERMS = (
    "感染", "患者", "発症", "病院", "保健所", "疫学", "ワクチン", "流行", "集団",
    "肺炎", "麻しん", "はしか", "ノロ", "インフルエンザ", "コロナ", "結核", "百日咳",
)


def normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    return urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", ""))


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def format_published_time(raw_pub: str) -> str:
    """盡量把 RSS/ISO 時間轉成台灣時間 YYYY-MM-DD HH:MM TST，失敗則保留原字串"""
    s = clean_text(raw_pub)
    if not s:
        return ""
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TST).strftime("%Y-%m-%d %H:%M TST")
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TST)
        return dt.astimezone(TST).strftime("%Y-%m-%d %H:%M TST")
    except Exception:
        pass
    m = ISO_DATE_PATTERN.search(s)
    if m:
        return m.group(1).replace("/", "-")
    return s[:32]


def extract_nearby_date(tag) -> str:
    """從連結外層列/卡片中找日期字串（若無則回傳空字串）"""
    container = tag.find_parent(["tr", "li", "article", "div"])
    if not container:
        return ""
    time_el = container.find("time")
    if time_el:
        dt_attr = time_el.get("datetime") or time_el.get_text()
        formatted = format_published_time(dt_attr)
        if formatted:
            return formatted
    txt = clean_text(container.get_text(" "))
    m = ISO_DATE_PATTERN.search(txt)
    if m:
        return m.group(1).replace("/", "-")
    return ""


def strip_news_publisher(title: str) -> tuple[str, str]:
    parts = title.rsplit(" - ", 1)
    if len(parts) == 2 and len(parts[1]) <= 30:
        return parts[0].strip(), parts[1].strip()
    return title.strip(), ""


def make_fingerprint(region: str, title: str) -> str:
    core, _ = strip_news_publisher(title)
    key = re.sub(r"[^a-z0-9\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", "", core.lower())
    return hashlib.sha1(f"{region}:{key[:50]}".encode("utf-8")).hexdigest()[:12]


def is_noisy_link(url: str, title: str) -> bool:
    path_low = urlparse(url).path.lower()
    if path_low.endswith(BLOCKED_EXTS):
        return True
    if OLD_YEAR_PATTERN.search(f"{title} {path_low}"):
        return True
    return False


def is_epi_relevant(title: str, summary: str, source_type: str, lang: str = "auto") -> bool:
    text = f"{title} {summary}".lower()
    if any(bad in text for bad in NOISE_BLOCKLIST):
        return False
    if source_type == "official":
        return True
    if lang == "ja":
        return any(term in text for term in JP_MEDICAL_TERMS)
    return any(term in text for term in EPI_SIGNAL_TERMS)


def fetch_rss(source: dict, source_type: str = "official") -> tuple[list[dict], int]:
    items = []
    feed = feedparser.parse(source["url"])
    limit = 6 if source_type == "news" else 20
    raw_entries = feed.entries[:limit]
    lang = source.get("lang", "auto")
    for entry in raw_entries:
        raw_title = clean_text(getattr(entry, "title", ""))
        summary = clean_text(BeautifulSoup(getattr(entry, "summary", ""), "html.parser").get_text())
        link = normalize_url(getattr(entry, "link", source["url"]))
        if not raw_title or is_noisy_link(link, raw_title):
            continue

        clean_title, publisher = strip_news_publisher(raw_title) if source_type == "news" else (raw_title, "")
        if not is_epi_relevant(clean_title, summary, source_type, lang=lang):
            continue

        raw_pub = getattr(entry, "published", "") or getattr(entry, "updated", "")
        published = format_published_time(raw_pub)
        source_label = f"{source['name']} ({publisher})" if publisher else source["name"]
        items.append({
            "region": source["region"],
            "source_name": source_label,
            "source_type": source_type,
            "lang": lang,
            "cadence": source.get("cadence", "daily"),
            "title": clean_title,
            "summary": summary[:400],
            "url": link,
            "published": published,
        })
    return items, len(raw_entries)


def fetch_html_links(source: dict, keywords: list[str]) -> tuple[list[dict], int]:
    items = []
    resp = requests.get(source["url"], headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    anchors = soup.find_all("a", href=True)
    seen_local = set()

    for a in anchors:
        title = clean_text(a.get_text())
        href = a["href"].strip()
        if len(title) < 8:
            continue
        if href.startswith("/"):
            base = f"{urlparse(source['url']).scheme}://{urlparse(source['url']).netloc}"
            href = base + href
        if not href.startswith("http"):
            continue
        norm_url = normalize_url(href)
        if norm_url in seen_local or is_noisy_link(norm_url, title):
            continue
        low = title.lower()
        if any(k.lower() in low for k in keywords) or any(t in low for t in EPI_SIGNAL_TERMS):
            seen_local.add(norm_url)
            items.append({
                "region": source["region"],
                "source_name": source["name"],
                "source_type": "official",
                "lang": source.get("lang", "auto"),
                "cadence": source.get("cadence", "irregular"),
                "title": title[:200],
                "summary": "",
                "url": norm_url,
                "published": extract_nearby_date(a),
            })
        if len(items) >= 5:
            break
    return items, len(anchors)


def fetch_who_don(source: dict) -> tuple[list[dict], int]:
    items = []
    resp = requests.get(source["url"], headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    anchors = soup.find_all("a", href=True)
    seen = set()

    for a in anchors:
        href = a["href"].strip()
        if "/emergencies/disease-outbreak-news/item/" not in href:
            continue
        if href.startswith("/"):
            href = "https://www.who.int" + href
        norm_url = normalize_url(href)
        if norm_url in seen:
            continue
        title = clean_text(a.get_text())
        if len(title) < 8:
            continue
        seen.add(norm_url)
        items.append({
            "region": source["region"],
            "source_name": source["name"],
            "source_type": "official",
            "lang": "en",
            "cadence": source.get("cadence", "daily"),
            "title": title[:200],
            "summary": "",
            "url": norm_url,
            "published": extract_nearby_date(a),
        })
        if len(items) >= 5:
            break
    return items, len(anchors)


def fetch_kdca_list(source: dict) -> tuple[list[dict], int]:
    items = []
    resp = requests.get(source["url"], headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    anchors = soup.select("table a, .board-list a, a[href*='artclView.do']")
    seen = set()

    for a in anchors:
        title = clean_text(a.get_text())
        href = a.get("href", "").strip()
        if len(title) < 8 or not href:
            continue
        if href.startswith("/"):
            href = "https://www.kdca.go.kr" + href
        elif not href.startswith("http"):
            continue
        norm_url = normalize_url(href)
        if norm_url in seen:
            continue
        seen.add(norm_url)
        items.append({
            "region": source["region"],
            "source_name": source["name"],
            "source_type": "official",
            "lang": "en",
            "cadence": source.get("cadence", "weekly"),
            "title": title[:200],
            "summary": "",
            "url": norm_url,
            "published": extract_nearby_date(a),
        })
        if len(items) >= 5:
            break
    return items, len(anchors)


def main():
    config = json.loads(Path("sources.json").read_text(encoding="utf-8"))
    keywords = config.get("keywords", [])
    raw_items = []
    errors = []

    for src in config.get("sources", []):
        before_len = len(raw_items)
        try:
            stype = src.get("type")
            if stype == "rss":
                got, seen_cnt = fetch_rss(src, source_type="official")
            elif stype == "who_don":
                got, seen_cnt = fetch_who_don(src)
            elif stype == "kdca_list":
                got, seen_cnt = fetch_kdca_list(src)
            else:
                got, seen_cnt = fetch_html_links(src, keywords)
            raw_items.extend(got)
            print(
                f"[官方] {src['region']} {src['name']} | 掃描={seen_cnt} 保留={len(got)} "
                f"| raw_items={before_len}->{len(raw_items)}"
            )
        except Exception as e:
            errors.append(f"[官方] {src['region']} {src['name']}: {e}")
            print(f"[官方-ERR] {src['region']} {src['name']}: {e}")

    for src in config.get("news_sources", []):
        before_len = len(raw_items)
        try:
            got, seen_cnt = fetch_rss(src, source_type="news")
            raw_items.extend(got)
            print(
                f"[新聞] {src['region']} {src['name']} | 掃描={seen_cnt} 保留={len(got)} "
                f"| raw_items={before_len}->{len(raw_items)}"
            )
        except Exception as e:
            errors.append(f"[新聞] {src['region']} {src['name']}: {e}")
            print(f"[新聞-ERR] {src['region']} {src['name']}: {e}")

    print("[DEBUG] raw_items 地區分布:", dict(Counter(x["region"] for x in raw_items)))

    grouped = {}
    for item in raw_items:
        fp = make_fingerprint(item["region"], item["title"])
        if fp not in grouped:
            grouped[fp] = {
                "id": fp,
                "region": item["region"],
                "title": item["title"],
                "summary": item["summary"],
                "url": item["url"],
                "source_type": item["source_type"],
                "lang": item["lang"],
                "cadence": item["cadence"],
                "published": item["published"],
                "sources": [item["source_name"]],
            }
        else:
            if item["source_name"] not in grouped[fp]["sources"]:
                grouped[fp]["sources"].append(item["source_name"])
            if item["source_type"] == "official":
                grouped[fp]["source_type"] = "official"
            if not grouped[fp].get("published") and item.get("published"):
                grouped[fp]["published"] = item["published"]

    print("[DEBUG] 去重後地區分布:", dict(Counter(x["region"] for x in grouped.values())))

    official_list = []
    news_list = []
    for g in grouped.values():
        g["independent_sources"] = len(g["sources"])
        if g["source_type"] == "official":
            official_list.append(g)
        else:
            news_list.append(g)

    candidates = official_list + news_list[:12]
    print("[DEBUG] 最終候選地區分布:", dict(Counter(x["region"] for x in candidates)))

    out = {
        "fetched_at": datetime.now(TST).strftime("%Y-%m-%d %H:%M TST"),
        "errors": errors,
        "official_count": len(official_list),
        "news_count": len(news_list[:12]),
        "count": len(candidates),
        "candidates": candidates,
    }

    Path("data").mkdir(exist_ok=True)
    Path("data/raw_candidates.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"完成抓取：官方 {len(official_list)} 筆、新聞 {len(news_list[:12])} 筆，錯誤 {len(errors)} 筆")


if __name__ == "__main__":
    main()
