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
import json
import re
import time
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
        _sv = (v.get("raw") or {}).get("velocity_per_day")
        if _sv is not None:
            try:
                return float(_sv)
            except Exception:
                pass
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
        med = vals[(len(vals) - 1) // 2]  # lower median: breakouts detectable with few videos/channel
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


FICTION_KEYWORDS = ("fiction", "story", "stories", "horror", "novel", "tale",
                    "sci-fi", "science fiction", "mystery", "comic", "fable")


def is_fiction_text(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in FICTION_KEYWORDS)


# motif banks keyed by niche keywords: (trigger words, subjects, places, moods)
_STORY_MOTIFS = [
    (("signal", "transmission", "broadcast", "static"),
     ["Whispering Signal", "Impossible Transmission", "Signal in the Static", "Last Broadcast"],
     ["Europa", "Deep Space", "the Kuiper Belt", "a Dead Zone of Space"]),
    (("spacecraft", "ship", "station", "vessel"),
     ["Abandoned Spacecraft", "Silent Station", "Derelict Ship", "Lost Colony Ship"],
     ["Proxima Centauri", "the Outer Rim", "an Uncharted System", "the Void"]),
    (("alien", "first contact", "civilization", "extraterrestrial"),
     ["First Contact", "The Unseen Arrival", "Visitors", "The Other Side"],
     ["a Forbidden Planet", "an Unknown Civilization", "the Far Shore"]),
    (("planet", "europa", "exoplanet", "world", "colony"),
     ["Forbidden Planet", "The Colony World", "Planet of Echoes"],
     ["Europa", "Kepler-442b", "an Unexplored Planet"]),
    (("artificial intelligence", " ai ", "machine", "android"),
     ["The Ship's AI", "The Machine That Dreamed", "Sentient Machine"],
     ["a Generation Ship", "the Mainframe Deep"]),
    (("time", "loop", "paradox"),
     ["The Time Loop", "Echoes of Tomorrow", "The Paradox Signal"],
     ["a Station Outside Time", "the Same Day, Again"]),
]
_STORY_ADJECTIVES = ["Whispering", "Silent", "Impossible", "Forgotten", "Hidden", "Fractured", "Frozen", "Burning"]
_STORY_PREMISES = [
    "A {subject} from {place} should not exist — and answering it may be the crew's last mistake.",
    "When {subject2} appears at {place}, a small crew discovers the universe has been waiting for them.",
    "No one was supposed to find {subject2} at {place}. What they bring back changes everything.",
    "At {place}, {subject2} holds a secret older than humanity — and it is waking up.",
]


# --- Orbit-of-Whispers creative brief engine (v2) --------------------------
STORY_TYPES = [
    {"key": "alien_planets", "label": "Mysterious Alien Planets",
     "discoveries": ["a landscape that changes overnight", "oceans that emit light from below the ice",
                     "an enormous object buried beneath the desert", "weather that reacts to the crew's presence",
                     "a forest where every organism points toward one location"],
     "impossible": "the landscape rearranges itself while we sleep"},
    {"key": "ancient_civilizations", "label": "Ancient Alien Civilizations",
     "discoveries": ["a perfectly preserved city with no inhabitants", "an underground temple still generating power",
                     "a machine that answers our ship's signals", "an artificial moon with an atmosphere inside"],
     "impossible": "a city that was built a million years before humans existed is still lit at night"},
    {"key": "unknown_life", "label": "Unknown Life and Alien Ecosystems",
     "discoveries": ["an ecosystem that moves as one organism", "creatures communicating through light patterns",
                     "a forest that grows toward our landing site", "life that photosynthesizes starlight"],
     "impossible": "the wildlife avoids a valley that our scans show is empty"},
    {"key": "lost_expeditions", "label": "Lost Space Expeditions",
     "discoveries": ["a research station that should not exist on this planet", "a distress call in a dead language",
                     "footprints in dust that has not been disturbed for a century", "a colony that received our messages decades before we sent them"],
     "impossible": "someone arrived on this planet before us — and left a warning"},
    {"key": "impossible_phenomena", "label": "Impossible Planetary Phenomena",
     "discoveries": ["a day that repeats until the crew notices", "shadows falling the wrong way at noon",
                     "gravity that changes with the weather", "a signal transmitted from beneath the entire planet"],
     "impossible": "time runs differently below the equator of this world"},
    {"key": "space_survival", "label": "Space Survival",
     "discoveries": ["a storm that hunts heat signatures", "an environment that dissolves equipment overnight",
                     "a canyon where every supply cache was already opened", "water that is drinkable only when the moons align"],
     "impossible": "the planet's night lasts long enough to freeze steel"},
    {"key": "cosmic_mysteries", "label": "Deep Space and Cosmic Mysteries",
     "discoveries": ["identical structures on three separate planets", "a signal repeating from a star that died a century ago",
                     "an object moving between planets against orbital mechanics", "constellations that rearrange around our position"],
     "impossible": "the same structure exists on every planet in this system"},
    {"key": "atmospheric_horror", "label": "Atmospheric Science-Fiction Horror",
     "discoveries": ["a colony where every camera recorded the same dream", "crew recordings of a voice none of them recognize",
                     "rooms that are larger inside than the ship that built them", "a silence so complete the suits record it as a signal"],
     "impossible": "something on this planet has been studying the expedition since landing"},
]
_PLANET_A = ["Keplar", "Vey", "Thal", "Orin", "Yss", "Khar", "Mer", "Tol", "Asha", "Vel", "Nor", "Zei"]
_PLANET_B = ["axis", "une", "ora", "ith", "ara", "oss", "ume", "ian", "esh", "ora"]
_PLANET_C = ["", " Prime", " Minor", " Deep", " Reach"]


def is_brief_channel(niche: str) -> bool:
    """Orbit-of-Whispers-style creative brief detection (astronaut + planet)."""
    t = (niche or "").lower()
    return ("astronaut" in t and "planet" in t) or len(niche or "") > 800


def brief_story_topic(brief: str, existing_topics=(), types_used=(), attempt: int = 0) -> dict:
    """Creative-director story generation from the channel brief: rotates the
    8 story types (least-used first), invents a new planet + central mystery
    with an explainable payoff, titles in first-person expedition voice.
    Deterministic per (brief, attempt, history)."""
    import hashlib as _hl
    existing = {(t or "").lower() for t in existing_topics}
    used = [str(x) for x in (types_used or [])]
    seed_src = f"{(brief or '')[:200]}|{attempt}|{len(existing)}|{','.join(used[-4:])}"
    seed = int(_hl.md5(seed_src.encode()).hexdigest()[:8], 16)
    counts = {t["key"]: used.count(t["key"]) for t in STORY_TYPES}
    min_count = min(counts.values()) if counts else 0
    candidates = [t for t in STORY_TYPES if counts.get(t["key"], 0) == min_count] or STORY_TYPES
    stype = candidates[seed % len(candidates)]
    for a in range(80):
        s2 = seed + a * 131
        pname = f"{_PLANET_A[s2 % len(_PLANET_A)]}{_PLANET_B[(s2 // 7) % len(_PLANET_B)]}{_PLANET_C[(s2 // 13) % len(_PLANET_C)]}"
        disc = stype["discoveries"][(s2 // 3) % len(stype["discoveries"])]
        imposs = stype["impossible"]
        title_patterns = [
            f"We Landed on a Planet Where {imposs}",
            f"The Astronaut Found {disc}",
            f"Something Was Following Our Expedition Across {pname}",
            f"We Discovered {disc.title()} on {pname}",
            f"{pname}: The Discovery Nobody Expected",
            f"Our Expedition to {pname} Found Something Impossible",
        ]
        title = title_patterns[a % len(title_patterns)]
        if title.lower() in existing or any(pname.lower() in e and disc[:18].lower() in e for e in existing if e):
            continue
        premise = (f"{stype['label']}. On {pname}, the crew discovers {disc}. "
                   f"The central mystery deepens with every examination — but the explanation, "
                   f"when it comes, makes every earlier clue fall into place.")
        return {"title": title[:95], "premise": premise, "fiction": True,
                "story_type": stype["key"], "planet": pname, "discovery": disc}
    return {"title": f"We Landed on {pname}", "premise": f"{stype['label']} on {pname}.",
            "fiction": True, "story_type": stype["key"], "planet": pname, "discovery": ""}


def niche_story_topic(niche: str, existing_topics=(), attempt: int = 0) -> dict:
    """Niche-native story title + premise (fully-auto topic creation).

    Deterministic composition from the channel niche's own themes — works
    with zero competitors configured. Fiction niches get an original story
    title/premise; other niches get a clean deep-dive topic. Deduped against
    existing topics (case-insensitive substring both ways).
    """
    import hashlib as _hl
    n = niche or ""
    nl = n.lower()
    existing = {(t or "").lower() for t in existing_topics}
    if not is_fiction_text(nl):
        theme = n.split(".")[0].strip()[:70] or "this niche"
        return {"title": f"Deep dive: {theme}", "premise": "", "fiction": False}
    subjects: list[str] = []
    places: list[str] = []
    for triggers, subs, pls in _STORY_MOTIFS:
        if any(t in nl for t in triggers):
            subjects += subs
            places += pls
    if not subjects:
        subjects = ["Hidden Signal", "Forgotten World", "Silent Mystery"]
    if not places:
        places = ["Deep Space", "an Uncharted World", "the Edge of the Map"]
    seed_src = f"{nl}|{attempt}|{len(existing)}"
    seed = int(_hl.md5(seed_src.encode()).hexdigest()[:8], 16)

    def _pick(lst, salt):
        return lst[(seed + salt * 2654435761 + attempt * 97) % len(lst)]

    candidates: list[tuple[str, str, str]] = []  # title, subject, place
    for a in range(60):
        subj = subjects[(seed + a * 7 + attempt) % len(subjects)]
        place = places[(seed // 3 + a * 11 + attempt) % len(places)]
        adj = _STORY_ADJECTIVES[(seed + a * 13) % len(_STORY_ADJECTIVES)]
        patterns = [
            f"{subj} from {place}",
            f"The {subj} of {place}",
            f"Last {subj.split()[-1]} at {place}",
            f"{subj}: {place}",
            f"The {adj} {subj.split()[-1]}",  # The Whispering Signal
        ]
        title = patterns[a % len(patterns)].strip()
        # de-dupe awkward repeats like "Signal from Signal ..."
        title = title.replace(" from Signal", " in the Static") if title.startswith("Signal from") else title
        candidates.append((title, subj, place))
    for title, subj, place in candidates:
        tl = title.lower()
        if any(tl in e or e in tl for e in existing if e):
            continue
        premise_t = _STORY_PREMISES[(seed + attempt) % len(_STORY_PREMISES)]
        premise = premise_t.format(subject=subj.lower(), subject2="the " + subj.lower(), place=place)
        return {"title": title, "premise": f"Original science-fiction story. {premise}", "fiction": True,
                "subject": subj, "place": place}
    # everything collided (shouldn't happen): numbered variant
    title = f"{candidates[0][0]} — Part {attempt + 2}" if candidates else "The Hidden Signal"
    return {"title": title, "premise": "An original science-fiction story of mystery and first contact.",
            "fiction": True, "subject": "Hidden Signal", "place": "Deep Space"}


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
                         own_videos: list[dict] | None = None, target_minutes: float = 10.0,
                         profile: dict | None = None) -> dict:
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
    # Learned ChannelProfile: words that historically overperform on THIS
    # channel (from real snapshots) adjust the score beyond the ±6 own-note.
    profile_adj = 0.0
    if profile:
        try:
            _tw = _content_words(topic)
            _strong = {str(w).lower() for w in (profile.get("strong_words") or [])}
            _weak = {str(w).lower() for w in (profile.get("weak_words") or [])}
            profile_adj = 4.0 * len(_tw & _strong) - 3.0 * len(_tw & _weak)
            profile_adj = max(-8.0, min(12.0, profile_adj))
        except Exception:
            profile_adj = 0.0
    total_adj = saturation_adj + breakout_adj + own_adj + profile_adj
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
            "profile_adjustment": profile_adj,
            "title_patterns": title_patterns(competitor_videos),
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


def _discovery_queries(niche: str) -> list[str]:
    nl = (niche or "").lower()
    queries = []
    for keys, q in ((("science fiction", "sci-fi"), "science fiction stories"),
                    (("horror",), "cosmic horror stories"),
                    (("mystery",), "mystery stories"),
                    (("comic", "graphic novel"), "dark comic stories"),
                    (("space", "planet", "alien"), "deep space mystery")):
        if any(k in nl for k in keys):
            queries.append(q)
    words = [w for w in re.findall(r"[a-z]{4,}", nl) if w not in _GENERIC]
    if words:
        queries.append(" ".join(words[:3]) + " stories")
    return list(dict.fromkeys(queries))[:3]


def discover_competitors(store, channel_id: str, niche: str, yt=None, max_new: int = 3) -> list[dict]:
    """Weekly auto-discovery via YouTube search (quota-guarded): find breakout
    channels in this niche, vet by subscribers/views, register top newcomers.
    Returns added competitor rows. Never raises."""
    added = []
    try:
        from .publishing import YouTubeProvider
        yt = yt or YouTubeProvider(store)
        if not yt.connected():
            return []
        if not YouTubeProvider.quota_ok(store, 700):
            store.log_event("discovery_skipped_quota", "Competitor discovery skipped: daily quota guard", channel_id=channel_id, actor="autopilot")
            return None  # None = skipped (caller must NOT stamp LAST_DISCOVERY)
        own_id = ""
        try:
            own_id = yt.own_channel_id()
        except Exception:
            own_id = ""
        existing_urls = {(c.get("channel_url") or "") for c in store.list_competitors(channel_id)}
        cand_ids: dict = {}
        for q in _discovery_queries(niche):
            for hit in yt.search_channels(q, max_results=10):
                cid = hit["channel_id"]
                if cid and cid != own_id and cid not in cand_ids:
                    cand_ids[cid] = hit.get("title", "")
        if not cand_ids:
            return []
        stats = yt.channel_stats(list(cand_ids.keys()))
        import math as _m
        ranked = sorted(stats.items(),
                        key=lambda kv: (_m.log10(kv[1].get("view_count", 0) + 1) + _m.log10(kv[1].get("subscribers", 0) + 1)),
                        reverse=True)
        for cid, st in ranked:
            if len(added) >= max_new:
                break
            url = f"https://www.youtube.com/channel/{cid}"
            if any(cid in u for u in existing_urls):
                continue
            row = store.add_competitor(channel_id, st.get("title") or cand_ids.get(cid, "Discovered channel"),
                                       channel_url=url,
                                       rss_url=f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                                       source="discovery")
            added.append(row)
            store.log_event("competitor_discovered",
                            f"Auto-discovered competitor: {row['name']} ({st.get('subscribers', 0):,} subs, {st.get('video_count', 0)} videos)",
                            channel_id=channel_id, actor="autopilot")
        return added
    except Exception as e:
        try:
            store.log_event("discovery_error", f"Competitor discovery failed: {e}", channel_id=channel_id, actor="autopilot")
        except Exception:
            pass
        return added


def refresh_competitor_stats(store, channel_id: str, yt=None, per_channel: int = 20) -> dict:
    """Pull real view counts for competitors' latest uploads (API tier) into
    competitor_videos.raw + time-series snapshots. Best-effort, quota-guarded."""
    out = {"competitors": 0, "videos_updated": 0}
    try:
        _last_ref = float(store.feature(f"LAST_COMPETITOR_REFRESH:{channel_id}", "0") or 0)
        if time.time() - _last_ref < 20 * 3600:
            return {"competitors": 0, "videos_updated": 0, "skipped": "fresh"}
    except Exception:
        pass
    try:
        from .publishing import YouTubeProvider
        yt = yt or YouTubeProvider(store)
        if not yt.connected() or not YouTubeProvider.quota_ok(store, 300):
            return out
        for comp in store.list_competitors(channel_id):
            url = comp.get("channel_url") or ""
            m = re.search(r"(UC[\w-]{20,})", url + " " + (comp.get("rss_url") or ""))
            if not m:
                continue
            cid = m.group(1)
            stats = yt.channel_stats([cid]).get(cid) or {}
            up = stats.get("uploads_playlist")
            if not up:
                continue
            ids = yt.fetch_uploads(up, max_results=per_channel)
            if not ids:
                continue
            pub = yt.fetch_public_video_stats(ids)
            out["competitors"] += 1
            for vid, st in pub.items():
                store.upsert_competitor_video(comp["id"], vid, st.get("title", ""),
                                              f"https://www.youtube.com/watch?v={vid}", st.get("published_at", ""),
                                              {"views": st.get("views"), "likes": st.get("likes"),
                                               "comments": st.get("comments"), "duration": st.get("duration"),
                                               "tags": st.get("tags"), "source": "youtube-api"})
                store.add_competitor_snapshot(comp["id"], vid, st.get("views", 0), st.get("likes", 0), st.get("comments", 0))
                out["videos_updated"] += 1
            # series velocity (views/day between first/last observation) into raw
            try:
                for _v in store.list_competitor_videos(channel_id):
                    if _v.get("competitor_id") != comp["id"]:
                        continue
                    _sv = store.competitor_video_velocity(_v["id"])
                    if _sv is not None:
                        store.upsert_competitor_video(comp["id"], _v["external_id"], _v.get("title", ""),
                                                      _v.get("url", ""), _v.get("published_at", ""),
                                                      {"velocity_per_day": round(_sv, 1), "source": "series-velocity"})
            except Exception:
                pass
        try:
            store.set_feature(f"LAST_COMPETITOR_REFRESH:{channel_id}", str(__import__("time").time()))
        except Exception:
            pass
        return out
    except Exception:
        return out


def compute_channel_profile(videos: list[dict], snapshots: list[dict]) -> dict:
    """Learned profile from REAL own-channel results: title words of
    overperformers (top quartile by latest views) vs underperformers.
    Persisted by the caller; consumed by deep_research_report scoring."""
    analysis = analyze_performance(videos, snapshots)
    rows = [r for r in analysis["videos"] if r.get("latest_views") is not None]
    profile = {"strong_words": [], "weak_words": [], "videos_analyzed": len(rows),
               "median_views": None, "best_runtime_bucket_min": None,
               "strong_ctr_words": [], "weak_ctr_words": [], "median_ctr_percent": None,
               "median_retention_pct": None}
    if len(rows) >= 3:
        vals = sorted(r["latest_views"] for r in rows)
        profile["median_views"] = vals[len(vals) // 2]
        top = rows[:max(1, len(rows) // 4)] if False else sorted(rows, key=lambda r: -r["latest_views"])[:max(1, len(rows) // 4)]
        bottom = sorted(rows, key=lambda r: r["latest_views"])[:max(1, len(rows) // 4)]
        from collections import Counter as _C
        top_words = _C(w for r in top for w in _content_words(r.get("title") or ""))
        bot_words = _C(w for r in bottom for w in _content_words(r.get("title") or ""))
        profile["strong_words"] = [w for w, n in top_words.most_common(12) if n >= 2 and bot_words.get(w, 0) == 0] or                                   [w for w, n in top_words.most_common(6)]
        profile["weak_words"] = [w for w, n in bot_words.most_common(12) if n >= 2 and top_words.get(w, 0) == 0]
        # runtime bucket with best avg-view-duration retention (from video durations)
        dur_by_id = {v["id"]: (v.get("duration_sec") or 0) for v in videos}
        buckets: dict = {}
        for r in rows:
            d = dur_by_id.get(r["video_id"], 0)
            avd = r.get("latest_avg_view_duration_sec")
            if d and avd:
                b = "short<5m" if d < 300 else ("mid5-10m" if d <= 600 else "long>10m")
                buckets.setdefault(b, []).append(avd / max(1.0, d))
        if buckets:
            profile["best_runtime_bucket_min"] = max(buckets, key=lambda b: sum(buckets[b]) / len(buckets[b]))
        # CTR-aware words: titles above median CTR vs below (packaging lessons)
        _ctr_rows = [r for r in rows if r.get("latest_ctr_percent") is not None]
        if len(_ctr_rows) >= 3:
            _cs = sorted(r["latest_ctr_percent"] for r in _ctr_rows)
            _med_ctr = _cs[len(_cs) // 2]
            profile["median_ctr_percent"] = _med_ctr
            _hi = [r for r in _ctr_rows if r["latest_ctr_percent"] >= _med_ctr]
            _lo = [r for r in _ctr_rows if r["latest_ctr_percent"] < 0.6 * _med_ctr]
            _hiw = _C(w for r in _hi for w in _content_words(r.get("title") or ""))
            _low = _C(w for r in _lo for w in _content_words(r.get("title") or ""))
            profile["strong_ctr_words"] = [w for w, n in _hiw.most_common(10) if _low.get(w, 0) == 0][:6]
            profile["weak_ctr_words"] = [w for w, n in _low.most_common(10) if _hiw.get(w, 0) == 0][:6]
        _rets = []
        for r in rows:
            _d = {v["id"]: (v.get("duration_sec") or 0) for v in videos}.get(r["video_id"], 0)
            if _d and r.get("latest_avg_view_duration_sec"):
                _rets.append(100 * r["latest_avg_view_duration_sec"] / _d)
        if _rets:
            _rets.sort()
            profile["median_retention_pct"] = round(_rets[len(_rets) // 2], 1)
        # Thumbnail variant attribution: avg CTR per variant (needs >=2 videos each)
        _var_ctr: dict = {}
        _meta_by_id = {v["id"]: (v.get("metadata") or {}) for v in videos}
        for r in rows:
            if r.get("latest_ctr_percent") is None:
                continue
            _var = (_meta_by_id.get(r["video_id"]) or {}).get("thumbnail_variant")
            if _var is not None:
                _var_ctr.setdefault(_var, []).append(r["latest_ctr_percent"])
        _vc = {k: sum(v) / len(v) for k, v in _var_ctr.items() if len(v) >= 2}
        profile["best_thumbnail_variant"] = max(_vc, key=_vc.get) if _vc else None
        profile["thumbnail_variant_ctr"] = {str(k): round(v, 2) for k, v in _vc.items()}
    return profile


def title_patterns(videos: list[dict]) -> dict:
    """Packaging patterns from competitor videos: how breakout titles differ
    from the median (length, digits, questions, curiosity words)."""
    if not videos:
        return {}
    def _feats(titles):
        if not titles:
            return {"count": 0}
        return {"count": len(titles),
                "avg_len": round(sum(len(t) for t in titles) / len(titles), 1),
                "digit_share": round(sum(1 for t in titles if any(c.isdigit() for c in t)) / len(titles), 2),
                "question_share": round(sum(1 for t in titles if "?" in t) / len(titles), 2),
                "curiosity_share": round(sum(1 for t in titles if any(w in t.lower() for w in
                    ("secret", "hidden", "never", "impossible", "last", "truth", "forbidden", "unknown"))) / len(titles), 2)}
    vel = competitor_velocity(videos)
    bo_titles = [b["title"] for b in vel.get("breakouts", [])]
    return {"breakouts": _feats(bo_titles), "all": _feats([v.get("title", "") for v in videos])}


def analyze_performance(videos: list[dict], snapshots: list[dict]) -> dict:
    """Rule-based auto-study of own-channel results (blueprint §11)."""
    by_video: dict[str, list[dict]] = {}
    for s in snapshots:
        by_video.setdefault(s["video_id"], []).append(s)
    rows = []
    for v in videos:
        snaps = sorted(by_video.get(v["id"], []), key=lambda s: s.get("created_at") or 0)
        views = [s["metrics"].get("views") for s in snaps if s["metrics"].get("views") is not None]
        ctrs = [s["metrics"]["ctr_percent"] for s in snaps if s["metrics"].get("ctr_percent") is not None]
        durs = [s["metrics"]["avg_view_duration_sec"] for s in snaps
                if s["metrics"].get("avg_view_duration_sec") is not None]
        _likes = [s["metrics"].get("likes") for s in snaps if s["metrics"].get("likes") is not None]
        rows.append({"video_id": v["id"], "title": v.get("title") or v.get("topic"),
                     "status": v.get("status"), "quality_score": v.get("quality_score"),
                     "snapshots": len(snaps), "latest_views": views[-1] if views else None,
                     "latest_likes": _likes[-1] if _likes else None,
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
