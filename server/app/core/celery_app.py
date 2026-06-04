from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "smartcope",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.tasks.ingestion_tasks"],
)

celery_app.conf.update(
    task_track_started=True,
    broker_connection_retry_on_startup=True,
    task_routes={
        "app.tasks.ingestion_tasks.process_document_ingestion": {"queue": "ingestion_heavy"},
        # Bạn có thể thêm các task khác ứng với worker-light hoặc maintenance ở đây
    }
)
