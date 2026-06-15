# Тонкий worker: НЕТ Playwright, НЕТ X11. Только координация + crypto + БД.
# python:3.12-slim — multi-arch, на Apple Silicon собирается нативно и быстро.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1

COPY services/worker/requirements.txt /tmp/req.txt
RUN pip install --no-cache-dir -r /tmp/req.txt

COPY . /app

CMD ["celery", "-A", "shared.queue:celery_app", "worker", "-l", "info", "--concurrency=4"]
