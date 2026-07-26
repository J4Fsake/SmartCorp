import logging

from celery import Celery
from celery.signals import worker_process_init

from app.core.config import get_settings

logger = logging.getLogger(__name__)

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
        "app.tasks.ingestion_tasks.reconcile_stale_ingestion_jobs": {"queue": "maintenance"},
    },
    beat_schedule={
        "reconcile-stale-ingestion-jobs": {
            "task": "app.tasks.ingestion_tasks.reconcile_stale_ingestion_jobs",
            "schedule": 300.0,
        },
    },
)


@worker_process_init.connect
def warm_sparse_model_on_worker_start(**_kwargs) -> None:
    from app.services.embedding_factory import warm_sparse_model

    if warm_sparse_model():
        logger.info("celery_sparse_model_warm_ok")
    else:
        logger.error("celery_sparse_model_warm_failed")
