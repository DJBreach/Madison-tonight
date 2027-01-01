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
    ("Barrymore Theatre", "https://barrymorelive.com/"),
    ("Comedy on State", "https://www.madisoncomedy.com/"),
    ("Lola's", "https://www.lolasmadison.com/events"),
]

DEBUG_LD_JSON_SOURCES = {"Barrymore Theatre"}

NAV_BLOCKLIST = [
    "festivals and fairs", "concerts & live music", "farmers' markets",
    "saturday on the square", "theater & performing arts", "submit your event",
    "this weekend", "top event weekends", "tours and tastings", "all events",
    "view all", "see all", "learn more", "more info", "buy tickets", "tickets",
    "calendar", "newsletter", "home", "contact", "about", "menu", "search",
    "event calendar", "upcoming events", "madison events",
]

WEEKLY_RECURRING = {
    0: [
        ("Vinyl Spin & Cocktails", "Genna's Lounge", "Capitol Square", "20:00", "Free", ["live-music"], "https://www.gennaslounge.com/"),
        ("Monday Open Mic", "Comedy on State", "Capitol Square", "20:30", "Check site", ["comedy"], "https://www.madisoncomedy.com/"),
    ],
    1: [
        ("Pub Trivia Night", "The Village Green", "Near South / Oregon", "19:30", "Free", ["trivia"], ""),
        ("Tuesday Jazz Jam", "Cafe Coda", "Atwood", "20:00", "Check site", ["live-music"], "https://cafecoda.club/"),
    ],
    2: [
        ("Wednesday Stand-Up Open Mic", "Comedy on State", "Capitol Square", "20:30", "Check site", ["comedy"], "https://www.madisoncomedy.com/"),
        ("Live Music & Pints", "High Noon Saloon", "East Side / E. Wash", "20:00", "Check site", ["live-music"], "https://www.high-noon.com/"),
    ],
    3: [
        ("Live Jazz & Cocktails", "Cafe Coda", "Atwood", "20:30", "Check site", ["live-music"], "https://cafecoda.club/"),
        ("Stand-Up Showcase", "Comedy on State", "Capitol Square", "20:00", "Check site", ["comedy"], "https://www.madisoncomedy.com/"),
        ("Thursday Trivia", "Garver Feed Mill", "East Side / E. Wash", "19:00", "Free", ["trivia"], "https://garverfeedmill.com/"),
    ],
    4: [
        ("Friday Night Live Set", "Majestic Theatre", "Capitol Square", "21:00", "Check site", ["live-music"], "https://majesticmadison.com/"),
        ("Headliner Stand-Up", "Comedy on State", "Capitol Square", "20:00", "Check site", ["comedy"], "https://www.madisoncomedy.com/"),
    ],
    5: [
        ("Weekend Concert", "The Sylvee", "East Side / E. Wash", "20:00", "Check site", ["live-music"], "https://www.thesylvee.com/"),
        ("Late Comedy Show", "Comedy on State", "Capitol Square", "22:00", "Check site", ["comedy"], "https://www.madisoncomedy.com/"),
        ("Live Music", "Barrymore Theatre", "Atwood", "20:00", "Check site", ["live-music"], "https://barrymorelive.com/"),
    ],
    6: [
        ("Sunday Wind-Down Sessions", "Garver Feed Mill", "East Side / E. Wash", "17:00", "Free", ["live-music"], "https://garverfeedmill.com/"),
        ("Sunday Evening Jazz", "Cafe Coda", "Atwood", "19:00", "Check site", ["live-music"], "https://cafecoda.club/"),
    ],
}


def is_junk_title(title: str) -> bool:
    t = re.sub(r"\s+", " ", title).strip().lower()
    if len(t) < 6 or len(t) > 120:
        return True
    if any(bad in t for bad in NAV_BLOCKLIST):
        return True
    if re.match(r"^\d{4}\s", t):
        return True
    return False


def map_neighborhood(venue_name: str, source_name: str = "") -> str:
    v = f"{venue_name} {source_name}".lower()
    if any(k in v for k in ["sylvee", "high noon", "garver"]):
        return "East Side / E. Wash"
    if any(k in v for k in ["barrymore", "cafe coda", "atwood", "willy"]):
        return "Atwood"
    if any(k in v for k in ["lola"]):
        return "Northside"
    if any(k in v for k in ["orpheum", "majestic", "overture", "comedy on state", "genna"]):
        return "Capitol Square"
    if any(k in v for k in ["kohl", "memorial union", "terrace", "camp randall"]):
        return "Campus"
    if any(k in v for k in ["village green", "oregon", "fitchburg"]):
        return "Near South / Oregon"
    return "Downtown / Square"


def infer_vibe(title: str, description: str = "", source_name: str = "") -> list[str]:
    text = f"{title} {description} {source_name}".lower()
    vibes = []
    if any(k in text for k in ["comedy", "stand-up", "improv", "laugh"]):
        vibes.append("comedy")
    if any(k in text for k in ["trivia", "quiz"]):
        vibes.append("trivia")
    if any(k in text for k in ["music", "concert", "jazz", "dj", "band", "live", "tour", "show", "barrymore", "vinyl", "disco", "funk", "nye"]):
        vibes.append("live-music")
    return vibes or ["community"]


def parse_start_time(raw: str | None) -> str:
    if not raw:
        return "20:00"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(CHI_TZ)
        return dt.strftime("%H:%M")
    except ValueError:
        digits = raw.strip()
        return digits[:5] if len(digits) >= 5 and ":" in digits else "20:00"


def parse_12h_time(text: str) -> str:
    m = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)", text, re.I)
    if not m:
        return "20:00"
    hour, minute, ampm = int(m.group(1)), int(m.group(2)), m.group(3).upper()
    if ampm == "PM" and hour != 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}"


def extract_squarespace_events(soup: BeautifulSoup, source_name: str, base_url: str, now_chi: datetime) -> list[dict]:
    events = []
    today_iso = now_chi.strftime("%Y-%m-%d")
    today_long = now_chi.strftime("%B %-d, %Y") if hasattr(now_chi, "strftime") else ""
    today_short = f"{now_chi.strftime('%b')} {now_chi.day}, {now_chi.year}"
    today_full = f"{now_chi.strftime('%B')} {now_chi.day}, {now_chi.year}"

    cards = soup.select(".eventlist-event, article.eventlist-event")
    for card in cards:
        title_el = card.select_one(".eventlist-title-link, .eventlist-title")
        if not title_el:
            continue
        title = re.sub(r"\s+", " ", title_el.get_text(" ", strip=True)).strip()
        if not title:
            continue

        # Check date via <time datetime="YYYY-MM-DD"> first, then visible text
        matched_today = False
        time_tags = card.select("time[datetime]")
        for t in time_tags:
            if today_iso in (t.get("datetime") or ""):
                matched_today = True
                break

        card_meta_text = re.sub(r"\s+", " ", card.get_text(" ", strip=True))
        if not matched_today:
            if today_full in card_meta_text or today_short in card_meta_text:
                matched_today = True

        if not matched_today:
            continue

        href = title_el.get("href", "") if title_el.name == "a" else ""
        if not href:
            link_el = card.select_one("a.eventlist-title-link, a.eventlist-button")
            href = link_el.get("href", "") if link_el else ""
        full_url = urljoin(base_url, href) if href else base_url

        start_time_el = card.select_one(".event-time-localized-start, .eventlist-meta-time")
        start_raw = start_time_el.get_text(" ", strip=True) if start_time_el else card_meta_text
        start_hhmm = parse_12h_time(start_raw)

        desc_el = card.select_one(".eventlist-description")
        desc = desc_el.get_text(" ", strip=True) if desc_el else ""

        events.append({
            "id": f"lol-{abs(hash(title + today_iso)) % 10_000_000}",
            "title": title,
            "venue": "Lola's Hi/Lo Lounge",
            "neighborhood": map_neighborhood("Lola's", source_name),
            "startTime": start_hhmm,
            "endTime": None,
            "price": "Check site",
            "vibe": infer_vibe(title, desc, source_name),
            "source": source_name,
            "url": full_url,
        })

    print(f"[{source_name}] squarespace cards: {len(cards)}, matched today: {len(events)}")
    return events


def extract_json_ld_events(soup: BeautifulSoup, source_name: str, base_url: str, today_str: str) -> list[dict]:
    events = []
    scripts = soup.select("script[type='application/ld+json']")
    for idx, script in enumerate(scripts):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            if source_name in DEBUG_LD_JSON_SOURCES:
                print(f"[{source_name}] debug script #{idx}: invalid JSON")
            continue

        items = data if isinstance(data, list) else [data]
        expanded = []
        for entry in items:
            if isinstance(entry, dict) and isinstance(entry.get("@graph"), list):
                expanded.extend(entry["@graph"])
            else:
                expanded.append(entry)

        if source_name in DEBUG_LD_JSON_SOURCES:
            types = [str(o.get("@type")) for o in expanded if isinstance(o, dict)]
            sample_dates = [
                str(o.get("startDate")) for o in expanded
                if isinstance(o, dict) and o.get("startDate")
            ][:3]
            print(f"[{source_name}] debug script #{idx} @types={types[:5]} sample_startDates={sample_dates}")

        for obj in expanded:
            if not isinstance(obj, dict):
                continue
            if "event" not in str(obj.get("@type", "")).lower():
                continue
            start_raw = str(obj.get("startDate", ""))
            if today_str and start_raw and today_str not in start_raw:
                continue
            title = str(obj.get("name", "")).strip()
            if is_junk_title(title):
                continue
            loc = obj.get("location") if isinstance(obj.get("location"), dict) else {}
            venue_name = str(loc.get("name") or source_name).strip()
            events.append({
                "id": f"{source_name[:3].lower()}-{abs(hash(title + venue_name)) % 10_000_000}",
                "title": title,
                "venue": venue_name,
                "neighborhood": map_neighborhood(venue_name, source_name),
                "startTime": parse_start_time(start_raw),
                "endTime": None,
                "price": "Check site",
                "vibe": infer_vibe(title, str(obj.get("description") or ""), source_name),
                "source": source_name,
                "url": str(obj.get("url") or base_url).strip(),
            })

    print(f"[{source_name}] ld+json scripts: {len(scripts)}, matched today: {len(events)}")
    return events


def fetch_source(source_name: str, url: str, now_chi: datetime) -> list[dict]:
    today_str = now_chi.strftime("%Y-%m-%d")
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
    if source_name == "Lola's":
        return extract_squarespace_events(soup, source_name, url, now_chi)
    return extract_json_ld_events(soup, source_name, url, today_str)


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
            "url": url,
        }
        for idx, (title, venue, neighborhood, start_time, price, vibe, url) in enumerate(items)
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
        combined.extend(fetch_source(source_name, url, now_chi))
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
