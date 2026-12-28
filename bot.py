"""Telegram-бот для личного дневника воды, питания и тренировок."""

import hashlib
import logging
import os
import re
from time import monotonic

from dotenv import load_dotenv
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.error import InvalidToken, TelegramError
from telegram.ext import Application, MessageHandler, filters

import services
from chart import draw_chart
from tracker import Diary, Profile, WORKOUTS, extra_water

COMMANDS = {
    "start": "Открыть дневник",
    "set_profile": "Настроить профиль",
    "log_water": "Записать воду в мл",
    "log_food": "Записать еду",
    "log_workout": "Записать тренировку",
    "check_progress": "Итоги за сегодня",
    "chart": "Графики за неделю",
    "recommend": "Идеи для перекуса",
    "help": "Примеры команд",
    "cancel": "Отменить ввод",
}
MENU = ReplyKeyboardMarkup([
    ["/log_water", "/log_food", "/log_workout"],
    ["/check_progress", "/chart"],
    ["/set_profile", "/recommend", "/help"],
], resize_keyboard=True)
HELP = """Дневник воды, питания и тренировок

/set_profile — задать или изменить цели
/log_water 250 — записать 250 мл
/log_food банан — найти продукт и указать порцию
/log_food 3017620422003 — поиск по штрихкоду
/log_workout бег 30 — записать 30 минут бега
/check_progress — итоги дня
/chart — графики за 7 дней
/recommend — идеи для перекуса
/cancel — отменить ввод

Оценки приблизительные. Погода — Open-Meteo, поиск продуктов — Open Food Facts."""
QUESTIONS = {
    "weight": ("Какой у вас вес в кг? Например, 80 или 72,5.", 20, 500),
    "height": ("Введите рост в см.", 100, 250),
    "age": ("Сколько вам полных лет?", 1, 120),
    "activity": ("Сколько минут в день вы обычно активны?", 0, 1440),
}
PROMPTS = {
    "log_water": "Сколько мл воды вы выпили? Например, 250.",
    "log_food": "Введите название продукта или штрихкод.",
    "log_workout": "Введите вид тренировки и минуты, например «бег 30».\n"
                   + "Варианты тренировок — " + ", ".join(WORKOUTS) + ".",
}
AUTO = "Рассчитать автоматически"


class SafeFormatter(logging.Formatter):
    """Telegram может включить токен в текст ошибки подключения."""

    def __init__(self, token):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.token = token

    def format(self, record):
        return super().format(record).replace(self.token, "[скрыто]")


class InputError(ValueError):
    """Сообщение, которое можно показать пользователю."""


def number(value, lower, upper, integer=False):
    pattern = r"[0-9]+" if integer else r"[0-9]+([.,][0-9]+)?"
    if len(value) <= 12 and re.fullmatch(pattern, value):
        n = int(value) if integer else float(value.replace(",", "."))
        if lower <= n <= upper:
            return n
    kind = "целое число" if integer else "число"
    raise InputError(f"Введите {kind} от {lower} до {upper} или /cancel.")


def fmt(value):
    return f"{value:.1f}".removesuffix(".0").replace(".", ",")


async def weather(profile, state):
    # Не запрашиваем один и тот же прогноз при каждом стакане воды.
    cached = state.get("weather")
    if cached and monotonic() < cached[0]:
        return cached[1]
    temp = await services.temperature(profile)
    state["weather"] = (monotonic() + (1800 if temp is not None else 60), temp)
    return temp


async def progress(profile, totals, state):
    temp = await weather(profile, state)
    goal = profile.water_goal(temp, totals.minutes)
    if temp is None:
        city = f"{profile.city} · без поправки на погоду"
    else:
        city = f"{profile.city} · {fmt(temp)} °C" + (" · +500 мл" if temp > 25 else "")
    if profile.latitude is None:
        city += "\nГород не проверен. Дата по UTC. Повторите /set_profile позже."
    left = round(profile.calorie_goal - totals.balance, 1)
    result = f"Осталось {fmt(left)} ккал" if left >= 0 else f"Сверх цели {fmt(-left)} ккал"
    return (
        f"📊 Сегодня · {city}\n\n"
        f"💧 Выпито {totals.water} из {goal} мл\n"
        f"Осталось {max(0, goal - totals.water)} мл\n\n"
        f"🍽 Съедено {fmt(totals.eaten)} ккал\n"
        f"Сожжено на тренировках {totals.burned} ккал\n"
        f"Баланс {fmt(totals.balance)} из {profile.calorie_goal} ккал\n{result}"
    )


async def profile_step(message, diary, state, value):
    draft = state["draft"]
    for field, (prompt, low, high) in QUESTIONS.items():
        if field in draft:
            continue
        if value is None:
            await message.reply_text(prompt, reply_markup=ReplyKeyboardRemove())
            return
        draft[field] = number(value, low, high, field in ("age", "activity"))
        value = None
    if "city" not in draft:
        if value is None:
            await message.reply_text("В каком городе вы живёте?")
            return
        if not 2 <= len(value) <= 80 or not any(c.isalpha() for c in value):
            raise InputError("Введите название города, например Москва.")
        place = await services.locate(value)
        if place is None:
            raise InputError("Город не найден. Проверьте название или введите его латиницей.")
        draft.update(place)
        default = Profile(**draft).calorie_goal
        await message.reply_text(
            f"Город — {draft['city']}. Расчётная цель — {default} ккал в день.\n"
            "Введите свою цель в ккал или выберите «Рассчитать автоматически».",
            reply_markup=ReplyKeyboardMarkup([[AUTO]], resize_keyboard=True, one_time_keyboard=True),
        )
        return

    target = None if value.casefold() in (AUTO.casefold(), "авто", "auto") else number(value, 1, 20000, True)
    profile = Profile(**draft, target=target)
    uid = message.from_user.id
    diary.save(uid, profile)
    state.clear()
    report = await progress(profile, diary.totals(uid, profile.today()), state)
    await message.reply_text("Профиль сохранён.\n\n" + report, reply_markup=MENU)


async def record(message, diary, profile, state, value):
    uid = message.from_user.id
    day = profile.today()
    step = state["step"]
    if step == "log_water":
        amount = number(value, 1, 10000, True)
        temp = await weather(profile, state)
        diary.add(uid, day, water=amount)
        totals = diary.totals(uid, day)
        left = max(0, profile.water_goal(temp, totals.minutes) - totals.water)
        result = f"💧 Записано {amount} мл. За день {totals.water} мл. Осталось {left} мл."
    elif step == "log_workout":
        parts = value.casefold().rsplit(" ", 1)
        if len(parts) != 2 or parts[0] not in WORKOUTS:
            raise InputError(PROMPTS[step])
        name, duration = parts
        minutes = number(duration, 1, 1440, True)
        burned = WORKOUTS[name] * minutes
        previous = diary.totals(uid, day).minutes
        extra = extra_water(previous + minutes) - extra_water(previous)
        diary.add(uid, day, name=name, burned=burned, minutes=minutes)
        result = f"🏃 {name.capitalize()}, {minutes} мин — {burned} ккал. К цели воды +{extra} мл."
    elif step == "log_food":
        if not 1 <= len(value) <= 100:
            raise InputError("Введите название длиной до 100 символов.")
        food = await services.find_food(value)
        state["food"] = value
        if not food:
            state["step"] = "kcal"
            await message.reply_text("Продукт не найден или поиск недоступен. "
                                     "Введите ккал на 100 г с упаковки или /cancel.")
            return
        state["food"], state["kcal"] = food
        state["step"] = "grams"
        await message.reply_text(
            f"🍽 {food[0]} — {fmt(food[1])} ккал на 100 г. Сколько граммов вы съели?\n"
            "Если значение не подходит, введите «вручную» или /cancel."
        )
        return
    elif step == "kcal":
        state["kcal"] = number(value, 0, 1000)
        state["step"] = "grams"
        await message.reply_text("Сколько граммов вы съели?")
        return
    else:
        if value.casefold() == "вручную":
            state["step"] = "kcal"
            await message.reply_text("Введите число ккал на 100 г с упаковки.")
            return
        grams = number(value, 0.1, 10000)
        eaten = round(grams * state["kcal"] / 100, 1)
        diary.add(uid, day, name=state["food"], grams=grams, eaten=eaten)
        result = f"🍽 Записано {fmt(eaten)} ккал ({state['food']}, {fmt(grams)} г)."
    state.pop("step")
    await message.reply_text(result, reply_markup=MENU)


def recommend(profile, totals):
    left = profile.calorie_goal - totals.balance
    options = ["огурец", "клубника", "яблоко", "банан"]
    ideas = [f"• {name} — {services.FOODS[name]} ккал" for name in options if services.FOODS[name] <= left]
    if not ideas:
        return "В оставшуюся часть цели не помещается ни одна из порций по 100 г. Итоги — /check_progress."
    return "Идеи для перекуса в пределах оставшихся калорий (на 100 г)\n" + "\n".join(ideas)


async def handle(update: Update, context):
    message = update.message
    state = context.user_data
    diary = context.bot_data["diary"]
    uid = message.from_user.id
    value = " ".join(message.text.split())
    try:
        if value.startswith("/"):
            command, _, value = value.partition(" ")
            command = command.split("@")[0][1:].lower()
            if command not in COMMANDS:
                await message.reply_text("Не знаю такую команду. Список команд — /help.")
                return
            logging.info("Команда /%s", command)
            state.pop("step", None)
            state.pop("draft", None)
            if command in ("start", "help", "cancel"):
                await message.reply_text("Ввод отменён." if command == "cancel" else HELP, reply_markup=MENU)
                return
            if command == "set_profile":
                state["draft"] = {}
                await profile_step(message, diary, state, None)
                return
            if command in PROMPTS:
                state["step"] = command
        elif "draft" in state:
            await profile_step(message, diary, state, value)
            return
        else:
            command = state.get("step")

        profile = diary.profile(uid)
        if not profile:
            await message.reply_text("Сначала настройте профиль с помощью /set_profile.")
            return
        if command == "chart":
            chart = draw_chart(diary.history(uid, profile.today()))
            await message.reply_photo(chart, caption="Вода и калории за последние 7 дней")
        elif command == "check_progress":
            await message.reply_text(await progress(profile, diary.totals(uid, profile.today()), state),
                                     reply_markup=MENU)
        elif command == "recommend":
            await message.reply_text(recommend(profile, diary.totals(uid, profile.today())), reply_markup=MENU)
        elif command in PROMPTS and not value:
            await message.reply_text(PROMPTS[command], reply_markup=ReplyKeyboardRemove())
        elif command:
            await record(message, diary, profile, state, value)
        else:
            await message.reply_text("Выберите команду или откройте /help.", reply_markup=MENU)
    except InputError as error:
        await message.reply_text(str(error))


async def startup(app):
    await app.bot.set_my_commands(list(COMMANDS.items()))
    logging.info("Бот запущен, меню команд установлено")


async def on_error(update, context):
    logging.error("Ошибка обработки сообщения (%s)", type(context.error).__name__)
    if isinstance(update, Update) and update.message:
        await update.message.reply_text("Ошибка обработки. Проверьте /check_progress и попробуйте снова.")


def build_app(token, diary):
    app = Application.builder().token(token).post_init(startup).build()
    app.bot_data["diary"] = diary
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.UpdateType.EDITED_MESSAGE, handle))
    app.add_error_handler(on_error)
    return app


def run_bot(app):
    base_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base_url:
        logging.info("Режим long polling")
        app.run_polling(allowed_updates=["message"])
        return

    secret = os.getenv("WEBHOOK_SECRET", "")
    if not secret:
        raise SystemExit("Задайте WEBHOOK_SECRET в Render.")
    # Render генерирует Base64, а Telegram не принимает символы +, / и =.
    secret_token = hashlib.sha256(secret.encode()).hexdigest()
    logging.info("Режим webhook")
    app.run_webhook(
        listen="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
        url_path="telegram",
        webhook_url=f"{base_url}/telegram",
        secret_token=secret_token,
        allowed_updates=["message"],
    )


if __name__ == "__main__":
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Добавьте BOT_TOKEN в .env или переменные окружения.")
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter(token))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    database_url = os.getenv("DATABASE_URL")
    if os.getenv("RENDER_EXTERNAL_URL") and not database_url:
        raise SystemExit("Задайте DATABASE_URL в Render для сохранения дневника.")
    diary = Diary(database_url or os.getenv("DB_PATH", "diary.sqlite3"))
    try:
        run_bot(build_app(token, diary))
    except InvalidToken:
        raise SystemExit("Telegram отклонил BOT_TOKEN. Проверьте токен в .env.") from None
    except TelegramError as error:
        raise SystemExit(f"Нет подключения к Telegram ({type(error).__name__}).") from None
    finally:
        diary.db.close()
