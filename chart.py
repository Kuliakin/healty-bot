"""Два графика на одном изображении для отправки в Telegram."""

from datetime import date
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from tracker import Totals


def font(size, bold=False):
    for name in (("DejaVuSans-Bold.ttf", "Arial Bold.ttf") if bold else ("DejaVuSans.ttf", "Arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise OSError("Установите шрифт DejaVu Sans или Arial")


def draw_chart(week: dict[date, Totals]) -> BytesIO:
    canvas = Image.new("RGB", (1120, 900), "#F1F5F9")
    draw = ImageDraw.Draw(canvas)
    ink, gray = "#142D40", "#496075"
    blue, green, orange = "#1572CF", "#00816B", "#C05617"
    title, heading, body, small = font(42, True), font(30, True), font(24), font(20)
    draw.text((50, 36), "Дневник за неделю", font=title, fill=ink)
    start, end = min(week), max(week)
    draw.text((1070, 65), f"{start:%d.%m} — {end:%d.%m.%Y}", font=body, fill=gray, anchor="rm")

    def plot(top, label, series):
        draw.rounded_rectangle((36, top, 1084, top + 350), radius=26, fill="white")
        draw.text((68, top + 26), label, font=heading, fill=ink)
        x = 1045
        for _, legend, color in reversed(series):
            draw.text((x, top + 45), legend, font=body, fill=color, anchor="rm")
            x -= draw.textlength(legend, font=body) + 32
        peak = max(1, *(getattr(t, field) for t in week.values() for field, _, _ in series))
        base = top + 286
        draw.line((68, base, 1052, base), fill="#DDE5EF", width=2)
        for i, (day, totals) in enumerate(week.items()):
            center = 140 + i * 140
            draw.text((center, base + 26), f"{day:%d.%m}", font=small, anchor="mm", fill=gray)
            for j, (field, _, color) in enumerate(series):
                value = getattr(totals, field)
                cx = center + (2 * j - len(series) + 1) * 34
                y = base - round(value / peak * 175)
                if value:
                    draw.rounded_rectangle((cx - 24, y, cx + 24, base), radius=6, fill=color)
                draw.text((cx, y - 17), str(round(value)), font=small, fill=color, anchor="mm")

    plot(116, "Вода, мл", [("water", "Выпито", blue)])
    plot(494, "Калории, ккал", [("eaten", "Съедено", green), ("burned", "Сожжено", orange)])
    result = BytesIO()
    canvas.save(result, format="PNG")
    result.seek(0)
    return result
