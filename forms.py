"""Пошаговое заполнение профиля и проверка числового ввода."""

import re
from dataclasses import replace
from html import escape

import services
from tracker import Profile
from views import BACK, CANCEL, PROFILE, Screen

QUESTIONS = {
    "weight": ("Вес", "Сколько вы весите в кг? Например, 72,5.", 20, 500),
    "height": ("Рост", "Введите рост в сантиметрах.", 100, 250),
    "age": ("Возраст", "Сколько вам полных лет?", 1, 120),
    "activity": ("Активность", "Сколько минут в день вы обычно активны?", 0, 1440),
}
STEPS = [*QUESTIONS, "city", "goal"]


class InputError(ValueError):
    """Сообщение, которое можно показать пользователю."""


def number(value, lower, upper, integer=False):
    pattern = r"[0-9]+" if integer else r"[0-9]+([.,][0-9]+)?"
    if len(value) <= 12 and re.fullmatch(pattern, value):
        n = int(value) if integer else float(value.replace(",", "."))
        if lower <= n <= upper:
            return n
    kind = "целое число" if integer else "число"
    raise InputError(f"Введите {kind} от {lower} до {upper}.")


def presets(values, unit):
    return [(f"{n} {unit}", f"input:{n}") for n in values]


def profile_screen(form, profile):
    step = form["step"]
    if step == "target":
        return goal_screen("🔥 <b>Цель на день</b>", replace(profile, target=None), [PROFILE])
    index = STEPS.index(step)
    heading = f"👤 <b>Профиль</b>   ·   Шаг {index + 1} из {len(STEPS)}"
    nav = [BACK, CANCEL] if index else [CANCEL]
    if step == "goal":
        return goal_screen(heading, Profile(**form["draft"]), nav)
    if step == "city":
        prompt = "В каком городе вы живёте? По нему определим погоду и время начала нового дня."
    else:
        prompt = QUESTIONS[step][1]
    rows = [presets([15, 30, 45, 60], "мин")] if step == "activity" else []
    return Screen(f"{heading}\n\n{prompt}", rows + [nav])


def goal_screen(heading, profile, nav):
    return Screen(
        f"{heading}\n\n{escape(profile.city)} · расчётная цель {profile.calorie_goal} ккал.\n"
        "Используйте расчёт или отправьте свою цель в ккал числом.",
        [[(f"Принять {profile.calorie_goal} ккал", "input:авто")], nav],
    )


def previous_profile_step(form):
    step = STEPS[STEPS.index(form["step"]) - 1]
    form["step"] = step
    if step == "city":
        form["draft"] = {key: form["draft"][key] for key in QUESTIONS}
    else:
        form["draft"].pop(step)


async def fill_profile(form, profile, value):
    step = form["step"]
    if step in ("goal", "target"):
        auto = value.casefold() in ("рассчитать автоматически", "авто", "auto")
        target = None if auto else number(value, 1, 20000, True)
        if step == "target":
            return replace(profile, target=target)
        return Profile(**form["draft"], target=target)

    if step == "city":
        if not 2 <= len(value) <= 80 or not any(c.isalpha() for c in value):
            raise InputError("Введите название города, например Москва.")
        place = await services.locate(value)
        if place is None:
            raise InputError("Город не найден. Проверьте название или введите его латиницей.")
        form["draft"].update(place)
    else:
        _, _, low, high = QUESTIONS[step]
        form["draft"][step] = number(value, low, high, step in ("age", "activity"))
    form["step"] = STEPS[STEPS.index(step) + 1]
    return None
