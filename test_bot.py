"""Проверки без Telegram-токена и внешней сети."""

import logging
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock, patch

import httpx
from telegram import Update
from telegram.ext import ExtBot

import services
from bot import SafeFormatter, build_app, run_bot
from tracker import Diary, Profile, Totals

PLACE = dict(city="Москва", timezone="Europe/Moscow", latitude=55.75, longitude=37.62)
PROFILE = Profile(80, 184, 26, 45, **PLACE)


class StartupTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_local_polling(self):
        app = Mock()
        run_bot(app)
        app.run_polling.assert_called_once_with(allowed_updates=["message", "callback_query"])
        app.run_webhook.assert_not_called()

    @patch.dict(os.environ, {"RENDER_EXTERNAL_URL": "https://example.onrender.com/",
                             "PORT": "9876", "WEBHOOK_SECRET": "abc+/="}, clear=True)
    def test_render_webhook(self):
        app = Mock()
        run_bot(app)
        app.run_polling.assert_not_called()
        config = app.run_webhook.call_args.kwargs
        self.assertEqual(config["webhook_url"], "https://example.onrender.com/telegram")
        self.assertEqual(config["url_path"], "telegram")
        self.assertEqual(config["listen"], "0.0.0.0")
        self.assertEqual(config["port"], 9876)
        self.assertIn("callback_query", config["allowed_updates"])
        self.assertRegex(config["secret_token"], "^[a-f0-9]{64}$")

    @patch.dict(os.environ, {"RENDER_EXTERNAL_URL": "https://example.onrender.com"}, clear=True)
    def test_render_requires_secret(self):
        with self.assertRaisesRegex(SystemExit, "WEBHOOK_SECRET"):
            run_bot(Mock())


class DiaryTests(unittest.TestCase):
    def test_log_hides_token(self):
        token = "12345:dummy"
        record = logging.LogRecord("telegram", logging.ERROR, "", 1,
                                   "Invalid token %s", (token,), None)
        self.assertNotIn(token, SafeFormatter(token).format(record))

    def test_goals(self):
        self.assertEqual(PROFILE.calorie_goal, 2120)
        self.assertEqual(PROFILE.water_goal(None, 0), 2900)
        self.assertEqual(PROFILE.water_goal(25, 29), 2900)
        self.assertEqual(PROFILE.water_goal(25.1, 30), 3600)

    def test_storage_and_day_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/diary.sqlite3"
            db = Diary(path)
            db.save(1, PROFILE)
            day = date(2026, 1, 1)
            db.add(1, day, water=350)
            db.add(2, day, water=500)
            db.db.close()
            db = Diary(path)
            self.addCleanup(db.db.close)
            self.assertEqual(db.profile(1), PROFILE)
            history = db.history(1, day + timedelta(days=1))
            self.assertEqual(len(history), 7)
            self.assertEqual(history[day], Totals(water=350))
            self.assertEqual(history[day + timedelta(days=1)], Totals())


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(services._weather_cache, clear=True))
        self.enterContext(patch.dict(services._retry_at, clear=True))

    async def test_weather_fallback_cache_and_retry(self):
        now = datetime.now(timezone.utc)
        forecast = {"properties": {"timeseries": [
            {"time": (now - timedelta(hours=2)).isoformat(),
             "data": {"instant": {"details": {"air_temperature": 11}}}},
            {"time": now.isoformat(),
             "data": {"instant": {"details": {"air_temperature": 27}}}},
        ]}}
        primary = httpx.Request("GET", services.OPEN_METEO)
        backup = httpx.Request("GET", services.MET_NORWAY)
        responses = [
            httpx.Response(429, request=primary, headers={"Retry-After": "3600"}),
            httpx.Response(200, request=backup, json=forecast),
            httpx.Response(200, request=backup, json=forecast),
            httpx.Response(200, request=primary, json={"current": {"temperature_2m": 0}}),
        ]
        with patch.object(httpx.AsyncClient, "get", side_effect=responses) as get, \
                patch("services.monotonic", return_value=100) as clock, self.assertLogs(level="INFO"):
            self.assertEqual(await services.temperature(PROFILE), 27)
            self.assertEqual(await services.temperature(replace(PROFILE, weight=70)), 27)
            self.assertEqual(get.await_count, 2)
            clock.return_value += 1900
            self.assertEqual(await services.temperature(PROFILE), 27)
            clock.return_value += 1900
            self.assertEqual(await services.temperature(PROFILE), 0)
        self.assertEqual([call.args[0] for call in get.await_args_list],
                         [services.OPEN_METEO, services.MET_NORWAY, services.MET_NORWAY, services.OPEN_METEO])

    async def test_stale_forecast_is_ignored(self):
        point = {"time": "2000-01-01T00:00:00Z", "data": {"instant": {"details": {"air_temperature": 32}}}}
        with patch("services.get_json", side_effect=[None, {"properties": {"timeseries": [point]}}]):
            self.assertIsNone(await services.temperature(PROFILE))

    async def test_weather_error_logs_status_without_coordinates(self):
        request = httpx.Request("GET", "https://api.open-meteo.com/v1/forecast?latitude=55.75")
        response = httpx.Response(429, request=request)
        with patch.object(httpx.AsyncClient, "get", return_value=response):
            with self.assertLogs(level="WARNING") as logs:
                self.assertIsNone(await services.temperature(PROFILE))
        self.assertIn("api.open-meteo.com вернул HTTP 429", logs.output[0])
        self.assertNotIn("55.75", logs.output[0])

    async def test_unavailable_weather(self):
        with patch("services.get_json", return_value=None):
            self.assertEqual((await services.locate("Москва"))["timezone"], "UTC")
            self.assertIsNone(await services.temperature(PROFILE))
        with patch("services.get_json", return_value={}):
            self.assertIsNone(await services.locate("опечатка"))

    async def test_food_lookup(self):
        item = {"product_name": "Шоколад", "nutriments": {"energy-kcal_100g": "539"}}
        with patch("services.get_json", return_value={"product": item}) as request:
            self.assertEqual(await services.find_food("Банан"), ("банан", 89))
            request.assert_not_called()
            self.assertEqual(await services.find_food("3017620422003"), ("Шоколад", 539))
        with patch("services.get_json", return_value={"products": [item]}):
            self.assertIsNone(await services.find_food("молоко"))
            self.assertEqual(await services.find_food("шоколад"), ("Шоколад", 539))


class DialogTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.diary = Diary(":memory:")
        self.addCleanup(self.diary.db.close)
        self.app = build_app("12345:test", self.diary)
        self.enterContext(patch.object(ExtBot, "get_me"))
        self.send = self.enterContext(patch.object(ExtBot, "send_message"))
        self.enterContext(patch.object(ExtBot, "edit_message_reply_markup"))
        self.photo = self.enterContext(patch.object(ExtBot, "send_photo"))
        self.enterContext(patch("services.locate", return_value=PLACE))
        self.enterContext(patch("services.temperature", return_value=26))
        await self.app.initialize()
        self.addAsyncCleanup(self.app.shutdown)

    async def say(self, text, uid=1):
        update = Update.de_json({"update_id": 1, "message": {
            "message_id": 1, "date": 1, "text": text,
            "chat": {"id": uid, "type": "private"},
            "from": {"id": uid, "is_bot": False, "first_name": "Test"},
        }}, self.app.bot)
        self.send.reset_mock()
        await self.app.process_update(update)
        if text == "/chart":
            self.photo.assert_awaited_once()
            return self.photo.await_args.kwargs["photo"]
        self.send.assert_awaited_once()
        return self.send.await_args.kwargs["text"]

    async def test_full_day(self):
        self.assertIn("/set_profile", await self.say("/log_water 200"))
        for text in ("/set_profile", "80", "184", "26", "45", "Москва"):
            await self.say(text)
        self.assertIn("3400 мл", await self.say("авто"))
        self.assertIn("3150 мл", await self.say("/log_water 250"))
        self.assertIn("89 ккал", await self.say("/log_food банан"))
        self.assertIn("133,5 ккал", await self.say("150"))
        self.assertIn("300 ккал", await self.say("/log_workout бег 30"))
        report = await self.say("/check_progress")
        for value in ("250 из 3600 мл", "3350 мл", "-166,5 из 2120", "2286,5 ккал"):
            self.assertIn(value, report)
        self.assertIn("яблоко", await self.say("/recommend"))
        self.assertTrue((await self.say("/chart")).read().startswith(b"\x89PNG"))

    async def test_input_and_cancel(self):
        self.diary.save(1, PROFILE)
        await self.say("/log_water")
        self.assertIn("целое", await self.say("-5"))
        await self.say("200")
        await self.say("/log_food банан")
        self.assertIn("число", await self.say("nan"))
        await self.say("/cancel")
        await self.say("150")
        await self.say("/set_profile")
        await self.say("70,5")
        await self.say("/cancel")
        self.assertEqual(self.diary.profile(1), PROFILE)
        self.assertEqual(self.diary.totals(1, PROFILE.today()), Totals(water=200))

    async def test_manual_food_target_and_two_users(self):
        for text in ("/set_profile", "80", "184", "26", "45", "Москва"):
            await self.say(text)
        self.assertIn("2500 ккал", await self.say("2500"))
        with patch("services.find_food", return_value=None):
            await self.say("/log_food суп")
        self.assertIn("/set_profile", await self.say("150", uid=2))
        await self.say("40,5")
        self.assertIn("81 ккал", await self.say("200"))
        await self.say("/log_workout силовая тренировка 15")
        self.assertIn("+200 мл", await self.say("/log_workout ходьба 15"))
        self.assertEqual(self.diary.totals(1, PROFILE.today()), Totals(eaten=81, burned=150, minutes=30))
