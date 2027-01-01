import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

TM_API_KEY = os.getenv("TM_API_KEY", "").strip()
CHI_TZ = ZoneInfo("America/Chicago")


def map_neighborhood(venue_name: str) -> str:
    v = venue_name.lower()
    if any(k in v for k in ["sylvee", "high noon", "garver", "barrymore"]):
        return "East Side / E. Wash"
    if any(k in v for k in ["orpheum", "majestic", "overture", "comedy on state", "genna"]):
        return "Capitol Square"
    if any(k in v for k in ["kohl", "memorial union", "terrace", "camp randall"]):
        return "Campus"
    if any(k in v for k in ["village green", "oregon"]):
        return "Near South / Oregon"
    return "Downtown / Square"


def fetch_ticketmaster_madison() -> list[dict]:
    if not TM_API_KEY:
        print("[Ticketmaster] TM_API_KEY not set; skipping.")
        return []

    today_str = datetime.now(CHI_TZ).strftime("%Y-%m-%d")
    url = "https://app.ticketmaster.com/discovery/v2/events.json"
    params = {
        "apikey": TM_API_KEY,
        "city": "Madison",
        "stateCode": "WI",
        "localStartDateTime": f"{today_str}T00:00:00",
        "localEndDateTime": f"{today_str}T23:59:59",
        "size": 50,
    }

    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        print(f"[Ticketmaster] Error: {exc}")
        return []

    events = []
    for item in data.get("_embedded", {}).get("events", []):
        venues = item.get("_embedded", {}).get("venues", [])
        venue_name = venues[0].get("name", "Madison Venue") if venues else "Madison Venue"
        local_time = item.get("dates", {}).get("start", {}).get("localTime", "20:00:00")
        prices = item.get("priceRanges", [])
        min_price = prices[0].get("min") if prices else None
        price_label = f"${int(min_price)}+" if min_price is not None else "Check site"

        events.append({
            "id": f"tm-{item['id']}",
            "title": item.get("name", "Untitled Event"),
            "venue": venue_name,
            "neighborhood": map_neighborhood(venue_name),
            "startTime": local_time[:5],
            "endTime": None,
            "price": price_label,
            "vibe": ["live-music"],
            "source": "Ticketmaster",
            "url": item.get("url", ""),
        })
    return events


def fetch_608today() -> list[dict]:
    url = "https://608today.6amcity.com/events"
    headers = {"User-Agent": "MadisonTonightAggregator/1.0"}
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
    except Exception as exc:
        print(f"[608today] Error: {exc}")
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    events = []
    seen_titles = set()

    for card in soup.select("article, .event-card, [class*='EventCard']"):
        title_el = card.select_one("h2, h3, a[href*='/events/']")
        if not title_el:
            continue
        title = title_el.get_text(" ", strip=True)
        if not title or title.lower() in seen_titles:
            continue
        seen_titles.add(title.lower())

        href = title_el.get("href", "") if title_el.name == "a" else ""
        full_url = href if href.startswith("http") else f"https://608today.6amcity.com{href}" if href else ""

        events.append({
            "id": f"608-{abs(hash(title)) % 10_000_000}",
            "title": title,
            "venue": "See details",
            "neighborhood": "Downtown / Square",
            "startTime": "19:00",
            "endTime": None,
            "price": "Check site",
            "vibe": ["live-music"],
            "source": "608today",
            "url": full_url,
        })
    return events


def deduplicate(events: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for ev in events:
        key = (ev["title"].lower().strip()[:30], ev["venue"].lower().strip())
        if key not in seen:
            seen.add(key)
            unique.append(ev)
    return unique


def main() -> None:
    combined = []
    combined.extend(fetch_ticketmaster_madison())
    combined.extend(fetch_608today())
    clean = deduplicate(combined)

    payload = {
        "updatedAt": datetime.now(CHI_TZ).isoformat(),
        "count": len(clean),
        "events": clean,
    }
    with open("madison_events.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Wrote {len(clean)} events to madison_events.json")


if __name__ == "__main__":
    main()
