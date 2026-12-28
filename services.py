"""Погода и поиск продуктов без дополнительных ключей API."""

import logging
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


async def get_json(url, **params):
    try:
        async with httpx.AsyncClient(timeout=5, headers={
            "User-Agent": "HealthyBot/1.0 (https://github.com/Kuliakin/healty-bot)"
        }) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict):
                return data
    except httpx.HTTPStatusError as error:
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


async def temperature(profile: Profile) -> float | None:
    if profile.latitude is None:
        return None
    data = await get_json("https://api.open-meteo.com/v1/forecast",
                          latitude=profile.latitude, longitude=profile.longitude,
                          current="temperature_2m")
    try:
        return float(data["current"]["temperature_2m"])
    except (KeyError, TypeError, ValueError):
        return None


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
