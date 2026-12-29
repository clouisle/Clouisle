"""
通用文件上传接口
"""

import logging
import os
import uuid
import hashlib
import hmac
import mimetypes
from pathlib import Path
from datetime import datetime
from io import BytesIO
from typing import Annotated, Any

from fastapi import APIRouter, Depends, UploadFile, File, Query, Header, Request
from PIL import Image
from pydantic import BaseModel, Field

from app.api import deps
from app.core.config import settings
from app.core.i18n import t
from app.models.api_key import APIKey
from app.models.asset import Asset, AssetScopeRef, AssetSource, AssetStatus

from app.models.user import User
from app.schemas.response import Response, ResponseCode, BusinessError, success
from app.services.file_parser import (
    file_parser_service,
    FileParseConfig,
)
from app.services.asset import asset_service
from app.services.asset_access import (
    COLSLAND_BOT_AVATAR_CATEGORY,
    PROTECTED_FILE_CATEGORIES,
    authorize_agent_log_asset,
    authorize_protected_asset,
)
from app.services.audit_log import AuditLogService
from app.services.media_signing import verify_media_signature
from app.services.upload_storage import get_upload_storage_backend

logger = logging.getLogger(__name__)

router = APIRouter()

# 上传配置
# 统一使用项目根目录的 uploads/ 文件夹
UPLOAD_DIR = os.path.join(
    os.path.dirname(
        os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
        )
    ),
    "uploads",
)
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
SANDBOX_ARTIFACT_CATEGORY = "sandbox-artifacts"
ALLOWED_IMAGE_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/svg+xml",
    "image/x-icon",
    "image/vnd.microsoft.icon",
}
COLSLAND_BOT_AVATAR_FORMATS = ("JPEG", "PNG", "GIF", "WEBP")
ALLOWED_AUDIO_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/ogg",
    "audio/webm",
    "audio/mp4",
    "audio/x-m4a",
    "audio/flac",
}
ALLOWED_VIDEO_TYPES = {
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "video/x-msvideo",
    "video/x-matroska",
}
ALLOWED_DOCUMENT_TYPES = {
    "application/pdf",
    "text/plain",
    "text/markdown",
    "text/html",
    "text/csv",
    "application/json",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
}

# 文件类型到扩展名映射
MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/x-icon": ".ico",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-msvideo": ".avi",
    "video/x-matroska": ".mkv",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/webm": ".weba",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/flac": ".flac",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/html": ".html",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.ms-powerpoint": ".ppt",
}

UPLOAD_ROOT = Path(UPLOAD_DIR).resolve()
DEFAULT_BINARY_EXT = ".bin"
SANDBOX_ARTIFACT_SIGNATURE_TTL_SECONDS = 300


async def _upload_storage():
    return await get_upload_storage_backend(UPLOAD_ROOT)


async def validate_upload_storage_config() -> None:
    storage = await _upload_storage()
    await storage.validate()


def _validate_path_segment(value: str, field_name: str) -> str:
    """Allow only simple path segments to prevent traversal."""
    if not value or value in {".", ".."}:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="invalid_upload_path_segment",
            data={"field_name": field_name},
        )

    if any(sep in value for sep in (os.sep, os.altsep) if sep):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="invalid_upload_path_segment",
            data={"field_name": field_name},
        )

    return value


def _resolve_upload_path(*parts: str) -> Path:
    """Resolve a path under the upload root and reject traversal."""
    candidate = UPLOAD_ROOT.joinpath(*parts).resolve()
    if candidate != UPLOAD_ROOT and UPLOAD_ROOT not in candidate.parents:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="access_denied",
            status_code=403,
        )
    return candidate


def get_file_hash(content: bytes) -> str:
    """计算文件 MD5 哈希"""
    return hashlib.md5(content).hexdigest()


def infer_extension(
    content_type: str | None = None,
    filename: str | None = None,
    default: str = DEFAULT_BINARY_EXT,
) -> str:
    """Infer a safe extension from content type or filename."""
    if content_type:
        inferred = MIME_TO_EXT.get(content_type)
        if inferred:
            return inferred
        guessed = mimetypes.guess_extension(content_type, strict=False)
        if guessed:
            return guessed

    suffix = Path(filename or "").suffix.lower()
    if suffix:
        return suffix

    return default


def build_unique_upload_filename(
    content: bytes,
    *,
    content_type: str | None = None,
    filename: str | None = None,
    extension: str | None = None,
) -> str:
    """Build a unique upload filename using content hash and extension."""
    file_hash = get_file_hash(content)[:8]
    ext = extension or infer_extension(content_type=content_type, filename=filename)
    return _validate_path_segment(
        f"{uuid.uuid4().hex[:12]}_{file_hash}{ext}", "filename"
    )


def get_dated_upload_dir(
    category: str, date_path: str | None = None
) -> tuple[Path, str]:
    """Return the dated upload directory and normalized date path."""
    category = _validate_path_segment(category, "category")
    resolved_date_path = date_path or datetime.now().strftime("%Y/%m")
    save_dir = _resolve_upload_path(category, *resolved_date_path.split("/"))
    return save_dir, resolved_date_path


def get_upload_path(category: str, filename: str) -> str:
    """获取上传路径，按日期和类别组织"""
    save_dir, _ = get_dated_upload_dir(category)
    return str(save_dir / _validate_path_segment(filename, "filename"))


def get_file_url(category: str, date_path: str, filename: str) -> str:
    """生成文件访问 URL"""
    return f"/api/v1/upload/files/{category}/{date_path}/{filename}"


async def save_generated_upload(
    *,
    content: bytes,
    category: str,
    content_type: str | None = None,
    filename: str | None = None,
    extension: str | None = None,
) -> dict[str, Any]:
    """Save generated bytes under the uploads directory and return metadata."""
    safe_category = _validate_path_segment(category, "category")
    unique_filename = build_unique_upload_filename(
        content,
        content_type=content_type,
        filename=filename,
        extension=extension,
    )
    _, date_path = get_dated_upload_dir(safe_category)
    storage_key = f"{safe_category}/{date_path}/{unique_filename}"
    storage_path = await (await _upload_storage()).save(
        storage_key,
        content,
        content_type=content_type,
    )

    return {
        "path": storage_path,
        "storage_key": storage_key,
        "url": get_file_url(safe_category, date_path, unique_filename),
        "filename": unique_filename,
        "size": len(content),
        "content_type": content_type,
    }


def _validate_upload_size(content: bytes, *, max_size: int = MAX_FILE_SIZE) -> None:
    if len(content) > max_size:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_too_large",
            data={"max_size": max_size, "actual_size": len(content)},
        )


def _validate_sandbox_artifact_signature(
    *,
    content: bytes,
    filename: str,
    timestamp: str | None,
    signature: str | None,
) -> None:
    if not timestamp or not signature:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="not_authenticated",
            status_code=401,
        )

    try:
        timestamp_value = int(timestamp)
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="not_authenticated",
            status_code=401,
        ) from exc

    now_ts = int(datetime.now().timestamp())
    if abs(now_ts - timestamp_value) > SANDBOX_ARTIFACT_SIGNATURE_TTL_SECONDS:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="not_authenticated",
            status_code=401,
        )

    digest = hashlib.sha256(content).hexdigest()
    payload = f"{timestamp}:{filename}:{digest}".encode("utf-8")
    expected = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="not_authenticated",
            status_code=401,
        )


def _validate_allowed_content_type(
    *,
    content_type: str | None,
    filename: str | None,
    allowed_types: set[str],
) -> str:
    resolved_content_type = content_type
    if resolved_content_type not in allowed_types:
        safe_filename = filename or ""
        if safe_filename and file_parser_service.is_supported(safe_filename):
            resolved_content_type = file_parser_service.get_mime_type(safe_filename)
    if resolved_content_type not in allowed_types:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="invalid_file_type",
            data={"allowed": list(allowed_types)},
        )
    return resolved_content_type


@router.post("/image", response_model=Response[dict])
async def upload_image(
    request: Request,
    file: UploadFile = File(...),
    category: str = Query("general", description="文件分类：general, avatar, icon 等"),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """
    上传图片文件

    - 支持格式：JPEG, PNG, GIF, WebP, SVG, ICO
    - 最大大小：10MB
    - 返回文件 URL
    """
    category = _validate_path_segment(category, "category")

    # 验证文件类型
    content_type = file.content_type
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="invalid_file_type",
            data={"allowed": list(ALLOWED_IMAGE_TYPES)},
        )

    # 读取文件内容
    is_bot_avatar = category == COLSLAND_BOT_AVATAR_CATEGORY
    content = await file.read(MAX_FILE_SIZE + 1) if is_bot_avatar else await file.read()

    # 验证文件大小
    _validate_upload_size(content)

    if is_bot_avatar:
        try:
            with Image.open(
                BytesIO(content), formats=COLSLAND_BOT_AVATAR_FORMATS
            ) as image:
                if image.get_format_mimetype() != content_type:
                    raise ValueError("Avatar MIME type does not match image format")
                image.verify()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="invalid_file_type",
                data={"allowed": list(COLSLAND_BOT_AVATAR_FORMATS)},
            ) from exc

    upload_info = await save_generated_upload(
        content=content,
        category=category,
        content_type=content_type,
        filename=file.filename,
    )
    asset = await asset_service.register_bytes(
        storage_key=upload_info["storage_key"],
        original_filename=file.filename or upload_info["filename"],
        content_type=content_type,
        content=content,
        source=AssetSource.UPLOAD,
        team_id=None,
        created_by_id=current_user.id,
        provenance={
            "category": category,
            **({"colsland_bot_avatar": True} if is_bot_avatar else {}),
        },
    )

    await AuditLogService.log(
        user=current_user,
        action="upload_image",
        resource_type="file",
        resource_id=None,
        resource_name=file.filename,
        operation="create",
        status="success",
        request=request,
        metadata={
            "category": category,
            "content_type": content_type,
            "size": upload_info["size"],
            "url": upload_info["url"],
        },
    )

    return success(
        data={
            "asset_id": str(asset.id),
            "url": upload_info["url"],
            "filename": upload_info["filename"],
            "original_name": file.filename,
            "size": upload_info["size"],
            "content_type": content_type,
        },
        msg_key="file_uploaded",
    )


@router.post("/file", response_model=Response[dict])
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    category: str = Query("general", description="文件分类"),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """
    上传通用文件

    - 支持格式：图片、PDF、文本文档
    - 最大大小：10MB
    """
    return await _store_uploaded_file(request, file, category, current_user)


async def _store_uploaded_file(
    request: Request,
    file: UploadFile,
    category: str,
    current_user: User,
    *,
    api_key: APIKey | None = None,
    agent_id: uuid.UUID | None = None,
    workflow_id: uuid.UUID | None = None,
) -> Any:
    category = _validate_path_segment(category, "category")

    allowed_types = ALLOWED_IMAGE_TYPES | ALLOWED_DOCUMENT_TYPES
    content_type = _validate_allowed_content_type(
        content_type=file.content_type,
        filename=file.filename,
        allowed_types=allowed_types,
    )

    content = await file.read()

    _validate_upload_size(content)

    upload_info = await save_generated_upload(
        content=content,
        category=category,
        content_type=content_type,
        filename=file.filename,
    )
    asset = await asset_service.register_bytes(
        storage_key=upload_info["storage_key"],
        original_filename=file.filename or upload_info["filename"],
        content_type=content_type,
        content=content,
        source=AssetSource.UPLOAD,
        team_id=None,
        created_by_id=current_user.id,
        provenance={
            "category": category,
            **(
                {
                    "upload_api_key_id": str(api_key.id),
                    **(
                        {"upload_workflow_id": str(workflow_id)}
                        if workflow_id is not None
                        else {"upload_agent_id": str(agent_id)}
                    ),
                }
                if api_key is not None
                else {}
            ),
        },
    )

    await AuditLogService.log(
        user=current_user,
        action="upload_file",
        resource_type="file",
        resource_id=None,
        resource_name=file.filename,
        operation="create",
        status="success",
        request=request,
        api_key=api_key,
        metadata={
            "category": category,
            "content_type": content_type,
            "size": upload_info["size"],
            "url": upload_info["url"],
        },
    )

    return success(
        data={
            "asset_id": str(asset.id),
            "url": upload_info["url"],
            "filename": upload_info["filename"],
            "original_name": file.filename,
            "size": upload_info["size"],
            "content_type": content_type,
        },
        msg_key="file_uploaded",
    )


@router.post("/sandbox-artifact", response_model=Response[dict])
async def upload_sandbox_artifact(
    request: Request,
    file: UploadFile = File(...),
    authenticated: tuple[User, APIKey | None] | None = Depends(
        deps.get_current_user_or_api_key_optional
    ),
    sandbox_artifact_timestamp: str | None = Header(
        None, alias="X-Sandbox-Artifact-Timestamp"
    ),
    sandbox_artifact_signature: str | None = Header(
        None, alias="X-Sandbox-Artifact-Signature"
    ),
) -> Any:
    if not file.filename:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_required",
        )

    content_type = (
        file.content_type
        or mimetypes.guess_type(file.filename)[0]
        or "application/octet-stream"
    )
    content = await file.read()
    _validate_upload_size(
        content,
        max_size=int(settings.SANDBOX_ARTIFACT_MAX_FILE_SIZE_MB * 1024 * 1024),
    )

    if authenticated is None:
        _validate_sandbox_artifact_signature(
            content=content,
            filename=file.filename,
            timestamp=sandbox_artifact_timestamp,
            signature=sandbox_artifact_signature,
        )

    upload_info = await save_generated_upload(
        content=content,
        category=SANDBOX_ARTIFACT_CATEGORY,
        content_type=content_type,
        filename=file.filename,
    )

    # Log audit for authenticated users (skip for signature-only uploads)
    if authenticated is not None:
        user, api_key = authenticated
        await AuditLogService.log(
            user=user,
            action="upload_sandbox_artifact",
            resource_type="file",
            resource_id=None,
            resource_name=file.filename,
            operation="create",
            status="success",
            request=request,
            api_key=api_key,
            metadata={
                "content_type": content_type,
                "size": upload_info["size"],
                "url": upload_info["url"],
            },
        )

    return success(
        data={
            "path": upload_info["path"],
            "url": upload_info["url"],
            "filename": upload_info["filename"],
            "size": upload_info["size"],
            "content_type": upload_info["content_type"],
        },
        msg_key="file_uploaded",
    )


@router.get("/files/{category}/{year}/{month}/{filename}")
async def get_file(
    category: str,
    year: str,
    month: str,
    filename: str,
    exp: int | None = Query(None),
    sig: str | None = Query(None),
    authenticated: tuple[User, APIKey | None] | None = Depends(
        deps.get_current_user_or_api_key_optional
    ),
    log_conversation_id: Annotated[uuid.UUID | None, Query()] = None,
) -> Any:
    """Return public uploads or an authorized scoped generated asset."""
    category = _validate_path_segment(category, "category")
    year = _validate_path_segment(year, "year")
    month = _validate_path_segment(month, "month")
    filename = _validate_path_segment(filename, "filename")
    storage_key = f"{category}/{year}/{month}/{filename}"
    is_protected = category in PROTECTED_FILE_CATEGORIES
    if not is_protected:
        asset = await Asset.filter(storage_key=storage_key).first()
        is_protected = bool(
            asset and await AssetScopeRef.filter(asset_id=asset.id).exists()
        )
    if is_protected:
        if log_conversation_id is not None:
            if authenticated is None or authenticated[1] is not None:
                raise BusinessError(
                    code=ResponseCode.UNAUTHORIZED,
                    msg_key="not_authenticated",
                    status_code=401,
                )
            await authorize_agent_log_asset(
                storage_key, conversation_id=log_conversation_id, user=authenticated[0]
            )
        elif verify_media_signature(storage_key, exp, sig):
            asset = await Asset.filter(
                storage_key=storage_key, status=AssetStatus.AVAILABLE
            ).first()
            if asset is None:
                raise BusinessError(
                    code=ResponseCode.NOT_FOUND,
                    msg_key="file_not_found",
                    status_code=404,
                )
        else:
            await authorize_protected_asset(storage_key, authenticated=authenticated)
    storage = await _upload_storage()

    if not await storage.exists(storage_key):
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="file_not_found",
            status_code=404,
        )

    return await storage.response(storage_key)


@router.delete(
    "/files/{category}/{year}/{month}/{filename}", response_model=Response[None]
)
async def delete_file(
    category: str,
    year: str,
    month: str,
    filename: str,
    request: Request,
    current_user: User = Depends(deps.get_current_active_superuser),
) -> Any:
    """
    删除上传的文件（仅管理员）
    """
    category = _validate_path_segment(category, "category")
    year = _validate_path_segment(year, "year")
    month = _validate_path_segment(month, "month")
    filename = _validate_path_segment(filename, "filename")
    storage_key = f"{category}/{year}/{month}/{filename}"
    storage = await _upload_storage()

    if not await storage.exists(storage_key):
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="file_not_found",
        )

    await storage.delete(storage_key)

    await AuditLogService.log(
        user=current_user,
        action="delete_file",
        resource_type="file",
        resource_id=None,
        resource_name=f"{category}/{year}/{month}/{filename}",
        operation="delete",
        status="success",
        request=request,
        metadata={
            "category": category,
            "path": f"{year}/{month}/{filename}",
        },
    )

    return success(msg_key="file_deleted")


# ============ File Parsing Endpoints ============


class FileParseRequest(BaseModel):
    """Request for file parsing configuration"""

    max_content_length: int = Field(
        default=100000,
        ge=1000,
        le=500000,
        description="Maximum content length in characters",
    )
    truncate_strategy: str = Field(
        default="end",
        description="Truncation strategy: 'end', 'start', 'middle'",
    )


class FileParseResponse(BaseModel):
    """Response for parsed file"""

    filename: str
    content: str
    mime_type: str
    size: int
    truncated: bool
    original_length: int | None = None
    title: str | None = None


# Allowed file types for parsing
ALLOWED_PARSE_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "text/plain",
    "text/markdown",
    "text/csv",
    "application/json",
    "text/html",
}

# Max file size for parsing (10MB)
MAX_PARSE_FILE_SIZE = 10 * 1024 * 1024


@router.post("/parse", response_model=Response[FileParseResponse])
async def parse_file(
    file: UploadFile = File(...),
    max_content_length: int = Query(
        default=100000,
        ge=1000,
        le=500000,
        description="Maximum content length in characters",
    ),
    truncate_strategy: str = Query(
        default="end",
        description="Truncation strategy: 'end', 'start', 'middle'",
    ),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Parse a file and extract text content using MarkItDown.

    Supported formats:
    - Documents: PDF, DOCX, DOC, PPTX, PPT
    - Spreadsheets: XLSX, XLS
    - Text: TXT, MD, CSV, JSON, HTML

    Returns parsed content in markdown format with optional truncation.
    """
    # Validate file is present
    if not file.filename:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_required",
        )

    # Check if file type is supported
    if not file_parser_service.is_supported(file.filename):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="unsupported_file_type",
            data={
                "filename": file.filename,
                "supported": list(file_parser_service.SUPPORTED_EXTENSIONS.keys()),
            },
        )

    # Read file content
    content = await file.read()

    # Validate file size
    if len(content) > MAX_PARSE_FILE_SIZE:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_too_large",
            data={"max_size": MAX_PARSE_FILE_SIZE, "actual_size": len(content)},
        )

    # Validate truncate strategy
    if truncate_strategy not in ("end", "start", "middle"):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="invalid_truncate_strategy",
            data={"allowed": ["end", "start", "middle"]},
        )

    # Parse file
    try:
        config = FileParseConfig(
            max_content_length=max_content_length,
            truncate_strategy=truncate_strategy,
        )
        parsed = await file_parser_service.parse_file(
            file_content=content,
            filename=file.filename,
            config=config,
        )
    except ValueError as e:
        logger.warning("Failed to parse file %s: %s", file.filename, e)
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="file_parse_error",
        )
    except Exception:
        logger.exception("Unexpected file parse error for %s", file.filename)
        raise BusinessError(
            code=ResponseCode.INTERNAL_ERROR,
            msg_key="file_parse_error",
        )

    return success(
        data=FileParseResponse(
            filename=parsed.filename,
            content=parsed.content,
            mime_type=parsed.mime_type,
            size=parsed.size,
            truncated=parsed.truncated,
            original_length=parsed.original_length,
            title=parsed.title,
        ),
        msg_key="file_parsed",
    )


@router.post("/parse/batch", response_model=Response[list[FileParseResponse]])
async def parse_files_batch(
    files: list[UploadFile] = File(...),
    max_content_length: int = Query(
        default=100000,
        ge=1000,
        le=500000,
        description="Maximum content length per file",
    ),
    truncate_strategy: str = Query(
        default="end",
        description="Truncation strategy: 'end', 'start', 'middle'",
    ),
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Parse multiple files in batch.

    Maximum 5 files per request.
    """
    if len(files) > 5:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="too_many_files",
            data={"max_files": 5, "actual": len(files)},
        )

    config = FileParseConfig(
        max_content_length=max_content_length,
        truncate_strategy=truncate_strategy,
    )

    results: list[FileParseResponse] = []
    errors: list[dict] = []

    for file in files:
        if not file.filename:
            continue

        if not file_parser_service.is_supported(file.filename):
            errors.append(
                {
                    "filename": file.filename,
                    "error": t("unsupported_file_type"),
                }
            )
            continue

        content = await file.read()

        if len(content) > MAX_PARSE_FILE_SIZE:
            errors.append(
                {
                    "filename": file.filename,
                    "error": t("file_too_large"),
                }
            )
            continue

        try:
            parsed = await file_parser_service.parse_file(
                file_content=content,
                filename=file.filename,
                config=config,
            )
            results.append(
                FileParseResponse(
                    filename=parsed.filename,
                    content=parsed.content,
                    mime_type=parsed.mime_type,
                    size=parsed.size,
                    truncated=parsed.truncated,
                    original_length=parsed.original_length,
                    title=parsed.title,
                )
            )
        except Exception as e:
            logger.warning("Failed to parse file %s in batch: %s", file.filename, e)
            errors.append({"filename": file.filename, "error": t("file_parse_error")})

    if errors and not results:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="all_files_failed",
            data={"errors": errors},
        )

    return success(
        data=results,
        msg_key="files_parsed",
    )
