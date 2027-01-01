import json
import re
from datetime import datetime
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

CHI_TZ = ZoneInfo("America/Chicago")

SOURCES = [
    ("608today", "https://6amcity.com/wi/madison/events"),
    ("Visit Madison", "https://www.visitmadison.com/events/"),
]

WEEKLY_RECURRING = {
    0: [
        ("Industry Night & Vinyl Spin", "Genna's Lounge", "Capitol Square", "20:00", "Free", ["live-music"]),
    ],
    1: [
        ("Trivia Night", "The Village Green", "Near South / Oregon", "19:30", "Free", ["trivia"]),
    ],
    2: [
        ("Open Mic & Acoustic Sets", "High Noon Saloon", "East Side / E. Wash", "20:00", "Check site", ["live-music"]),
    ],
    3: [
        ("Live Jazz & Cocktails", "Cafe Coda", "Atwood", "20:30", "Check site", ["live-music"]),
        ("Stand-Up Showcase", "Comedy on State", "Capitol Square", "20:00", "Check site", ["comedy"]),
    ],
    4: [
        ("Late Night Set", "Majestic Theatre", "Capitol Square", "21:00", "Check site", ["live-music"]),
    ],
    5: [
        ("Weekend Headliner", "The Sylvee", "East Side / E. Wash", "20:00", "Check site", ["live-music"]),
        ("Late Comedy Show", "Comedy on State", "Capitol Square", "21:45", "Check site", ["comedy"]),
    ],
    6: [
        ("Sunday Wind-Down Sessions", "Garver Feed Mill", "East Side / E. Wash", "17:00", "Free", ["live-music"]),
    ],
}

SKIP_TITLES = {
    "events", "all events", "submit an event", "calendar", "more events",
    "view all", "see all", "load more", "home", "newsletters", "advertise",
}


def map_neighborhood(venue_name: str) -> str:
    v = venue_name.lower()
    if any(k in v for k in ["sylvee", "high noon", "garver", "barrymore"]):
        return "East Side / E. Wash"
    if any(k in v for k in ["orpheum", "majestic", "overture", "comedy on state", "genna"]):
        return "Capitol Square"
    if any(k in v for k in ["kohl", "memorial union", "terrace", "camp randall"]):
        return "Campus"
    if any(k in v for k in ["village green", "oregon", "fitchburg"]):
        return "Near South / Oregon"
    if any(k in v for k in ["cafe coda", "atwood", "willy"]):
        return "Atwood"
    return "Downtown / Square"


def infer_vibe(title: str, description: str = "") -> list[str]:
    text = f"{title} {description}".lower()
    vibes = []
    if any(k in text for k in ["comedy", "stand-up", "improv", "laugh"]):
        vibes.append("comedy")
    if any(k in text for k in ["trivia", "quiz"]):
        vibes.append("trivia")
    if any(k in text for k in ["music", "concert", "jazz", "dj", "band", "live", "tour"]):
        vibes.append("live-music")
    return vibes or ["live-music"]


def parse_start_time(raw: str | None) -> str:
    if not raw:
        return "19:30"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(CHI_TZ)
        return dt.strftime("%H:%M")
    except ValueError:
        digits = raw.strip()
        return digits[:5] if len(digits) >= 5 and ":" in digits else "19:30"


def extract_json_ld_events(soup: BeautifulSoup, source_name: str, base_url: str, today_str: str) -> list[dict]:
    events = []
    scripts = soup.select("script[type='application/ld+json']")
    for script in scripts:
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        items = data if isinstance(data, list) else [data]
        expanded = []
        for entry in items:
            if isinstance(entry, dict) and isinstance(entry.get("@graph"), list):
                expanded.extend(entry["@graph"])
            else:
                expanded.append(entry)

        for obj in expanded:
            if not isinstance(obj, dict):
                continue
            if "event" not in str(obj.get("@type", "")).lower():
                continue
            start_raw = str(obj.get("startDate", ""))
            if today_str and start_raw and today_str not in start_raw:
                continue
            title = str(obj.get("name", "")).strip()
            if not title:
                continue
            loc = obj.get("location") if isinstance(obj.get("location"), dict) else {}
            venue_name = str(loc.get("name") or "See details").strip()
            events.append({
                "id": f"{source_name[:3].lower()}-{abs(hash(title + venue_name)) % 10_000_000}",
                "title": title,
                "venue": venue_name,
                "neighborhood": map_neighborhood(venue_name),
                "startTime": parse_start_time(start_raw),
                "endTime": None,
                "price": "Check site",
                "vibe": infer_vibe(title, str(obj.get("description") or "")),
                "source": source_name,
                "url": str(obj.get("url") or base_url).strip(),
            })

    print(f"[{source_name}] ld+json scripts: {len(scripts)}, matched today: {len(events)}")
    return events


def extract_event_links(soup: BeautifulSoup, source_name: str, base_url: str) -> list[dict]:
    events = []
    seen_urls = set()

    for a in soup.select("a[href]"):
        href = (a.get("href") or "").strip()
        if not re.search(r"/(events?|event)/[^/?#]+", href, re.I):
            continue
        full_url = urljoin(base_url, href)
        if full_url in seen_urls or full_url.rstrip("/") == base_url.rstrip("/"):
            continue

        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
        if len(title) < 5 or title.lower() in SKIP_TITLES:
            continue

        seen_urls.add(full_url)
        events.append({
            "id": f"{source_name[:3].lower()}-{abs(hash(full_url)) % 10_000_000}",
            "title": title[:120],
            "venue": "See details",
            "neighborhood": "Downtown / Square",
            "startTime": "19:30",
            "endTime": None,
            "price": "Check site",
            "vibe": infer_vibe(title),
            "source": source_name,
            "url": full_url,
        })
        if len(events) >= 20:
            break

    print(f"[{source_name}] link fallback extracted: {len(events)}")
    return events


def fetch_source(source_name: str, url: str, today_str: str) -> list[dict]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=20)
        print(f"[{source_name}] HTTP {resp.status_code} ({len(resp.text)} bytes) -> {url}")
        resp.raise_for_status()
    except Exception as exc:
        print(f"[{source_name}] Fetch failed: {exc}")
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    events = extract_json_ld_events(soup, source_name, url, today_str)
    if events:
        return events
    return extract_event_links(soup, source_name, url)


def fetch_recurring_tonight(now_chi: datetime) -> list[dict]:
    items = WEEKLY_RECURRING.get(now_chi.weekday(), [])
    return [
        {
            "id": f"rec-{now_chi.weekday()}-{idx}",
            "title": title,
            "venue": venue,
            "neighborhood": neighborhood,
            "startTime": start_time,
            "endTime": None,
            "price": price,
            "vibe": vibe,
            "source": "Weekly Guide",
            "url": "",
        }
        for idx, (title, venue, neighborhood, start_time, price, vibe) in enumerate(items)
    ]


def deduplicate(events: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for ev in events:
        key = (ev["title"].lower().strip()[:32], ev["venue"].lower().strip())
        if key not in seen:
            seen.add(key)
            unique.append(ev)
    return unique


def main() -> None:
    now_chi = datetime.now(CHI_TZ)
    today_str = now_chi.strftime("%Y-%m-%d")
    print(f"=== Running Madison Tonight scraper for {today_str} ({now_chi.strftime('%A')}) ===")

    combined = []
    for source_name, url in SOURCES:
        combined.extend(fetch_source(source_name, url, today_str))
    combined.extend(fetch_recurring_tonight(now_chi))

    clean = deduplicate(combined)
    payload = {
        "updatedAt": now_chi.isoformat(),
        "count": len(clean),
        "events": clean,
    }
    with open("madison_events.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"=== Wrote {len(clean)} total events to madison_events.json ===")


if __name__ == "__main__":
    main()
