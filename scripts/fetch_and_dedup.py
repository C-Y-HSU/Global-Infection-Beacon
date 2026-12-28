import hashlib
import json
import re
from datetime import datetime, timezone, timedelta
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


def normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    return urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", ""))


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def make_fingerprint(region: str, title: str) -> str:
    key = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", title.lower())
    return hashlib.sha1(f"{region}:{key[:60]}".encode("utf-8")).hexdigest()[:12]


def matches_keywords(text: str, keywords: list[str]) -> bool:
    low = text.lower()
    return any(kw.lower() in low for kw in keywords)


def is_noisy_link(url: str, title: str) -> bool:
    path_low = urlparse(url).path.lower()
    if path_low.endswith(BLOCKED_EXTS):
        return True
    if OLD_YEAR_PATTERN.search(f"{title} {path_low}"):
        return True
    return False


def fetch_rss(source: dict, keywords: list[str]) -> list[dict]:
    items = []
    feed = feedparser.parse(source["url"])
    for entry in feed.entries[:25]:
        title = clean_text(getattr(entry, "title", ""))
        summary = clean_text(BeautifulSoup(getattr(entry, "summary", ""), "html.parser").get_text())
        link = normalize_url(getattr(entry, "link", source["url"]))
        if not title or is_noisy_link(link, title):
            continue
        if matches_keywords(f"{title} {summary}", keywords):
            items.append({
                "region": source["region"],
                "source_name": source["name"],
                "cadence": source.get("cadence", "daily"),
                "title": title,
                "summary": summary[:400],
                "url": link,
                "published": clean_text(getattr(entry, "published", "")),
            })
    return items


def fetch_html_links(source: dict, keywords: list[str]) -> list[dict]:
    items = []
    resp = requests.get(source["url"], headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    seen_local = set()

    for a in soup.find_all("a", href=True):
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
        if matches_keywords(title, keywords):
            seen_local.add(norm_url)
            items.append({
                "region": source["region"],
                "source_name": source["name"],
                "cadence": source.get("cadence", "irregular"),
                "title": title[:200],
                "summary": "",
                "url": norm_url,
                "published": "",
            })
        if len(items) >= 15:
            break
    return items


def main():
    config = json.loads(Path("sources.json").read_text(encoding="utf-8"))
    keywords = config.get("keywords", [])
    raw_items = []
    errors = []

    for src in config.get("sources", []):
        try:
            if src.get("type") == "rss":
                raw_items.extend(fetch_rss(src, keywords))
            else:
                raw_items.extend(fetch_html_links(src, keywords))
        except Exception as e:
            errors.append(f"{src['region']} {src['name']}: {e}")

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
                "cadence": item["cadence"],
                "published": item["published"],
                "sources": [item["source_name"]],
            }
        else:
            if item["source_name"] not in grouped[fp]["sources"]:
                grouped[fp]["sources"].append(item["source_name"])

    candidates = []
    for g in grouped.values():
        g["independent_sources"] = len(g["sources"])
        candidates.append(g)

    out = {
        "fetched_at": datetime.now(TST).strftime("%Y-%m-%d %H:%M TST"),
        "errors": errors,
        "count": len(candidates),
        "candidates": candidates[:30],
    }

    Path("data").mkdir(exist_ok=True)
    Path("data/raw_candidates.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"完成抓取：{len(candidates)} 筆去重候選，錯誤 {len(errors)} 筆")


if __name__ == "__main__":
    main()
