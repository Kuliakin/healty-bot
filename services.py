"""Погода и поиск продуктов без дополнительных ключей API."""

import logging
import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from tracker import Profile

# Ориентировочная калорийность на 100 г съедобной части

FOODS = {
    "банан": 89, "яблоко": 52, "апельсин": 47, "груша": 57, "клубника": 32,
    "арбуз": 30, "ананас": 50, "авокадо": 160, "огурец": 15, "помидор": 18,
    "морковь": 41, "капуста": 25, "рис варёный": 130, "гречка варёная": 92,
    "куриная грудка запечённая": 165, "яйцо варёное": 155, "миндаль": 579,
}
ALIASES = {
    "бананы": "банан", "banana": "банан", "яблоки": "яблоко", "apple": "яблоко",
    "томат": "помидор", "рис": "рис варёный", "гречка": "гречка варёная",
    "яйцо": "яйцо варёное", "куриная грудка": "куриная грудка запечённая",
}
OFF = "https://world.openfoodfacts.org"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
MET_NORWAY = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
_retry_at = {}
_weather_cache = {}


def seconds_until(header, default):
    """Retry-After бывает числом секунд или датой HTTP. Expires всегда дата."""
    if not header:
        return default
    try:
        if header.isdecimal():
            return int(header)
        return max(0, (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return default


async def get_json(url, *, response_headers=None, **params):
    if monotonic() < _retry_at.get(url, 0):
        return None
    try:
        async with httpx.AsyncClient(timeout=5, headers={
            "User-Agent": "HealthyBot/1.0 (https://github.com/Kuliakin/healty-bot)"
        }) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            if response_headers is not None:
                response_headers.update(response.headers)
            data = response.json()
            if isinstance(data, dict):
                return data
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 429 and url in (OPEN_METEO, MET_NORWAY):
            delay = seconds_until(error.response.headers.get("Retry-After"), 900)
            _retry_at[url] = monotonic() + delay
        logging.warning("Сервис %s вернул HTTP %d", httpx.URL(url).host, error.response.status_code)
    except (httpx.RequestError, ValueError) as error:
        logging.warning("Сервис %s недоступен (%s)", httpx.URL(url).host, type(error).__name__)
    return None


async def locate(city: str) -> dict | None:
    data = await get_json("https://geocoding-api.open-meteo.com/v1/search",
                          name=city, language="ru", count=1)
    if data is not None and not data.get("results"):
        return None  # Город не найден, можно исправить опечатку.
    try:
        place = data["results"][0]
        ZoneInfo(place["timezone"])
        return dict(city=place["name"], timezone=place["timezone"],
                    latitude=float(place["latitude"]), longitude=float(place["longitude"]))
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError):
        return dict(city=city, timezone="UTC", latitude=None, longitude=None)


def read_temperature(data, *, forecast=False):
    try:
        if forecast:
            now = datetime.now(timezone.utc)
            series = data["properties"]["timeseries"]

            def distance(point):
                return abs((datetime.fromisoformat(point["time"]) - now).total_seconds())

            nearest = min(series, key=distance)
            if distance(nearest) > 3600:
                return None
            value = nearest["data"]["instant"]["details"]["air_temperature"]
        else:
            value = data["current"]["temperature_2m"]
        temp = float(value)
        return temp if math.isfinite(temp) else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


async def temperature(profile: Profile) -> float | None:
    if profile.latitude is None or profile.longitude is None:
        return None
    # Один прогноз на город для всех пользователей текущего процесса.
    coords = round(profile.latitude, 4), round(profile.longitude, 4)
    now = monotonic()
    cached = _weather_cache.get(coords)
    if cached and now < cached[0]:
        return cached[1]

    data = await get_json(OPEN_METEO, latitude=coords[0], longitude=coords[1],
                          current="temperature_2m")
    temp = read_temperature(data)
    ttl = 1800
    if temp is None:
        headers = {}
        data = await get_json(MET_NORWAY, lat=coords[0], lon=coords[1], response_headers=headers)
        temp = read_temperature(data, forecast=True)
        if temp is not None:
            ttl = max(ttl, seconds_until(headers.get("expires"), ttl))
            logging.info("Температура получена из прогноза MET Norway")
        else:
            ttl = 60
    for key, (expires, _) in list(_weather_cache.items()):
        if expires <= now:
            del _weather_cache[key]
    _weather_cache[coords] = (monotonic() + ttl, temp)
    return temp


async def find_food(query: str) -> tuple[str, float] | None:
    key = query.casefold()
    key = ALIASES.get(key, key)
    for name, kcal in FOODS.items():
        if key.replace("ё", "е") == name.replace("ё", "е"):
            return name, kcal

    fields = "product_name,product_name_ru,nutriments"
    barcode = query.isdecimal() and len(query) in (8, 12, 13, 14)
    if barcode:
        data = await get_json(f"{OFF}/api/v2/product/{query}.json", fields=fields)
        products = [(data or {}).get("product")]
    else:
        data = await get_json(f"{OFF}/cgi/search.pl", search_terms=query, search_simple=1,
                              action="process", json=1, fields=fields, page_size=10)
        products = (data or {}).get("products") or []

    for item in products:
        if not isinstance(item, dict):
            continue
        name = item.get("product_name_ru") or item.get("product_name")
        if not isinstance(name, str) or not name.strip():
            continue
        if not barcode and not all(word in name.casefold() for word in key.split()):
            continue
        try:
            kcal = float(item["nutriments"]["energy-kcal_100g"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= kcal <= 1000:
            return name.strip()[:120], kcal
    return None
