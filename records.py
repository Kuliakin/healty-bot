"""Быстрые действия и ручной ввод для записей дневника."""

from html import escape

import services
from forms import InputError, number, presets
from tracker import WORKOUTS, extra_water
from views import BACK, HOME, Screen, fmt

RECORDS = ("log_water", "log_food", "log_workout")
CUSTOM = ("✎ Своё значение", "custom")
SPORTS = [
    ("🏃 Бег", "бег"), ("🚶 Ходьба", "ходьба"), ("🚲 Велосипед", "велосипед"),
    ("🏊 Плавание", "плавание"), ("🏋 Силовая", "силовая"), ("🧘 Йога", "йога"),
    ("💃 Танцы", "танцы"), ("⚽ Футбол", "футбол"), ("🎾 Теннис", "теннис"),
]
FOODS = [
    ("🍌 Банан", "банан"), ("🍎 Яблоко", "яблоко"),
    ("🥚 Яйцо", "яйцо"), ("🍚 Рис", "рис"),
    ("🥒 Огурец", "огурец"), ("🍗 Грудка", "куриная грудка"),
]


def choices(items):
    return [[(label, "input:" + name) for label, name in items[i:i+2]]
            for i in range(0, len(items), 2)]


def record_screen(form, totals, water_goal):
    step = form["step"]
    if form.get("typing"):
        prompts = {
            "log_water": "💧 Сколько мл воды вы выпили?",
            "log_food": "🔎 Введите название продукта или штрихкод.",
            "grams": "🍽 Введите вес порции в граммах.",
            "duration": "⏱ Сколько минут длилась тренировка?",
        }
        return Screen(prompts[step], [[BACK, HOME]])
    if step == "log_water":
        left = max(0, water_goal - totals.water)
        return Screen(
            f"💧 <b>Добавить воду</b>\n\nВыпито {totals.water} из {water_goal} мл. "
            f"Осталось {left} мл.\n\nВыберите объём или напишите число в мл.",
            [presets([200, 250], "мл"), presets([500, 1000], "мл"), [CUSTOM, HOME]],
        )
    if step == "log_workout":
        return Screen(
            "🏃 <b>Тренировка</b>\n\nВыберите занятие или отправьте вид и время, например «бег 30».",
            choices(SPORTS) + [[HOME]],
        )
    if step == "duration":
        sport = form["sport"]
        return Screen(
            f"⏱ <b>{sport.capitalize()}</b> · около {WORKOUTS[sport]} ккал/мин\n\n"
            "Выберите длительность или отправьте число минут.",
            [presets([15, 30, 45], "мин"), presets([60, 90, 120], "мин"), [CUSTOM], [BACK, HOME]],
        )
    if step == "log_food":
        return Screen(
            "🍎 <b>Добавить еду</b>\n\nВыберите продукт или отправьте название либо штрихкод.",
            choices(FOODS) + [[("🔎 Найти другой продукт", "custom")], [HOME]],
        )
    food = escape(form["food"])
    if step == "kcal":
        note = "" if "kcal" in form else "Не удалось найти калорийность. "
        return Screen(
            f"🍽 <b>{food}</b>\n\n{note}Введите ккал на 100 г с упаковки.", [[BACK, HOME]],
        )
    return Screen(
        f"🍽 <b>{food}</b> · {fmt(form['kcal'])} ккал на 100 г\n\n"
        "Выберите порцию или отправьте вес в граммах.",
        [presets([50, 100, 150], "г"), presets([200, 250, 300], "г"),
         [CUSTOM], [("Изменить калорийность", "manual")], [BACK, HOME]],
    )


def back_record(form):
    if form.pop("typing", False):
        return
    if form["step"] == "duration":
        form["step"] = "log_workout"
    elif form["step"] == "kcal" and "kcal" in form:
        form["step"] = "grams"
    else:
        form.clear()
        form["step"] = "log_food"


async def record(form, diary, uid, day, value):
    step = form["step"]
    if step == "log_water":
        amount = number(value, 1, 10000, True)
        diary.add(uid, day, water=amount)
        return f"Вода · +{amount} мл"

    if step in ("log_workout", "duration"):
        if step == "duration":
            name, duration = form["sport"], value
        elif value.casefold() in WORKOUTS:
            form.update(step="duration", sport=value.casefold())
            return
        else:
            name, _, duration = value.casefold().rpartition(" ")
            if name not in WORKOUTS:
                raise InputError("Выберите занятие из списка или введите, например, «бег 30».")
        minutes = number(duration, 1, 1440, True)
        burned = WORKOUTS[name] * minutes
        previous = diary.totals(uid, day).minutes
        extra = extra_water(previous + minutes) - extra_water(previous)
        diary.add(uid, day, name=name, burned=burned, minutes=minutes)
        water = f" · +{extra} мл к цели" if extra else ""
        return f"{name.capitalize()} · {minutes} мин · {burned} ккал{water}"

    if step == "log_food":
        if not 1 <= len(value) <= 100:
            raise InputError("Введите название длиной до 100 символов.")
        food = await services.find_food(value)
        form.pop("typing", None)
        if food:
            form.update(step="grams", food=food[0], kcal=food[1])
        else:
            form.update(step="kcal", food=value)
        return
    if step == "kcal":
        form["kcal"] = number(value, 0, 1000)
        form["step"] = "grams"
        return
    if value.casefold() == "вручную":
        form.update(step="kcal", typing=False)
        return
    grams = number(value, 0.1, 10000)
    eaten = round(grams * form["kcal"] / 100, 1)
    diary.add(uid, day, name=form["food"], grams=grams, eaten=eaten)
    return f"{escape(form['food'])} · {fmt(grams)} г · {fmt(eaten)} ккал"
