from __future__ import annotations

import logging
from pathlib import Path
from backend.app.core.config import settings
from backend.app.core.errors import ApiError


logger = logging.getLogger(__name__)


class StorageService:
    """Stores and retrieves receipt images, transfer screenshots, and audio files on Google Cloud Storage or local disk with strict path traversal protection."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (base_dir or settings.storage_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._gcs_bucket = None
        if settings.gcp_project and settings.gcs_bucket:
            try:
                from google.cloud import storage

                client = storage.Client(project=settings.gcp_project)
                self._gcs_bucket = client.bucket(settings.gcs_bucket)
            except Exception as exc:
                logger.warning("GCS client initialization warning: %s", exc)
                self._gcs_bucket = None

    def _safe_local_path(self, storage_path: str) -> Path:
        clean_rel = (storage_path or "").lstrip("/\\")
        if not clean_rel:
            raise ApiError(
                status_code=400,
                code="PATH_TRAVERSAL_BLOCKED",
                message="Đường dẫn lưu trữ chứng từ không hợp lệ (Path Traversal bị chặn).",
            )
        resolved = (self.base_dir / clean_rel).resolve()
        if self.base_dir not in resolved.parents:
            raise ApiError(
                status_code=400,
                code="PATH_TRAVERSAL_BLOCKED",
                message="Đường dẫn lưu trữ chứng từ không hợp lệ (Path Traversal bị chặn).",
            )
        return resolved

    def _canonical_blob_key(self, local_file: Path) -> str:
        return local_file.relative_to(self.base_dir).as_posix()

    def save_bytes(self, storage_path: str, data: bytes, mime_type: str) -> str:
        local_file = self._safe_local_path(storage_path)
        blob_key = self._canonical_blob_key(local_file)
        gcs_uploaded = False
        if self._gcs_bucket is not None:
            try:
                blob = self._gcs_bucket.blob(blob_key)
                blob.upload_from_string(data, content_type=mime_type)
                gcs_uploaded = True
            except Exception as exc:
                logger.warning("GCS upload warning for %s: %s", blob_key, exc)
                if settings.is_cloud_run:
                    raise ApiError(
                        status_code=503,
                        code="STORAGE_UNAVAILABLE",
                        message="Không thể lưu tệp chứng từ lên Cloud Storage lúc này. Vui lòng thử lại sau.",
                    ) from exc

        if not (gcs_uploaded and settings.is_cloud_run):
            local_file.parent.mkdir(parents=True, exist_ok=True)
            local_file.write_bytes(data)
        return blob_key

    def read_bytes(self, storage_path: str, preset_hint: str | None = None) -> bytes:
        local_file = self._safe_local_path(storage_path)
        if local_file.exists() and local_file.is_file():
            return local_file.read_bytes()

        if self._gcs_bucket is not None:
            blob_key = self._canonical_blob_key(local_file)
            try:
                blob = self._gcs_bucket.blob(blob_key)
                if blob.exists():
                    data = blob.download_as_bytes()
                    if not settings.is_cloud_run:
                        local_file.parent.mkdir(parents=True, exist_ok=True)
                        local_file.write_bytes(data)
                    return data
            except Exception as exc:
                logger.warning("GCS download warning for %s: %s", blob_key, exc)

        raise ApiError(
            status_code=404,
            code="NOT_FOUND",
            message="Không tìm thấy tệp chứng từ gốc.",
        )

    def delete_bytes(self, storage_path: str) -> None:
        """Safely remove an orphaned file from local storage and GCS (if configured)."""
        if not storage_path:
            return
        local_file = self._safe_local_path(storage_path)
        blob_key = self._canonical_blob_key(local_file)
        try:
            if local_file.exists() and local_file.is_file():
                local_file.unlink(missing_ok=True)
        except Exception:
            pass
        if self._gcs_bucket is not None:
            try:
                blob = self._gcs_bucket.blob(blob_key)
                if blob.exists():
                    blob.delete()
            except Exception:
                pass


storage_service = StorageService()
