"""Диалоги через настоящие обработчики Telegram с локальной заменой методов API."""

import unittest
from unittest.mock import patch

from telegram import Message, Update
from telegram.ext import ExtBot

from bot import build_app
from tracker import Diary, Profile, Totals
from views import bar

PLACE = dict(city="Москва", timezone="Europe/Moscow", latitude=55.75, longitude=37.62)
PROFILE = Profile(80, 184, 26, 45, **PLACE)
USER = {"id": 7, "first_name": "А&Б <тест>", "is_bot": False}
MESSAGE = {"message_id": 12, "date": 123, "chat": {"id": 7, "type": "private"}}


class MenuTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.diary = Diary(":memory:")
        self.addCleanup(self.diary.db.close)
        self.app = build_app("12345:test", self.diary)
        self.enterContext(patch.object(ExtBot, "get_me"))
        self.enterContext(patch("services.locate", return_value=PLACE))
        self.enterContext(patch("services.temperature", return_value=22))
        self.send = self.enterContext(patch.object(ExtBot, "send_message"))
        self.send.return_value = Message.de_json(MESSAGE, self.app.bot)
        self.markup = self.enterContext(patch.object(ExtBot, "edit_message_reply_markup"))
        self.edit = self.enterContext(patch.object(ExtBot, "edit_message_text"))
        self.photo = self.enterContext(patch.object(ExtBot, "send_photo"))
        self.photo.return_value = Message.de_json({**MESSAGE, "message_id": 13}, self.app.bot)
        self.answer = self.enterContext(patch.object(ExtBot, "answer_callback_query"))
        await self.app.initialize()
        self.addAsyncCleanup(self.app.shutdown)

    async def say(self, text):
        self.markup.reset_mock()
        update = Update.de_json({"update_id": 1, "message": {
            **MESSAGE, "from": USER, "text": text,
        }}, self.app.bot)
        await self.app.process_update(update)
        result = self.send.await_args.kwargs
        if self.markup.await_count and self.markup.await_args.kwargs["reply_markup"]:
            result["reply_markup"] = self.markup.await_args.kwargs["reply_markup"]
        self.buttons = result["reply_markup"]
        return result["text"]

    def key(self, label):
        for row in self.buttons.inline_keyboard:
            for button in row:
                if label in button.text:
                    self.assertLessEqual(len(button.callback_data.encode()), 64)
                    return button.callback_data
        self.fail(f"Кнопка «{label}» отсутствует")

    async def tap(self, label=None, *, data=None, photo=False):
        for method in (self.edit, self.answer, self.photo, self.send):
            method.reset_mock()
        message = {**MESSAGE, "text": "Меню"}
        if photo:
            message["photo"] = [{"file_id": "id", "file_unique_id": "key", "height": 1, "width": 1}]
        update = Update.de_json({"update_id": 2, "callback_query": {
            "id": "q", "chat_instance": "chat", "from": USER, "message": message,
            "data": data or self.key(label),
        }}, self.app.bot)
        await self.app.process_update(update)
        self.answer.assert_awaited_once()
        if self.answer.await_args.kwargs.get("text"):
            self.edit.assert_not_awaited()
            self.send.assert_not_awaited()
            return self.answer.await_args.kwargs["text"]
        if self.photo.await_count:
            result = self.photo.await_args.kwargs
        elif photo:
            result = self.send.await_args.kwargs
        else:
            self.send.assert_not_awaited()
            self.edit.assert_awaited_once()
            result = self.edit.await_args.kwargs
            self.assertEqual(result["message_id"], MESSAGE["message_id"])
        self.buttons = result["reply_markup"]
        return result.get("text", result.get("caption"))

    async def test_onboarding_back_and_target(self):
        self.assertIn("А&amp;Б &lt;тест&gt;", await self.say("/start"))
        self.assertIn("Шаг 1 из 6", await self.tap("Настроить профиль"))
        await self.say("80")
        self.assertIn("Шаг 1", await self.tap("Назад"))
        for value in ("80", "184", "26"):
            await self.say(value)
        await self.tap("45 мин")
        await self.say("Москва")
        self.assertIn("Шаг 5", await self.tap("Назад"))
        self.assertIn("Шаг 6", await self.say("Москва"))
        self.assertIn("Профиль сохранён", await self.tap("Принять"))
        self.assertEqual(self.diary.profile(7), PROFILE)
        await self.tap("Профиль")
        await self.tap("Изменить цель")
        self.assertIn("2500 ккал", await self.say("2500"))
        self.assertEqual(self.diary.profile(7).weight, 80)
        await self.tap("Профиль")
        await self.tap("Изменить профиль")
        await self.say("90")
        await self.tap("Отмена")
        self.assertEqual(self.diary.profile(7).weight, 80)

    async def test_water_undo_and_stale_buttons(self):
        self.diary.save(7, PROFILE)
        await self.say("/start")
        await self.tap("Вода")
        key = self.key("250 мл")
        self.assertIn("250 из 2900", await self.tap(data=key))
        self.assertIn("устарела", await self.tap(data=key))
        self.assertIn("250 мл", await self.tap("Отменить запись"))
        await self.tap("Оставить")
        await self.tap("Отменить запись")
        self.assertIn("0 из 2900", await self.tap("Да, отменить"))
        self.assertEqual(self.diary.totals(7, PROFILE.today()), Totals())
        await self.tap("Вода")
        await self.tap("Своё")
        self.assertIn("целое", await self.say("abc"))
        await self.tap("Назад")
        self.assertIn("350 из 2900", await self.say("350"))

    async def test_meal_and_workout(self):
        self.diary.save(7, PROFILE)
        await self.say("/start")
        await self.tap("Еда")
        self.assertIn("89 ккал", await self.tap("Банан"))
        self.assertIn("133,5 ккал", await self.tap("150 г"))
        await self.tap("Тренировка")
        await self.tap("Ходьба")
        await self.tap("Назад")
        await self.tap("Бег")
        self.assertIn("+200 мл", await self.tap("30 мин"))
        report = await self.tap("Прогресс")
        self.assertIn("-166,5 из 2120", report)
        self.assertIn("3100 мл", report)
        await self.tap("Дневник")
        await self.tap("Перекус")
        await self.tap("Яблоко")
        await self.tap("Изменить калорийность")
        await self.say("55")
        self.assertIn("55 ккал", await self.tap("100 г"))

    async def test_manual_food_and_duration(self):
        self.diary.save(7, PROFILE)
        await self.say("/log_food")
        await self.tap("Найти")
        with patch("services.find_food", return_value=None):
            self.assertIn("&lt;суп&gt;", await self.say("<суп>"))
        await self.say("30")
        await self.tap("Своё")
        self.assertIn("75 ккал", await self.say("250"))
        await self.tap("Тренировка")
        await self.tap("Силовая")
        await self.tap("Своё")
        self.assertIn("102 ккал", await self.say("17"))

    async def test_chart_and_restart(self):
        self.diary.save(7, PROFILE)
        await self.say("/start")
        self.assertIn("7 дней", await self.tap("За 7 дней"))
        self.markup.assert_awaited_with(chat_id=7, message_id=12, reply_markup=None)
        self.assertIn("2900 мл", await self.tap("Дневник", photo=True))
        self.app.user_data[7].clear()
        await self.tap("Вода")
        key = self.key("500 мл")
        self.app.user_data[7].clear()
        self.assertIn("0 из 2900", await self.tap(data=key))
        self.assertEqual(self.diary.totals(7, PROFILE.today()), Totals())

    def test_progress_bar(self):
        self.assertIn("0%", bar(-50, 200))
        self.assertEqual(bar(150, 200).count("▰"), 7)
        self.assertEqual(bar(350, 200).count("▰"), 10)
        self.assertIn("175%", bar(350, 200))
