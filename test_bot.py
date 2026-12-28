"""Проверки без Telegram-токена и внешней сети."""

import logging
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from telegram import Update
from telegram.ext import ExtBot

import services
from bot import SafeFormatter, build_app
from tracker import Diary, Profile, Totals

PLACE = dict(city="Москва", timezone="Europe/Moscow", latitude=55.75, longitude=37.62)
PROFILE = Profile(80, 184, 26, 45, **PLACE)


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
