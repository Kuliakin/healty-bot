"""Telegram-бот для личного дневника воды, питания и тренировок."""

import hashlib
import logging
import os
from secrets import token_hex

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.error import BadRequest, InvalidToken, TelegramError
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters

from chart import draw_chart
from dialog import respond
from tracker import Diary
from views import HOME, Screen

COMMANDS = {
    "start": "Открыть дневник",
    "set_profile": "Настроить профиль",
    "log_water": "Записать воду в мл",
    "log_food": "Записать еду",
    "log_workout": "Записать тренировку",
    "check_progress": "Итоги за сегодня",
    "chart": "Графики за неделю",
    "recommend": "Идеи для перекуса",
    "undo": "Отменить последнюю запись",
    "help": "Примеры команд",
    "cancel": "Отменить ввод",
}
UPDATES = ["message", "callback_query"]
# Эти кнопки только открывают экран и работают даже после сна Render.
NAVIGATION = {"start", "help", "profile", "set_profile", "check_progress", "recommend",
              "log_water", "log_food", "log_workout", "chart"}


class SafeFormatter(logging.Formatter):
    """Telegram может включить токен в текст ошибки подключения."""

    def __init__(self, token):
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self.token = token

    def format(self, record):
        return super().format(record).replace(self.token, "[скрыто]")


def keyboard(screen, state):
    # Telegram может прислать повторное нажатие. Действуют только кнопки текущего экрана.
    version = token_hex(6)
    actions = {}
    rows = []
    for row in screen.rows:
        buttons = []
        for label, action in row:
            key = f"open:{action}" if action in NAVIGATION else f"{version}:{len(actions)}"
            actions[key] = action
            buttons.append(InlineKeyboardButton(label, callback_data=key))
        rows.append(buttons)
    state["actions"] = actions
    return InlineKeyboardMarkup(rows)


async def replace_previous_menu(bot, chat_id, state, sent):
    """Оставляем кнопки только под последним ответом, в том числе после ручного ввода."""
    previous = state.get("menu_id")
    state["menu_id"] = sent.message_id
    if previous and previous != sent.message_id:
        try:
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=previous, reply_markup=None)
        except TelegramError:
            logging.info("Старое меню недоступно для редактирования")


async def display(update, state, screen, remove_old_keyboard=False):
    markup = keyboard(screen, state)
    query = update.callback_query
    if query and not query.message.photo:
        try:
            await query.edit_message_text(screen.text, parse_mode="HTML", reply_markup=markup)
            state["menu_id"] = query.message.message_id
            return
        except BadRequest:
            # Например, Telegram уже не разрешает редактировать старое сообщение.
            logging.info("Открываю меню в новом сообщении")
    message = update.effective_message
    if remove_old_keyboard:
        # У старой версии бота команды оставались на системной клавиатуре.
        sent = await message.reply_text(screen.text, parse_mode="HTML", reply_markup=ReplyKeyboardRemove())
        try:
            await sent.edit_reply_markup(reply_markup=markup)
            state["menu_id"] = sent.message_id
            return
        except BadRequest:
            logging.info("Не удалось заменить старую клавиатуру")
    sent = await message.reply_text(screen.text, parse_mode="HTML", reply_markup=markup)
    await replace_previous_menu(message.get_bot(), message.chat.id, state, sent)


async def handle(update: Update, context):
    message = update.effective_message
    query = update.callback_query
    state = context.user_data
    diary = context.bot_data["diary"]
    user = update.effective_user
    if not message or not user or message.chat.type != "private" or message.chat.id != user.id:
        if query:
            await query.answer()
        return

    remove_old = False
    if query:
        selected = state.get("actions", {}).get(query.data)
        if not state.get("actions") and query.data and query.data.startswith("open:"):
            target = query.data.removeprefix("open:")
            if target in NAVIGATION:
                selected = target
        if not selected and state.get("actions"):
            await query.answer("Эта кнопка устарела. Откройте последнее меню или /start.")
            return
        try:
            await query.answer()
        except BadRequest:
            # Первый запрос после сна Render может прийти с опозданием.
            logging.info("Истекло время ответа на нажатие")
        # После перезапуска открываем дневник, не повторяя старую операцию.
        action, _, value = (selected or "start").partition(":")
        state.pop("actions", None)
        logging.info("Кнопка %s", action)
    else:
        text = " ".join(message.text.split())
        if text.startswith("/"):
            command, _, value = text.partition(" ")
            action = command.split("@")[0][1:].lower()
            if action not in COMMANDS:
                action = "help"
            remove_old = action == "start" and "menu_id" not in state and diary.profile(user.id) is not None
            logging.info("Команда /%s", action)
        else:
            action, value = "input", text

    if action == "chart":
        profile = diary.profile(user.id)
        if profile:
            state.pop("form", None)
            chart = draw_chart(diary.history(user.id, profile.today()))
            caption = "📈 Вода и калории за последние 7 дней"
            markup = keyboard(Screen(caption, [[HOME]]), state)
            sent = await message.reply_photo(chart, caption=caption, reply_markup=markup)
            await replace_previous_menu(context.bot, user.id, state, sent)
            return
    screen = await respond(diary, user, state, action, value)
    await display(update, state, screen, remove_old)


async def startup(app):
    await app.bot.set_my_commands(list(COMMANDS.items()))
    logging.info("Бот запущен, меню команд установлено")


async def on_error(update, context):
    logging.error("Ошибка обработки сообщения (%s)", type(context.error).__name__)
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text("Ошибка обработки. Проверьте /check_progress и попробуйте снова.")


def build_app(token, diary):
    app = Application.builder().token(token).post_init(startup).build()
    app.bot_data["diary"] = diary
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.UpdateType.EDITED_MESSAGE, handle))
    app.add_handler(CallbackQueryHandler(handle))
    app.add_error_handler(on_error)
    return app


def run_bot(app):
    base_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not base_url:
        logging.info("Режим long polling")
        app.run_polling(allowed_updates=UPDATES)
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
        allowed_updates=UPDATES,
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
