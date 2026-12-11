"""Deep-research & auto-study engine (WS1).

Tiered by what's connected — always useful, never required:
  Tier 0 heuristic : phrasing/niche fit only (research.score_idea)
  Tier 1 RSS+import: competitor RSS/oEmbed polling (no key), CSV import
  Tier 2 API       : YouTube Data API competitor analytics (when connected)

Every output is provenance-labelled. Estimates are never dressed as facts.
"""
from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from collections import Counter

from .research import score_idea, _words

NS = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}


# ------------------------------------------------------------------ RSS ---
def parse_rss_xml(xml_text: str) -> list[dict]:
    """Parse a YouTube channel RSS/Atom feed (no API key needed).
    Returns [{external_id, title, url, published_at}]."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for entry in root.iter():
        if not entry.tag.endswith("entry"):
            continue
        def txt(tag: str) -> str:
            el = entry.find(f"atom:{tag}", NS)
            if el is None:
                el = entry.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        vid_el = entry.find("yt:videoId", NS)
        ext = (vid_el.text or "").strip() if vid_el is not None and vid_el.text else ""
        link = ""
        for l in entry.findall("atom:link", NS):
            if l.get("href"):
                link = l.get("href")
                break
        out.append({"external_id": ext or link, "title": txt("title"), "url": link,
                    "published_at": txt("published") or txt("updated")})
    return [v for v in out if v["external_id"]]


def competitor_rss_url(channel_id_or_url: str) -> str:
    """Best-effort RSS URL from a channel URL/ID. YouTube RSS needs the UU
    uploads-playlist ID (UC… -> UU…) or a channel_id feed; we store whatever
    the user pastes and also accept a direct feed URL passthrough."""
    s = channel_id_or_url.strip()
    if s.endswith(".xml") or "feeds/videos.xml" in s:
        return s
    m = re.search(r"(UC[\w-]{22,})", s)
    if m:
        uc = m.group(1)
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={uc}"
    return s


def poll_competitor_rss(store, competitor: dict, timeout: float = 20.0) -> dict:
    """Fetch + store a competitor's RSS feed. Returns summary; never raises."""
    import httpx
    url = competitor.get("rss_url") or competitor_rss_url(competitor.get("channel_url", ""))
    if not url:
        return {"ok": False, "error": "no RSS/URL configured for competitor", "competitor_id": competitor["id"]}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 AutonomousYouTubeStudio"}) as c:
            r = c.get(url)
            r.raise_for_status()
            videos = parse_rss_xml(r.text)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "competitor_id": competitor["id"]}
    for v in videos:
        store.upsert_competitor_video(competitor["id"], v["external_id"], v["title"], v["url"],
                                      v["published_at"], {"source": "rss", "feed_url": url})
    return {"ok": True, "competitor_id": competitor["id"], "videos_seen": len(videos), "feed_url": url}


# ----------------------------------------------------------------- CSV ----
def parse_import_csv(text: str) -> list[dict]:
    """Flexible CSV import: recognises common YouTube Studio / vidIQ-ish headers
    (title, views, likes, comments, date, url) case-insensitively."""
    rows = []
    try:
        reader = csv.DictReader(io.StringIO(text))
    except Exception:
        return rows
    if not reader.fieldnames:
        return rows
    norm = {fn: re.sub(r"[^a-z0-9]", "", fn.lower()) for fn in reader.fieldnames if fn}
    def pick(row, *names):
        for n in names:
            key = next((k for k, v in norm.items() if v == n), None)
            if key and row.get(key):
                return str(row[key]).strip()
        return ""
    def num(s):
        try:
            return float(str(s).replace(",", "").replace("%", ""))
        except Exception:
            return None
    for row in reader:
        title = pick(row, "title", "videotitle", "video")
        if not title:
            continue
        rows.append({
            "title": title,
            "url": pick(row, "url", "link", "videourl"),
            "published_at": pick(row, "date", "publishedat", "publishdate", "publish_date"),
            "views": num(pick(row, "views", "viewcount")),
            "likes": num(pick(row, "likes", "likecount")),
            "comments": num(pick(row, "comments", "commentcount")),
            "ctr_percent": num(pick(row, "ctr", "impressionsclickthroughrate")),
            "avg_view_duration_sec": num(pick(row, "avgviewduration", "averageduration")),
        })
    return rows


def import_competitor_csv(store, competitor_id: str, text: str) -> dict:
    rows = parse_import_csv(text)
    for r in rows:
        ext = r["url"] or r["title"]
        store.upsert_competitor_video(competitor_id, ext, r["title"], r["url"],
                                      r["published_at"], {"source": "csv-import", **r})
    return {"imported": len(rows), "competitor_id": competitor_id}


def import_own_metrics_csv(store, text: str) -> dict:
    """Match imported rows to local videos by title (exact, then substring)."""
    rows = parse_import_csv(text)
    videos = store.list_videos(limit=500)
    matched = 0
    for r in rows:
        target = None
        for v in videos:
            titles = [v.get("title") or "", v.get("topic") or ""]
            if r["title"].lower() == titles[0].lower() or r["title"].lower() in titles[1].lower():
                target = v
                break
        if target:
            store.add_snapshot(target["id"], "imported", r, source="csv-import")
            matched += 1
    return {"rows": len(rows), "matched_videos": matched}


# ------------------------------------------------------------ deep report -
def topic_clusters(videos: list[dict], top_n: int = 8) -> list[dict]:
    stop = {"the", "a", "an", "and", "of", "to", "in", "for", "how", "what", "why", "is", "are",
            "video", "videos", "with", "your", "you"}
    counts: Counter = Counter()
    for v in videos:
        for w in _words(v.get("title", "")):
            if len(w) > 3 and w not in stop:
                counts[w] += 1
    return [{"term": w, "videos": n} for w, n in counts.most_common(top_n)]


def competitor_velocity(videos: list[dict]) -> dict:
    """Views/day + breakout detection from imported metrics (raw.views +
    published_at). Breakout = a video at >3x its own channel's median
    views/day. Honest empty result when no metrics exist (RSS-only)."""
    from datetime import datetime, timezone
    def vpd(v):
        views = (v.get("raw") or {}).get("views")
        pub = v.get("published_at") or ""
        if views is None or not pub:
            return None
        try:
            dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_days = max(0.05, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)
            return float(views) / age_days
        except Exception:
            return None
    by_comp: dict[str, list[dict]] = {}
    for v in videos:
        by_comp.setdefault(v.get("competitor_id", "?"), []).append(v)
    breakouts, medians = [], {}
    for cid, vs in by_comp.items():
        vals = sorted(x for x in (vpd(v) for v in vs) if x is not None)
        if not vals:
            continue
        med = vals[len(vals) // 2]
        medians[cid] = round(med, 1)
        for v in vs:
            x = vpd(v)
            if x is not None and med > 0 and x > 3 * med:
                breakouts.append({"title": v.get("title", ""), "url": v.get("url", ""),
                                  "views_per_day": round(x, 1), "channel_median_vpd": round(med, 1),
                                  "multiple": round(x / med, 1)})
    return {"breakouts": sorted(breakouts, key=lambda b: -b["multiple"])[:10],
            "channel_median_vpd": medians,
            "has_metrics": bool(medians)}


_GENERIC = {"how", "why", "what", "works", "work", "explained", "beginners", "guide",
            "video", "videos", "story", "stories", "the", "a", "an", "and", "of", "to", "in",
            "for", "with", "your", "you", "is", "are", "does", "do", "can", "should"}


def _content_words(text: str) -> set[str]:
    return {w for w in _words(text) if len(w) > 2 and w not in _GENERIC}


def topic_phrases(videos: list[dict], top_n: int = 6) -> list[dict]:
    """Top recurring *phrases* (adjacent content-word pairs) in competitor titles —
    preserves the actual topic instead of collapsing titles to single words.
    Uses ORDERED tokens (research._words returns a set — order would scramble phrases)."""
    import re as _re
    counts: Counter = Counter()
    for v in videos:
        words = [w for w in _re.findall(r"[a-z0-9]+", (v.get("title", "") or "").lower())
                 if w not in _GENERIC]
        for a, b in zip(words, words[1:]):
            counts[f"{a} {b}"] += 1
    return [{"phrase": p, "videos": n} for p, n in counts.most_common(top_n)]


def deep_research_report(topic: str, niche: str, tier: str, competitor_videos: list[dict],
                         own_videos: list[dict] | None = None, target_minutes: float = 10.0) -> dict:
    """Tier-labelled research report (blueprint §6.4)."""
    base = score_idea(topic, niche, target_minutes)
    tw = _content_words(topic)
    related = [v for v in competitor_videos
               if len(tw & _content_words(v.get("title", ""))) >= 1]
    saturation = len(related)
    clusters = topic_clusters(competitor_videos)
    phrases = topic_phrases(competitor_videos)
    # Saturation only penalizes when competitors demonstrably cover the same
    # CONTENT words (generic template words like how/explained don't count).
    saturation_adj = -min(12, saturation * 1.0) if tier != "heuristic" else 0
    vel = competitor_velocity(competitor_videos)
    rel_breakouts = [b for b in vel["breakouts"] if tw & _content_words(b["title"])]
    breakout_adj = round(min(10.0, max((b["multiple"] for b in rel_breakouts), default=0) * 2.0), 1)
    # Own-history feedback: past videos on similar content-words that outperformed
    # (or trailed) the channel median adjust this topic's score.
    own_adj = 0.0
    own_note = ""
    try:
        perf = [v for v in (own_videos or []) if v.get("latest_views") is not None]
        if len(perf) >= 2:
            vals = sorted(v["latest_views"] for v in perf)
            med = vals[len(vals) // 2] or 0
            sim = [v for v in perf if tw & _content_words(v.get("title") or v.get("topic") or "")]
            if sim and med > 0:
                ratio = (sum(v["latest_views"] for v in sim) / len(sim)) / med
                if ratio >= 1.5:
                    own_adj, own_note = 6.0, f"your similar past videos averaged {ratio:.1f}x channel median views"
                elif ratio <= 0.5:
                    own_adj, own_note = -6.0, f"your similar past videos averaged {ratio:.1f}x channel median views (underperformed)"
    except Exception:
        own_adj, own_note = 0.0, ""
    total_adj = saturation_adj + breakout_adj + own_adj
    score = round(base["score"] + total_adj + (3 if saturation else 0), 1)
    unknowns = ["competitor view counts/velocity (needs API tier or repeated RSS observations)"]
    if tier == "heuristic":
        unknowns.append("competitor activity (no feed/import data yet)")
    return {
        "topic": topic, "niche": niche, "tier": tier,
        "score": max(0, min(100, score)),
        "verdict": "proceed" if score >= 55 else "weak — needs stronger angle",
        "heuristic": base,
        "evidence": {
            "competitor_videos_tracked": len(competitor_videos),
            "related_competitor_videos": saturation,
            "related_examples": [{"title": v.get("title", ""), "url": v.get("url", ""),
                                  "published_at": v.get("published_at", "")} for v in related[:5]],
            "topic_clusters": clusters,
            "topic_phrases": phrases,
            "breakouts": vel["breakouts"],
            "channel_median_views_per_day": vel["channel_median_vpd"],
            "own_channel_videos": len(own_videos or []),
            "own_history_adjustment": own_adj,
            "own_history_note": own_note,
        },
        "original_angle_hint": (f"Address '{topic}' through the strongest recurring phrase "
                                f"('{phrases[0]['phrase'] if phrases else (clusters[0]['term'] if clusters else 'your niche core')}') "
                                "with an angle competitors have not covered in their titles."),
        "unknowns": unknowns,
        "note": "Scores rank ideas for production; they are not view predictions.",
    }


def niche_discovery(seed_topics: list[str], niche: str, tier: str,
                    competitor_videos: list[dict]) -> list[dict]:
    ranked = []
    for t in seed_topics:
        r = deep_research_report(t, niche, tier, competitor_videos)
        ranked.append({"topic": t, "score": r["score"], "verdict": r["verdict"],
                       "related_competitor_videos": r["evidence"]["related_competitor_videos"],
                       "tier": tier, "report": r})
    return sorted(ranked, key=lambda x: x["score"], reverse=True)


def analyze_performance(videos: list[dict], snapshots: list[dict]) -> dict:
    """Rule-based auto-study of own-channel results (blueprint §11)."""
    by_video: dict[str, list[dict]] = {}
    for s in snapshots:
        by_video.setdefault(s["video_id"], []).append(s)
    rows = []
    for v in videos:
        snaps = by_video.get(v["id"], [])
        views = [s["metrics"].get("views") for s in snaps if s["metrics"].get("views") is not None]
        ctrs = [s["metrics"]["ctr_percent"] for s in snaps if s["metrics"].get("ctr_percent") is not None]
        durs = [s["metrics"]["avg_view_duration_sec"] for s in snaps
                if s["metrics"].get("avg_view_duration_sec") is not None]
        rows.append({"video_id": v["id"], "title": v.get("title") or v.get("topic"),
                     "status": v.get("status"), "quality_score": v.get("quality_score"),
                     "snapshots": len(snaps), "latest_views": views[-1] if views else None,
                     "latest_ctr_percent": ctrs[-1] if ctrs else None,
                     "latest_avg_view_duration_sec": durs[-1] if durs else None})
    with_views = [r for r in rows if r["latest_views"] is not None]
    insights = []
    if with_views:
        vals = sorted(r["latest_views"] for r in with_views)
        med = vals[len(vals) // 2]
        for r in with_views:
            ratio = r["latest_views"] / med if med else 0
            if ratio >= 2:
                insights.append(f"'{r['title']}' outperformed the channel median views 2x+ — study its topic/title/opening before replicating the pattern.")
            elif ratio <= 0.4 and med > 0:
                insights.append(f"'{r['title']}' lagged the median — check idea score, hook and packaging before blaming the niche.")
    for r in with_views:
        if r.get("latest_ctr_percent") is not None and r["latest_ctr_percent"] < 2.0:
            insights.append(f"'{r['title']}' CTR is low ({r['latest_ctr_percent']}%) — test new thumbnail/title packaging next experiment.")
        if r.get("latest_avg_view_duration_sec") is not None and r.get("latest_views"):
            insights.append(f"'{r['title']}' holds viewers {round(r['latest_avg_view_duration_sec'])}s avg — compare hook/opening against your median before replicating.")
    if not insights:
        insights.append("Not enough imported/API views data yet — import a YouTube Studio CSV in Analytics or connect the API; the study engine needs observations, not guesses.")
    return {"videos": rows, "insights": insights,
            "note": "Rule-based hypotheses from observed data; confirm with experiments before changing strategy."}
