import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.db.database import SessionLocal
from app.services.embedding_factory import is_sparse_model_ready, warm_sparse_model
from app.services.reingest_metrics import log_reingest_pending_count
from app import model  # noqa: F401
from app.routers.auth import router as auth_router
from app.routers.chatbot import router as chatbot_router
from app.routers.items import ingestion_jobs_router, router as document_router
from app.routers.qdrant import router as qdrant_router
from app.routers.retrieval import router as retrieval_router
from app.routers.role_management import router as role_management_router

settings = get_settings()
logger = logging.getLogger(__name__)

app = FastAPI(title="SmartCope API")


@app.on_event("startup")
def startup_tasks() -> None:
    if warm_sparse_model():
        logger.info("sparse_model_warm_ok model=%s", settings.SPARSE_EMBEDDING_MODEL)
    else:
        logger.error("sparse_model_warm_failed model=%s", settings.SPARSE_EMBEDDING_MODEL)

    db = SessionLocal()
    try:
        log_reingest_pending_count(db)
    except Exception:
        logger.exception("reingest_pending_count_startup_failed")
    finally:
        db.close()

app.add_middleware(
	CORSMiddleware,
	allow_origins=settings.cors_origins_list,
	allow_credentials=True,
	allow_methods=["*"],
	allow_headers=["*"],
)

app.include_router(auth_router, prefix="/api")
app.include_router(chatbot_router, prefix="/api")
app.include_router(document_router, prefix="/api")
app.include_router(ingestion_jobs_router, prefix="/api")
app.include_router(qdrant_router, prefix="/api")
app.include_router(retrieval_router, prefix="/api")
app.include_router(role_management_router, prefix="/api")


@app.get("/healthz")
def health_check():
	ready = is_sparse_model_ready()
	body = {
		"status": "ok" if ready else "degraded",
		"sparse_embedding_model": settings.SPARSE_EMBEDDING_MODEL,
		"sparse_model_ready": ready,
	}
	if not ready:
		return JSONResponse(status_code=503, content=body)
	return body
