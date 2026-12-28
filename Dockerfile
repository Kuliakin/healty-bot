FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DB_PATH=/data/diary.sqlite3
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home diary \
    && install -d -o diary -g diary /data

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py tracker.py services.py chart.py views.py forms.py records.py dialog.py test_*.py ./
USER diary
RUN python -m unittest -v
CMD ["python", "bot.py"]
