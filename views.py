"""Тексты и кнопки дневника. Данные пользователя экранируются для Telegram HTML."""

from dataclasses import dataclass
from html import escape

from services import FOODS
from tracker import Entry, Profile, Totals

Button = tuple[str, str]  # подпись и действие
HOME = ("⌂ Дневник", "start")
BACK = ("‹ Назад", "back")
CANCEL = ("Отмена", "cancel")
PROFILE = ("👤 Профиль", "profile")
HELP = ("❔ Помощь", "help")
LOG = [
    [("💧 Вода", "log_water"), ("🍎 Еда", "log_food")],
    [("🏃 Тренировка", "log_workout"), ("📊 Прогресс", "check_progress")],
]


@dataclass
class Screen:
    text: str
    rows: list[list[Button]]


def fmt(value):
    return f"{value:.1f}".removesuffix(".0").replace(".", ",")


def bar(value, goal):
    percent = max(0, int(100 * value / goal))
    filled = min(10, percent // 10)
    return f"<code>{'▰' * filled}{'▱' * (10 - filled)}</code>  {percent}%"


def welcome(name):
    return Screen(
        f"🌿 <b>Привет, {escape(name)}!</b>\n\n"
        "Здесь можно отмечать воду, еду и тренировки. "
        "Сначала настроим дневные цели за 6 шагов.\n\n"
        "Начните с кнопки ниже или команды /set_profile.",
        [[("Настроить профиль →", "set_profile")], [HELP]],
    )


def entry_label(entry: Entry):
    if entry.water:
        return f"Вода · {entry.water} мл"
    name = escape(entry.name[:1].upper() + entry.name[1:])
    if entry.minutes:
        return f"{name} · {entry.minutes} мин · {entry.burned} ккал"
    return f"{name} · {fmt(entry.grams)} г · {fmt(entry.eaten)} ккал"


def diary_view(name, profile: Profile, totals: Totals, temp, last, detailed=False):
    goal = profile.water_goal(temp, totals.minutes)
    water_left = max(0, goal - totals.water)
    left = round(profile.calorie_goal - totals.balance, 1)
    place = escape(profile.city)
    if temp is not None:
        place += f" · {fmt(temp)} °C"
    elif profile.latitude is None:
        place += " · время UTC, проверьте город в профиле"
    else:
        place += " · без поправки на погоду"

    title = "📊 Прогресс за день" if detailed else f"🌿 Привет, {escape(name)}!"
    water_status = f"Осталось {water_left} мл" if water_left else "Цель достигнута ✓"
    kcal_status = f"Осталось {fmt(left)} ккал" if left >= 0 else f"Сверх цели {fmt(-left)} ккал"
    text = (
        f"<b>{title}</b>\n{profile.today():%d.%m} · {place}\n\n"
        f"💧 <b>Вода</b>   {totals.water} из {goal} мл\n"
        f"{bar(totals.water, goal)}\n{water_status}\n\n"
        f"🔥 <b>Баланс</b>   {fmt(totals.balance)} из {profile.calorie_goal} ккал\n"
        f"{bar(totals.balance, profile.calorie_goal)}\n{kcal_status}\n\n"
        f"🍽 Съедено {fmt(totals.eaten)} ккал\n"
        f"🏃 {totals.minutes} мин тренировок · сожжено {totals.burned} ккал"
    )
    if detailed:
        base = profile.water_goal(None, 0)
        heat = 500 if temp is not None and temp > 25 else 0
        text += (
            f"\n\n<b>Как рассчитана цель по воде</b>\n"
            f"Вес и активность · {base} мл\n"
            f"Жара · +{heat} мл   Тренировки · +{goal - base - heat} мл"
            "\n\nБаланс — калории из еды за вычетом тренировок."
        )
        if last:
            text += f"\n\n<b>Последняя запись</b>\n{entry_label(last)}"
        rows = [[("📈 За 7 дней", "chart"), HOME]]
    else:
        rows = LOG + [
            [("📈 За 7 дней", "chart"), ("💡 Перекус", "recommend")],
            [PROFILE, HELP],
        ]
    if last:
        rows.append([("↶ Отменить запись", "undo")])
    return Screen(text, rows)


def profile_view(profile):
    mode = "вручную" if profile.target is not None else "автоматически"
    return Screen(
        f"👤 <b>Мой профиль</b>\n{escape(profile.city)} · {escape(profile.timezone)}\n\n"
        f"Вес · {fmt(profile.weight)} кг\nРост · {fmt(profile.height)} см\n"
        f"Возраст · {profile.age}\nАктивность · {profile.activity} мин в день\n\n"
        f"🔥 Цель · {profile.calorie_goal} ккал ({mode})",
        [[("Изменить цель", "target")], [("Изменить профиль", "set_profile")], [HOME]],
    )


def recommend(profile, totals):
    left = profile.calorie_goal - totals.balance
    options = ["огурец", "клубника", "яблоко", "банан"]
    choices = [item for item in options if FOODS[item] <= left]
    text = "💡 <b>Идеи для перекуса</b>\n\n"
    if choices:
        text += f"До цели {fmt(left)} ккал. Выберите продукт, затем укажите порцию.\n\n"
        text += "\n".join(f"• {item} — {FOODS[item]} ккал на 100 г" for item in choices)
    else:
        text += "Сейчас ни одна из порций по 100 г не укладывается в оставшиеся калории."
    rows = [[(item.capitalize(), "food:" + item) for item in choices[i:i+2]]
            for i in range(0, len(choices), 2)]
    return Screen(text, rows + [[HOME]])


def help_view():
    return Screen(
        "🌿 <b>Как вести дневник</b>\n\n"
        "Нажимайте кнопки под сообщением или отправляйте команды.\n\n"
        "/start — открыть дневник\n/set_profile — настроить профиль\n"
        "/log_water 250 — записать воду в мл\n/log_food банан — выбрать продукт\n"
        "/log_food 3017620422003 — найти по штрихкоду\n"
        "/log_workout бег 30 — записать тренировку\n"
        "/check_progress — итоги дня\n/chart — графики за неделю\n"
        "/recommend — идеи для перекуса\n/undo — отменить последнюю запись\n"
        "/cancel — выйти без сохранения\n\n"
        "Расчёты приблизительные. Продукты — Open Food Facts.\n"
        'Погода — <a href="https://open-meteo.com/">Open-Meteo</a> или прогноз '
        '<a href="https://www.met.no/">MET Norway</a> на ближайший час '
        '(<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>).',
        [[HOME]],
    )
