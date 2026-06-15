"""Общий Celery-клиент. Бот использует его для постановки задач (send_task),
воркер — для регистрации и выполнения задач из worker.tasks."""
from __future__ import annotations

from celery import Celery

from .config import settings

celery_app = Celery(
    "apm",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["services.worker.tasks"],   # импортируется только в процессе воркера
)
celery_app.conf.task_default_queue = "default"
