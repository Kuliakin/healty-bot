"""Расчёты и дневник. Все даты в БД - местные даты пользователя."""

import sqlite3
from dataclasses import astuple, dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg


@dataclass(frozen=True)
class Profile:
    weight: float
    height: float
    age: int
    activity: int
    city: str
    timezone: str
    latitude: float | None
    longitude: float | None
    target: int | None = None

    def today(self) -> date:
        return datetime.now(ZoneInfo(self.timezone)).date()

    @property
    def calorie_goal(self) -> int:
        if self.target is not None:
            return self.target
        base = 10 * self.weight + 6.25 * self.height - 5 * self.age
        bonus = min(400, self.activity * 200 / 30)
        return round(base + bonus)

    def water_goal(self, temperature: float | None, minutes: int) -> int:
        heat = 500 if temperature is not None and temperature > 25 else 0
        return round(self.weight * 30) + self.activity // 30 * 500 + heat + extra_water(minutes)


def extra_water(minutes: int) -> int:
    return minutes // 30 * 200


# Приблизительный расход в ккал/мин для примеров из задания.
WORKOUTS = {
    "бег": 10, "ходьба": 4, "велосипед": 8, "плавание": 9,
    "йога": 3, "силовая": 6, "силовая тренировка": 6,
    "танцы": 5, "футбол": 9, "теннис": 7,
}


@dataclass(frozen=True)
class Totals:
    water: int = 0
    eaten: float = 0
    burned: int = 0
    minutes: int = 0

    @property
    def balance(self) -> float:
        return round(self.eaten - self.burned, 1)


class Diary:
    def __init__(self, path: str):
        self.postgres = path.startswith(("postgres://", "postgresql://"))
        self.path = path
        if self.postgres:
            self.db = psycopg.connect(path, autocommit=True, connect_timeout=10)
        else:
            self.db = sqlite3.connect(path, isolation_level=None)
        schema = """
            CREATE TABLE IF NOT EXISTS profiles (
                user_id BIGINT PRIMARY KEY,
                weight DOUBLE PRECISION, height DOUBLE PRECISION, age INTEGER, activity INTEGER,
                city TEXT, timezone TEXT, latitude DOUBLE PRECISION, longitude DOUBLE PRECISION, target INTEGER
            );
            CREATE TABLE IF NOT EXISTS entries (
                user_id BIGINT, day TEXT, name TEXT, grams DOUBLE PRECISION,
                water INTEGER, eaten DOUBLE PRECISION, burned INTEGER, minutes INTEGER
            );
            CREATE INDEX IF NOT EXISTS entries_by_day ON entries(user_id, day);
        """
        if self.postgres:
            self.db.execute(schema)
        else:
            self.db.executescript(schema)

    def _execute(self, sql, params):
        if self.postgres:
            if self.db.closed:
                self.db = psycopg.connect(self.path, autocommit=True, connect_timeout=10)
            sql = sql.replace("?", "%s")
        return self.db.execute(sql, params)

    def save(self, uid: int, profile: Profile):
        self._execute("""
            INSERT INTO profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (user_id) DO UPDATE SET
                weight=excluded.weight, height=excluded.height, age=excluded.age,
                activity=excluded.activity, city=excluded.city, timezone=excluded.timezone,
                latitude=excluded.latitude, longitude=excluded.longitude, target=excluded.target
        """, (uid, *astuple(profile)))

    def profile(self, uid: int) -> Profile | None:
        row = self._execute("SELECT * FROM profiles WHERE user_id = ?", (uid,)).fetchone()
        return Profile(*row[1:]) if row else None

    def add(self, uid: int, day: date, *, name="", grams=0, water=0, eaten=0, burned=0, minutes=0):
        self._execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (uid, day.isoformat(), name, grams, water, eaten, burned, minutes),
        )

    def history(self, uid: int, end: date, days: int = 7) -> dict[date, Totals]:
        start = end - timedelta(days=days - 1)
        rows = self._execute("""
            SELECT day, SUM(water), SUM(eaten), SUM(burned), SUM(minutes)
            FROM entries WHERE user_id = ? AND day BETWEEN ? AND ? GROUP BY day
        """, (uid, start.isoformat(), end.isoformat()))
        result = {start + timedelta(days=i): Totals() for i in range(days)}
        for day, water, eaten, burned, minutes in rows:
            result[date.fromisoformat(day)] = Totals(water, round(eaten, 1), burned, minutes)
        return result

    def totals(self, uid: int, day: date) -> Totals:
        return self.history(uid, day, 1)[day]
