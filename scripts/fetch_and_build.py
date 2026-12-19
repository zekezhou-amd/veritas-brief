#!/usr/bin/env python3
"""
VERITAS 全球情报 — 自动多源抓取与对比脚本
- 按信源均衡轮询抽样，确保全部 7 个国际/财经/科技源都能送入 AI 对比
- 覆盖 trade / macro / tech / climate / geopolitics 五大领域（8-10 条）
- 严格过滤娱乐八卦、体育转会与无意义肥皂新闻
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo

TZ_LA = ZoneInfo("America/Los_Angeles")
USER_AGENT = "VERITAS-GlobalBrief/1.0 (+https://github.com/)"

FEEDS = [
    {"name": "BBC World", "type": "国际公共媒体", "domain_hint": "geopolitics", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"name": "Al Jazeera", "type": "中东与全球视角", "domain_hint": "geopolitics", "url": "https://www.aljazeera.com/xml/rss/all.xml"},
    {"name": "The Guardian World", "type": "国际主流媒体", "domain_hint": "geopolitics", "url": "https://www.theguardian.com/world/rss"},
    {"name": "DW World", "type": "欧洲公共媒体", "domain_hint": "geopolitics", "url": "https://rss.dw.com/rdf/rss-en-world"},
    {"name": "NPR World", "type": "美国公共媒体", "domain_hint": "geopolitics", "url": "https://feeds.npr.org/1004/rss.xml"},
    {"name": "CNBC World", "type": "国际财经", "domain_hint": "macro", "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100727362"},
    {"name": "TechCrunch", "type": "科技与产业", "domain_hint": "tech", "url": "https://techcrunch.com/feed/"},
]

NOISE_KEYWORDS = [
    "celebrity", "kardashian", "royal family", "prince harry", "meghan markle",
    "oscar", "grammy", "emmy", "red carpet", "box office", "movie review",
    "tv show", "netflix drama", "gossip", "dating", "breakup", "divorce",
    "fashion week", "horoscope", "zodiac", "recipe", "lifestyle", "wedding",
    "taylor swift", "pop star", "influencer", "tiktok trend", "viral video",
    "premier league", "nba", "nfl", "transfer rumor", "football match",
]

DOMAIN_KEYWORDS = {
    "trade": ["tariff", "trade", "export", "import", "wto", "sanction", "supply chain", "customs", "section 301", "quota"],
    "macro": ["fed", "federal reserve", "ecb", "interest rate", "inflation", "cpi", "gdp", "treasury", "bond", "central bank", "jobs report", "recession", "imf"],
    "tech": ["ai", "semiconductor", "chip", "nvidia", "tsmc", "openai", "google", "microsoft", "apple", "quantum", "cyber", "export control", "antitrust", "cloud", "data center"],
    "climate": ["climate", "cop", "emissions", "carbon", "oil", "opec", "renewable", "solar", "nuclear", "lng", "energy", "grid", "drought", "wildfire"],
    "geopolitics": ["war", "missile", "drone", "nato", "un ", "treaty", "ceasefire", "election", "parliament", "military", "border", "embassy", "summit", "defense", "navy", "sanctions"],
}

STOPWORDS = {
    "the", "and", "for", "with", "that", "from", "this", "have", "will", "into", "over",
    "after", "amid", "says", "said", "more", "than", "about", "what", "when", "where",
    "which", "their", "they", "been", "being", "could", "would", "should", "against",
    "under", "between", "through", "first", "years", "year", "world", "news", "report",
    "reports", "new", "top", "live", "updates", "how", "why", "who", "are", "was", "were",
    "has", "had", "not", "but", "out", "off", "his", "her", "its", "our", "you", "your",
}

def strip_html(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()

def is_noise(title: str, summary: str) -> bool:
    haystack = f"{title} {summary}".lower()
    return any(kw in haystack for kw in NOISE_KEYWORDS)

def classify_domain(title: str, summary: str, fallback: str = "geopolitics") -> str:
    haystack = f"{title} {summary}".lower()
    scores = {d: sum(1 for kw in kws if kw in haystack) for d, kws in DOMAIN_KEYWORDS.items()}
    best_domain, best_score = max(scores.items(), key=lambda x: x[1])
    return best_domain if best_score > 0 else fallback

def tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-Z]{4,}", text.lower()) if w not in STOPWORDS}

def fetch_url(url: str, timeout: int = 18) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()

def parse_rss(xml_bytes: bytes, source_meta: dict, limit: int = 18) -> list[dict]:
    items = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return items
    raw_items = (
        root.findall(".//item")
        or root.findall(".//{http://purl.org/rss/1.0/}item")
        or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    )
    for el in raw_items[:limit]:
        def get_text(*tags: str) -> str:
            for t in tags:
                node = el.find(t)
                if node is not None and node.text:
                    return node.text.strip()
            return ""
        title = strip_html(get_text("title", "{http://purl.org/rss/1.0/}title", "{http://www.w3.org/2005/Atom}title"))
        summary = strip_html(get_text("description", "{http://purl.org/rss/1.0/}description", "{http://www.w3.org/2005/Atom}summary"))
        link = get_text("link", "{http://purl.org/rss/1.0/}link")
        if not link:
            link_node = el.find("{http://www.w3.org/2005/Atom}link")
            if link_node is not None:
                link = link_node.attrib.get("href", "").strip()
        pub_date = get_text("pubDate", "{http://purl.org/dc/elements/1.1/}date", "{http://www.w3.org/2005/Atom}updated")
        if not title or not link or is_noise(title, summary):
            continue
        items.append({
            "source": source_meta["name"],
            "type": source_meta["type"],
            "title": title,
            "summary": summary[:220],
            "url": link,
            "pubDate": pub_date[:16] if pub_date else dt.datetime.now(TZ_LA).strftime("%Y-%m-%d"),
            "domain": classify_domain(title, summary, source_meta["domain_hint"]),
            "tokens": tokenize(f"{title} {summary}"),
        })
    return items

def balanced_sample(articles: list[dict], per_source: int = 6) -> list[dict]:
    """按信源均衡轮询抽取，避免后排财经/科技源被截断。"""
    by_source: dict[str, list[dict]] = {}
    for a in articles:
        by_source.setdefault(a["source"], []).append(a)
    selected: list[dict] = []
    for i in range(per_source):
        for src_list in by_source.values():
            if i < len(src_list):
                selected.append(src_list[i])
    return selected

def cluster_articles(articles: list[dict]) -> list[list[dict]]:
    clusters: list[list[dict]] = []
    for art in articles:
        placed = False
        for cluster in clusters:
            if art["source"] in {c["source"] for c in cluster}:
                continue
            rep_tokens = set().union(*(c["tokens"] for c in cluster))
            if len(art["tokens"] & rep_tokens) >= 3:
                cluster.append(art)
                placed = True
                break
        if not placed:
            clusters.append([art])
    multi = [c for c in clusters if len({x["source"] for x in c}) >= 2]
    multi.sort(key=lambda c: len(c), reverse=True)
    return multi[:10]

def synthesize_with_gemini(articles: list[dict], api_key: str) -> list[dict] | None:
    selected = balanced_sample(articles, per_source=6)
    compact = [
        {
            "source": a["source"],
            "type": a["type"],
            "domain": a["domain"],
            "title": a["title"],
            "summary": a["summary"][:160],
            "url": a["url"],
            "date": a["pubDate"],
        }
        for a in selected
    ]
    prompt = (
        "你是 VERITAS 全球情报台的主编。请从下面的多源国际新闻候选中："
        "1. 严格剔除娱乐八卦、皇室花边、体育比赛、鸡汤或无公共政策/商业/地缘价值的肥皂新闻。"
        "2. 挑选 8 到 10 个最重要的全球事件，尽可能均衡覆盖 trade（贸易关税）、macro（宏观央行）、"
        "tech（科技算力）、climate（气候能源）、geopolitics（地缘安全）五个分类（每个分类尽量 1–2 条，"
        "不要全部集中在 geopolitics）。核心地缘事件须至少 2 家信源交叉印证，重大财经/科技进展允许单源或双源呈现。"
        "3. 全部输出为简体中文 JSON 数组，每个对象包含 id, domain(trade|macro|tech|climate|geopolitics), "
        "date(YYYY-MM-DD), divergenceLevel(high|medium), divergenceScore(0-100), title, consensus, "
        "divergence, watchlist, nextDate, sources([{name,type,date,framing,claim,url}]，url必须原样复制候选中的真实URL)。\n"
        f"候选新闻：{json.dumps(compact, ensure_ascii=False)}"
    )
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=240) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(body["candidates"][0]["content"]["parts"][0]["text"].strip())
        if isinstance(parsed, list) and len(parsed) >= 2:
            return parsed
    except Exception as exc:
        print(f"[WARN] Gemini synthesis failed: {exc}", file=sys.stderr)
    return None

def fallback_build_stories(clusters: list[list[dict]], today: str) -> list[dict]:
    stories = []
    for idx, cluster in enumerate(clusters, start=1):
        lead = cluster[0]
        names = "、".join(a["source"] for a in cluster)
        stories.append({
            "id": f"auto-{today}-{idx}",
            "domain": lead["domain"],
            "date": today,
            "divergenceLevel": "high" if len(cluster) >= 3 else "medium",
            "divergenceScore": min(92, 55 + len(cluster) * 10),
            "title": lead["title"],
            "consensus": f"该事件已获 {names} 等 {len(cluster)} 家独立信源交叉报道。核心动态：{lead['summary'] or lead['title']}",
            "divergence": "当前为自动聚合模式（AI 合成超时或暂不可用，下轮将自动重试），请在下方直接对照各家原文摘要。",
            "watchlist": "建议点击各信源卡片核对一手原文更新。",
            "nextDate": "下轮自动刷新",
            "sources": [{"name": a["source"], "type": a["type"], "date": today, "framing": "一手报道对照", "claim": a["summary"] or a["title"], "url": a["url"]} for a in cluster],
        })
    return stories

def main() -> int:
    now_la = dt.datetime.now(TZ_LA)
    today_str = now_la.strftime("%Y-%m-%d")
    edition = "早间版 07:00" if now_la.hour < 14 else "晚间版 19:00"
    all_articles: list[dict] = []
    for feed in FEEDS:
        try:
            parsed = parse_rss(fetch_url(feed["url"]), feed)
            all_articles.extend(parsed)
            print(f"[OK] {feed['name']}: {len(parsed)}")
        except Exception as exc:
            print(f"[SKIP] {feed['name']}: {exc}", file=sys.stderr)
    if len(all_articles) < 4:
        return 0
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    stories = synthesize_with_gemini(all_articles, api_key) if api_key else None
    mode = "ai-synthesized" if stories else "rss-clustered"
    if not stories:
        clusters = cluster_articles(all_articles)
        if not clusters:
            return 0
        stories = fallback_build_stories(clusters, today_str)
    out = {
        "updatedAt": now_la.strftime("%Y-%m-%d %H:%M"),
        "timezone": "PT (美西时间)",
        "edition": edition,
        "mode": mode,
        "scannedArticles": len(all_articles),
        "stories": stories,
    }
    Path("data.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] {len(stories)} stories ({mode})")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
