import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from jose import JWTError, jwt
from sqlalchemy import and_, func, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.dependencies import get_current_user, require_role_manager
from app.db.database import get_db
from app.helpers.role_helpers import normalize_role_name
from app.model.document import Document
from app.model.document_membership import DocumentMembership
from app.model.document_permission import DocumentPermission
from app.model.ingestion_job import IngestionJob
from app.model.message_citation import MessageCitation
from app.model.role import Role
from app.model.user import User
from app.schemas.document import (
	ConfirmDocumentUploadRequest,
	ConfirmDocumentUploadResponse,
	DocumentListResponse,
	DocumentStatsResponse,
	DocumentQueueResponse,
	DocumentResponse,
	DocumentUploadResponse,
	IngestionJobDetailResponse,
	IngestionJobSummary,
)
from app.services.cloudflare_service import CloudflareR2Service
from app.services.qdrant_service import QdrantService
from app.tasks.ingestion_tasks import process_document_ingestion, sync_document_role_payload

router = APIRouter(prefix="/documents", tags=["documents"])
ingestion_jobs_router = APIRouter(prefix="/ingestion-jobs", tags=["ingestion-jobs"])
settings = get_settings()
logger = logging.getLogger(__name__)


SUPPORTED_MIME_TYPES = {"application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "text/markdown"}


def _compute_sha256(file_bytes: bytes) -> str:
	return hashlib.sha256(file_bytes).hexdigest()


def _validate_upload_file(file: UploadFile, file_bytes: bytes) -> tuple[str, int]:
	if not file_bytes:
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "EMPTY_FILE", "message": "Uploaded file is empty", "details": None})
	if len(file_bytes) > int(settings.INGESTION_MAX_FILE_SIZE_BYTES):
		raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail={"code": "FILE_TOO_LARGE", "message": "File exceeds size limit", "details": {"max_size_bytes": int(settings.INGESTION_MAX_FILE_SIZE_BYTES), "received_size_bytes": len(file_bytes)}})
	mime_type = (file.content_type or "application/octet-stream").lower()
	if mime_type not in SUPPORTED_MIME_TYPES:
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "UNSUPPORTED_FILE_TYPE", "message": "Unsupported file type", "details": {"supported_types": sorted(SUPPORTED_MIME_TYPES), "received_type": mime_type}})
	return mime_type, len(file_bytes)


def _create_upload_token(
	user_id: str,
	file_url: str,
	filename: str,
	mime_type: str | None,
	file_size_bytes: int,
	file_hash: str,
) -> str:
	expire = datetime.now(timezone.utc) + timedelta(minutes=15)
	payload = {
		"sub": user_id,
		"type": "document_upload",
		"exp": expire,
		"file_url": file_url,
		"filename": filename,
		"mime_type": mime_type,
		"file_size_bytes": file_size_bytes,
		"file_hash": file_hash,
	}
	return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm=settings.JWT_ALGORITHM)


def _decode_upload_token(upload_token: str) -> dict:
	try:
		payload = jwt.decode(upload_token, settings.JWT_ACCESS_SECRET, algorithms=[settings.JWT_ALGORITHM])
	except JWTError as exc:
		raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid upload token") from exc
	if payload.get("type") != "document_upload":
		raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid upload token type")
	return payload


def _store_file_locally(filename: str, file_bytes: bytes) -> str:
	safe_name = Path(filename).name or f"{uuid.uuid4()}.bin"
	save_dir = Path(settings.LOCAL_STORAGE_ROOT).resolve()
	save_dir.mkdir(parents=True, exist_ok=True)
	save_path = save_dir / f"{uuid.uuid4()}-{safe_name}"
	save_path.write_bytes(file_bytes)
	return f"file://{save_path.as_posix()}"


def _store_uploaded_file(file: UploadFile, file_bytes: bytes) -> str:
	safe_name = Path(file.filename or "upload.bin").name
	object_key = f"documents/{uuid.uuid4()}-{safe_name}"
	try:
		cloudflare = CloudflareR2Service()
		return cloudflare.upload_document_file(file_bytes=file_bytes, filename=object_key, content_type=file.content_type)
	except Exception:
		return _store_file_locally(safe_name, file_bytes)


def _validate_role_ids(db: Session, role_ids: list[uuid.UUID]) -> list[uuid.UUID]:
	unique_role_ids = sorted(set(role_ids))
	existing_role_ids = {role_id for (role_id,) in db.query(Role.id).filter(Role.id.in_(unique_role_ids)).all()}
	if len(existing_role_ids) != len(unique_role_ids):
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "VALIDATION_FAILED", "message": "One or more role_ids are invalid", "details": None})
	return unique_role_ids


def _get_document_role_names(db: Session, document_id: uuid.UUID) -> list[str]:
	role_names = [role_name for (role_name,) in db.query(Role.name).join(DocumentPermission, DocumentPermission.role_id == Role.id).filter(DocumentPermission.document_id == document_id).distinct().all() if role_name]
	return sorted(set(role_names))


def _serialize_ingestion_job(job: IngestionJob | None) -> IngestionJobSummary | None:
	if not job:
		return None
	return IngestionJobSummary(job_id=job.id, status=job.status, current_stage=job.current_stage, error_message=job.last_error, started_at=job.started_at, finished_at=job.finished_at, attempt_number=getattr(job, "attempt_number", None), created_at=job.created_at, updated_at=job.updated_at)


def _to_document_response(document: Document) -> DocumentResponse:
	role_ids = [permission.role_id for permission in document.permissions]
	latest_job = document.ingestion_jobs[-1] if document.ingestion_jobs else None
	return DocumentResponse(id=document.id, filename=document.filename, file_url=document.file_url, file_size_bytes=document.file_size_bytes, mime_type=document.mime_type, file_hash=document.file_hash or "", effective_date=document.effective_date, status=document.status, error_message=document.error_message, deleted_at=document.deleted_at, created_at=document.created_at, updated_at=document.updated_at, role_ids=role_ids, latest_job=_serialize_ingestion_job(latest_job))


def _validate_upload_payload(payload: ConfirmDocumentUploadRequest) -> None:
	if not payload.role_ids:
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "VALIDATION_FAILED", "message": "role_ids is required", "details": {"field": "role_ids"}})


def _reclaim_failed_duplicate(db: Session, file_hash: str) -> None:
	"""Free the active-hash slot when an earlier ingestion left a failed document.

	The DB enforces a partial unique index on file_hash for active (deleted_at IS NULL)
	documents. A failed document keeps that slot, so re-uploading the same file collides.
	If the active duplicate is in a `failed` state, soft-delete it (and best-effort purge
	its Qdrant points) so the user can simply upload the file again. Any non-failed
	duplicate is a genuine conflict and is surfaced as 409.
	"""
	existing = (
		db.query(Document)
		.options(selectinload(Document.ingestion_jobs))
		.filter(Document.file_hash == file_hash, Document.deleted_at.is_(None))
		.first()
	)
	if existing is None:
		return
	if existing.status != "failed":
		raise HTTPException(
			status_code=status.HTTP_409_CONFLICT,
			detail={"code": "CONFLICT", "message": "Duplicate document", "details": {"reason": "active_document_exists"}},
		)

	try:
		_delete_document_qdrant_payload(existing.id)
	except Exception:
		logger.exception("Best-effort Qdrant cleanup failed while reclaiming document_id=%s", existing.id)

	_mark_document_deleted(db, existing, error_message="superseded_by_reupload")
	for job in existing.ingestion_jobs:
		if job.status in {"queued", "running", "retrying"}:
			job.status = "failed"
			job.last_error = "superseded_by_reupload"
			job.finished_at = datetime.now(timezone.utc)
			db.add(job)
	db.commit()


def _persist_document_upload(
	db: Session,
	current_user: User,
	filename: str,
	file_url: str,
	file_size_bytes: int,
	mime_type: str,
	file_hash: str,
	effective_date: datetime | None,
	role_ids: list[uuid.UUID],
) -> Document:
	document = Document(user_id=current_user.id, filename=filename, file_url=file_url, file_size_bytes=file_size_bytes, mime_type=mime_type, file_hash=file_hash, effective_date=effective_date, status="pending")
	db.add(document)
	db.flush()
	for role_id in role_ids:
		db.add(DocumentPermission(role_id=role_id, document_id=document.id))
	db.add(DocumentMembership(user_id=current_user.id, document_id=document.id))
	db.add(IngestionJob(document_id=document.id, correlation_id=str(document.id), status="queued", stage_order=0))
	return document


def _enqueue_document_ingestion(document_id: uuid.UUID) -> str | None:
	try:
		logger.info(f"qnqueue running ")
		task = process_document_ingestion.delay(str(document_id))
		logger.info(f"enquue finish")
		return task.id
	except Exception as e:
		logger.exception("Failed to enqueue document ingestion for document_id=%s", document_id)
		logger.info(f"error running: {e}")
		return None


def _delete_document_qdrant_payload(document_id: uuid.UUID) -> None:
	qdrant_service = QdrantService(host=settings.QDRANT_HOST, collection=settings.QDRANT_COLLECTION)
	result = qdrant_service.scroll(filter_query={"must": [{"key": "document_id", "match": {"value": str(document_id)}}]}, limit=1000)
	point_ids: list[str] = []
	if isinstance(result, dict):
		for point in result.get("result", {}).get("points", []) or result.get("points", []) or []:
			if isinstance(point, dict) and point.get("id") is not None:
				point_ids.append(str(point["id"]))
	if point_ids:
		qdrant_service.delete_points(point_ids)


def _mark_document_deleted(db: Session, document: Document, error_message: str | None = None) -> None:
	document.status = "deleted"
	document.deleted_at = datetime.now(timezone.utc)
	document.error_message = error_message
	db.add(document)
	# §5.1 — convergence point for ALL soft-delete paths (explicit delete + reupload
	# supersede). Mark historical citations of this document as orphaned so reopened
	# threads can disable the source link. §5.2 — only citations are touched; the
	# assistant message text is never modified.
	db.query(MessageCitation).filter(MessageCitation.document_id == document.id).update(
		{MessageCitation.is_orphaned: True}, synchronize_session=False
	)


@router.post("", response_model=ConfirmDocumentUploadResponse)
async def create_document(
	file: UploadFile = File(...),
	role_ids: list[uuid.UUID] = Form(...),
	effective_date: datetime | None = Form(default=None),
	db: Session = Depends(get_db),
	current_user: User = Depends(require_role_manager),
):
	file_bytes = await file.read()
	mime_type, file_size = _validate_upload_file(file, file_bytes)
	file_hash = _compute_sha256(file_bytes)
	file_url = _store_uploaded_file(file, file_bytes)
	unique_role_ids = _validate_role_ids(db, role_ids)

	_reclaim_failed_duplicate(db, file_hash)

	try:
		document = _persist_document_upload(
			db,
			current_user,
			file.filename or "uploaded-file",
			file_url,
			file_size,
			mime_type,
			file_hash,
			effective_date,
			unique_role_ids,
		)
		logger.info(f"document running: {document}")
		db.commit()
		db.refresh(document)
	except IntegrityError as exc:
		db.rollback()
		logger.exception("Failed to persist document upload due to integrity error")
		raise HTTPException(
			status_code=status.HTTP_409_CONFLICT,
			detail={"code": "CONFLICT", "message": "Duplicate document", "details": {"reason": str(exc.orig)}},
		)

	task_id = _enqueue_document_ingestion(document.id)
	logger.info(f"task_id running: {task_id}")
	return ConfirmDocumentUploadResponse(
		message="Document created and ingestion queued" if task_id else "Document created; ingestion queue unavailable",
		document=_to_document_response(document),
		task_id=task_id,
		merged=False,
		qdrant_sync_queued=False,
	)


@router.post("/upload", response_model=DocumentUploadResponse)
async def upload_document_file(file: UploadFile = File(...), db: Session = Depends(get_db), current_user: User = Depends(require_role_manager)):
	file_bytes = await file.read()
	mime_type, file_size = _validate_upload_file(file, file_bytes)
	file_hash = _compute_sha256(file_bytes)
	file_url = _store_uploaded_file(file, file_bytes)
	upload_token = _create_upload_token(user_id=str(current_user.id), file_url=file_url, filename=file.filename or "uploaded-file", mime_type=mime_type, file_size_bytes=file_size, file_hash=file_hash)
	return DocumentUploadResponse(upload_token=upload_token, filename=file.filename or "uploaded-file", file_url=file_url, file_hash=file_hash, file_size_bytes=file_size, mime_type=mime_type)


@router.post("/confirm", response_model=ConfirmDocumentUploadResponse)
def confirm_upload(payload: ConfirmDocumentUploadRequest, db: Session = Depends(get_db), current_user: User = Depends(require_role_manager)):
	_validate_upload_payload(payload)
	unique_role_ids = _validate_role_ids(db, payload.role_ids)
	upload_payload: dict | None = None
	resolved_hash = str(payload.file_hash or "").strip().lower()
	if payload.upload_token:
		upload_payload = _decode_upload_token(payload.upload_token)
		if upload_payload.get("sub") != str(current_user.id):
			raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Upload token does not belong to user")
		resolved_hash = str(upload_payload.get("file_hash", "")).strip().lower()
	if not resolved_hash:
		raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "VALIDATION_FAILED", "message": "Missing file hash", "details": None})
	if upload_payload is None:
		raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "CONFLICT", "message": "Document does not exist yet. Please upload the file first.", "details": None})
	try:
		document = _persist_document_upload(db, current_user, str(upload_payload.get("filename", "uploaded-file")), str(upload_payload.get("file_url", "")), int(upload_payload.get("file_size_bytes", 0) or 0), str(upload_payload.get("mime_type") or "application/octet-stream"), resolved_hash, payload.effective_date, unique_role_ids)
		db.commit()
		db.refresh(document)
	except IntegrityError as exc:
		db.rollback()
		logger.exception("Failed to confirm document upload due to integrity error")
		raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "CONFLICT", "message": "Duplicate document", "details": {"reason": str(exc.orig)}})
	task_id = _enqueue_document_ingestion(document.id)
	return ConfirmDocumentUploadResponse(message="Upload confirmed and ingestion queued" if task_id else "Upload confirmed; ingestion queue unavailable", document=_to_document_response(document), task_id=task_id, merged=False, qdrant_sync_queued=False)


@router.get("", response_model=DocumentListResponse)
def list_documents(
	status_filter: str | None = Query(default=None, alias="status"),
	include_deleted: bool = Query(default=False),
	search: str | None = Query(default=None),
	limit: int = Query(default=50, ge=1, le=200),
	offset: int = Query(default=0, ge=0),
	db: Session = Depends(get_db),
	current_user: User = Depends(get_current_user),
):
	_ = current_user
	query = db.query(Document).options(selectinload(Document.permissions), selectinload(Document.ingestion_jobs))
	if not include_deleted:
		query = query.filter(Document.deleted_at.is_(None))
	if status_filter and status_filter.strip():
		query = query.filter(Document.status == status_filter.strip().lower())
	if search and search.strip():
		term = f"%{search.strip().lower()}%"
		query = query.filter(func.lower(Document.filename).like(term))

	total = query.count()
	documents = query.order_by(Document.created_at.desc()).offset(offset).limit(limit).all()
	return DocumentListResponse(items=[_to_document_response(document) for document in documents], total=total, total_count=total)


@router.get("/stats", response_model=DocumentStatsResponse)
def get_document_stats(db: Session = Depends(get_db), current_user: User = Depends(require_role_manager)):
	_ = current_user
	rows = (
		db.query(Document.status, func.count(Document.id))
		.group_by(Document.status)
		.all()
	)
	counts = {status: int(count) for status, count in rows}
	deleted = counts.get("deleted", 0)
	failed = counts.get("failed", 0)
	pending = counts.get("pending", 0)
	processing = counts.get("processing", 0)
	ready = counts.get("ready", 0)
	# "total" = only successfully ingested documents
	total = ready
	return DocumentStatsResponse(
		total=total,
		pending=pending,
		processing=processing,
		ready=ready,
		failed=failed,
		deleted=deleted,
	)



@router.get("/queue", response_model=DocumentQueueResponse)
def get_document_queue(
	include_failed: bool = Query(default=False),
	db: Session = Depends(get_db),
	current_user: User = Depends(require_role_manager),
):
	_ = current_user
	statuses = ["pending", "processing"]
	if include_failed:
		statuses.append("failed")

	documents = (
		db.query(Document)
		.filter(Document.status.in_(statuses), Document.deleted_at.is_(None))
		.order_by(Document.created_at.desc())
		.all()
	)
	return DocumentQueueResponse(items=[
		{
			"id": document.id,
			"filename": document.filename,
			"file_size_bytes": document.file_size_bytes,
			"mime_type": document.mime_type,
			"status": document.status,
			"error_message": document.error_message,
			"created_at": document.created_at,
			"updated_at": document.updated_at,
		}
		for document in documents
	], total=len(documents))


@router.get("/roles")
def list_document_roles(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
	_ = current_user
	roles = db.query(Role).order_by(Role.name.asc()).all()
	return [
		{
			"id": role.id,
			"name": normalize_role_name(role.name),
			"description": role.description,
		}
		for role in roles
	]


@router.delete("/{document_id}", response_model=DocumentResponse)
def delete_document(document_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(require_role_manager)):
	document = db.query(Document).options(selectinload(Document.permissions), selectinload(Document.ingestion_jobs)).filter(Document.id == document_id).first()
	if not document:
		raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
	if document.deleted_at is not None:
		return _to_document_response(document)
	try:
		_delete_document_qdrant_payload(document.id)
	except Exception:
		logger.exception("Failed to delete Qdrant payload for document_id=%s", document.id)
		raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail={"code": "QDRANT_DELETE_FAILED", "message": "Failed to remove document chunks from retrieval index", "details": None})
	_mark_document_deleted(db, document)
	for job in document.ingestion_jobs:
		if job.status in {"queued", "running", "retrying"}:
			job.status = "failed"
			job.last_error = "document_deleted"
			job.finished_at = datetime.now(timezone.utc)
			db.add(job)
	db.commit()
	db.refresh(document)
	return _to_document_response(document)


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
	document = db.query(Document).options(selectinload(Document.permissions), selectinload(Document.ingestion_jobs)).filter(Document.id == document_id).first()
	if not document:
		raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
	allowed_roles = set(_get_document_role_names(db, document.id))
	user_roles = {normalize_role_name(current_user.role_ref.name) if current_user.role_ref else normalize_role_name(current_user.role or "")}
	if allowed_roles and not (allowed_roles & user_roles):
		raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
	return _to_document_response(document)


@ingestion_jobs_router.get("/{job_id}", response_model=IngestionJobDetailResponse)
def get_ingestion_job(job_id: uuid.UUID, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
	job = (
		db.query(IngestionJob)
		.join(Document, Document.id == IngestionJob.document_id)
		.options(selectinload(IngestionJob.document).selectinload(Document.permissions))
		.filter(IngestionJob.id == job_id)
		.first()
	)
	if not job:
		raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ingestion job not found")

	allowed_roles = set(_get_document_role_names(db, job.document_id))
	user_roles = {normalize_role_name(current_user.role_ref.name) if current_user.role_ref else normalize_role_name(current_user.role or "")}
	if allowed_roles and not (allowed_roles & user_roles):
		raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

	return IngestionJobDetailResponse(
		job_id=job.id,
		document_id=job.document_id,
		status=job.status,
		current_stage=job.current_stage,
		error_message=job.last_error,
		started_at=job.started_at,
		finished_at=job.finished_at,
		attempt_number=getattr(job, "attempt_number", None),
		created_at=job.created_at,
		updated_at=job.updated_at,
	)
