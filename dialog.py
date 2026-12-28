"""Одна логика для команд Telegram, нажатий и ответов текстом."""

from html import escape
from time import monotonic

import services
import views
from forms import STEPS, InputError, fill_profile, previous_profile_step, profile_screen
from records import RECORDS, back_record, record, record_screen
from views import HOME, Screen, entry_label


async def weather(profile, state):
    cached = state.get("weather")
    if cached and monotonic() < cached[0]:
        return cached[1]
    temp = await services.temperature(profile)
    state["weather"] = (monotonic() + (1800 if temp is not None else 60), temp)
    return temp


async def show_form(form, diary, uid, profile, state):
    if form["step"] in STEPS or form["step"] == "target":
        return profile_screen(form, profile)
    if form["step"] == "log_water":
        totals = diary.totals(uid, profile.today())
        goal = profile.water_goal(await weather(profile, state), totals.minutes)
        return record_screen(form, totals, goal)
    return record_screen(form, None, None)


async def respond(diary, user, state, action, value=""):
    uid = user.id
    profile = diary.profile(uid)
    notice = ""
    if action not in ("input", "back", "custom", "manual"):
        state.pop("form", None)

    if action == "help":
        return views.help_view()
    if action == "set_profile":
        state["form"] = {"step": "weight", "draft": {}}
    elif not profile and "form" not in state:
        return views.welcome(user.first_name)
    elif action == "profile":
        return views.profile_view(profile)
    elif action == "target":
        state["form"] = {"step": "target"}
    elif action == "recommend":
        return views.recommend(profile, diary.totals(uid, profile.today()))
    elif action == "undo":
        last = diary.last(uid, profile.today())
        if last:
            return Screen(
                f"↶ <b>Отменить последнюю запись?</b>\n\n{entry_label(last)}",
                [[("Да, отменить", f"confirm:{last.id}"), ("Оставить", "start")]],
            )
        notice = "За сегодня пока нет записей."
    elif action == "confirm":
        removed = diary.undo(uid, profile.today(), int(value))
        notice = "Запись отменена." if removed else "Дневник изменился. Запись не удалена."
    elif action == "cancel":
        notice = "Ввод отменён."
    elif action in RECORDS:
        state["form"] = {"step": action}
    elif action == "food":
        state["form"] = {"step": "log_food"}

    form = state.get("form")
    if form:
        step = form["step"]
        try:
            if action == "back":
                if step in STEPS:
                    previous_profile_step(form)
                else:
                    back_record(form)
            elif action == "custom":
                form["typing"] = True
            elif action == "manual":
                form["step"] = "kcal"
            elif action == "input" or (value and action in (*RECORDS, "food")):
                if step in STEPS or step == "target":
                    updated = await fill_profile(form, profile, value)
                    if updated:
                        diary.save(uid, updated)
                        profile = updated
                        state.pop("weather", None)
                        notice = "Профиль сохранён."
                else:
                    notice = await record(form, diary, uid, profile.today(), value)
        except InputError as error:
            screen = await show_form(form, diary, uid, profile, state)
            screen.text += f"\n\n⚠️ {escape(str(error))}"
            return screen
        if not notice:
            return await show_form(form, diary, uid, profile, state)
        state.pop("form")

    day = profile.today()
    screen = views.diary_view(
        user.first_name, profile, diary.totals(uid, day), await weather(profile, state),
        diary.last(uid, day), detailed=action == "check_progress",
    )
    if notice:
        screen.text = f"✓ {notice}\n\n{screen.text}"
    return screen
