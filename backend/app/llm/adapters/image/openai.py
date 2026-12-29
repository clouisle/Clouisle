"""
OpenAI and Azure OpenAI image generation and editing.
"""

from typing import Any

import base64

import httpx2

from app.core.i18n import t
from app.llm.adapters.azure_media import azure_media_endpoint
from app.llm.client_headers import get_llm_client_headers
from app.llm.adapters.media_utils import (
    append_prompt_directives,
    image_content_to_data_uri,
)
from app.llm.errors import (
    AuthenticationError,
    ContentFilterError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
)
from app.models.model import Model
from app.llm.types import (
    GeneratedImage,
    ImageContent,
    ImageGenerationRequest,
    ImageGenerationResponse,
)
from .base import BaseImageAdapter
from .openai_options import openai_image_size, supports_openai_custom_image_size

_OPENAI_IMAGE_DEFAULT_PARAM_KEYS = {
    "background",
    "complexity",
    "moderation",
    "output_format",
    "output_compression",
    "size",
}


class OpenAIImageAdapter(BaseImageAdapter):
    """OpenAI image API with compatibility for custom endpoints."""

    def __init__(self, model_config: Model):
        self.model_config = model_config
        self.api_key = model_config.api_key
        self.provider = (
            model_config.provider.value
            if hasattr(model_config.provider, "value")
            else str(model_config.provider)
        )
        if self.provider == "custom" and not model_config.base_url:
            raise InvalidRequestError(
                message=t("custom_image_provider_requires_base_url"),
                field="base_url",
                provider=self.provider,
                model=model_config.model_id,
            )
        self.base_url = (model_config.base_url or "https://api.openai.com/v1").rstrip(
            "/"
        )
        self.model_id = model_config.model_id

    async def generate(
        self, request: ImageGenerationRequest
    ) -> ImageGenerationResponse:
        """
        生成图像

        Args:
            request: 图像生成请求

        Returns:
            ImageGenerationResponse: 生成结果
        """
        payload = self._build_payload(request)
        edit = bool(
            request.images and self._is_gpt_image_model() and self.provider != "custom"
        )
        operation = "images/edits" if edit else "images/generations"
        deployment = None
        if self.provider == "azure_openai":
            url, deployment = azure_media_endpoint(self.model_config, operation)
            if deployment:
                payload["model"] = deployment
            else:
                payload.pop("model")
            auth = {"api-key": str(self.api_key)}
        else:
            url = self._build_url(f"/v1/{operation}")
            auth = {"Authorization": f"Bearer {self.api_key}"}
        headers = await get_llm_client_headers(
            {**auth, "Content-Type": "application/json"}
        )
        request_body: dict[str, Any] = {"json": payload}
        if edit:
            images = [
                image_content_to_data_uri(
                    image,
                    provider=self.provider,
                    model=self.model_id,
                    field_name=f"images[{index}]",
                )
                for index, image in enumerate(request.images or [])
            ]
            if supports_openai_custom_image_size(self.model_id):
                payload.pop("input_fidelity", None)
            request_body = self._multipart_edit_body(payload, images)
            headers.pop("Content-Type")

        async with httpx2.AsyncClient(timeout=self._get_request_timeout()) as client:
            try:
                response = await client.post(
                    url,
                    headers=headers,
                    **request_body,
                )

                if response.status_code == 401:
                    raise AuthenticationError(
                        message=t("invalid_api_key"),
                        provider=self.provider,
                        model=self.model_id,
                    )
                elif response.status_code == 429:
                    raise RateLimitError(
                        message=t("rate_limit_exceeded"),
                        provider=self.provider,
                        model=self.model_id,
                    )
                elif response.status_code == 400:
                    try:
                        error_data = response.json()
                    except ValueError:
                        error_data = None
                    error_msg = (
                        error_data.get("error", {}).get("message", t("bad_request"))
                        if isinstance(error_data, dict)
                        and isinstance(error_data.get("error"), dict)
                        else (response.text.strip()[:200] or t("bad_request"))
                    )
                    if (
                        "content_policy" in error_msg.lower()
                        or "safety" in error_msg.lower()
                    ):
                        raise ContentFilterError(
                            message=error_msg,
                            provider=self.provider,
                            model=self.model_id,
                        )
                    raise InvalidRequestError(
                        message=error_msg,
                        provider=self.provider,
                        model=self.model_id,
                    )
                elif response.status_code != 200:
                    raise ProviderError(
                        message=f"Image API error: {response.text}",
                        status_code=response.status_code,
                        provider=self.provider,
                        model=self.model_id,
                    )

                try:
                    data = response.json()
                except ValueError as e:
                    content_type = response.headers.get("content-type", "unknown")
                    body_preview = response.text.strip()[:200]
                    detail = f"body={body_preview!r}" if body_preview else "empty body"
                    raise ProviderError(
                        message=(
                            f"Image API returned non-JSON response "
                            f"(status={response.status_code}, "
                            f"content-type={content_type}, {detail})"
                        ),
                        status_code=response.status_code,
                        provider=self.provider,
                        model=self.model_id,
                    ) from e
                if not isinstance(data, dict):
                    raise ProviderError(
                        message=(
                            f"Image API returned unexpected JSON payload "
                            f"(status={response.status_code}, type={type(data).__name__})"
                        ),
                        status_code=response.status_code,
                        provider=self.provider,
                        model=self.model_id,
                    )
                images = []

                for item in data.get("data", []):
                    image = GeneratedImage(
                        image=ImageContent(
                            url=item.get("url"),
                            base64=item.get("b64_json") or item.get("base64"),
                            format=str(
                                data.get("output_format")
                                or payload.get("output_format")
                                or "png"
                            ),
                        ),
                        revised_prompt=item.get("revised_prompt"),
                    )
                    images.append(image)

                return ImageGenerationResponse(
                    images=images,
                    model=self.model_id,
                )

            except httpx2.TimeoutException:
                raise ProviderError(
                    message=t("request_timeout"),
                    provider=self.provider,
                    model=self.model_id,
                )
            except httpx2.RequestError as e:
                raise ProviderError(
                    message=f"Request error: {str(e)}",
                    provider=self.provider,
                    model=self.model_id,
                )

    def _build_url(self, path: str) -> str:
        normalized = path if path.startswith("/") else f"/{path}"
        if self.base_url.endswith("/v1") and normalized.startswith("/v1/"):
            normalized = normalized[3:]
        return f"{self.base_url}{normalized}"

    def _build_payload(self, request: ImageGenerationRequest) -> dict[str, Any]:
        prompt = append_prompt_directives(
            request.prompt,
            f"Style: {request.style}"
            if request.style and not self._is_dalle_model()
            else None,
            f"Avoid: {request.negative_prompt}" if request.negative_prompt else None,
        )
        payload: dict[str, Any] = {
            "model": self.model_id,
            "prompt": prompt,
            "n": request.num_images,
            "size": self._get_size(request.width, request.height),
        }

        if self._is_dalle_model():
            payload["response_format"] = "url"
            if self.model_id == "dall-e-3":
                style = self._get_effective_param(
                    request,
                    field_name="style",
                    param_key="style",
                )
                if style:
                    payload["style"] = style

                quality = self._get_effective_param(
                    request,
                    field_name="quality",
                    param_key="quality",
                )
                if quality:
                    payload["quality"] = quality
        else:
            quality = self._get_effective_param(
                request,
                field_name="quality",
                param_key="quality",
            )
            if quality:
                payload["quality"] = quality

            provider_params = self._get_effective_extra_params(
                request,
                include_keys=_OPENAI_IMAGE_DEFAULT_PARAM_KEYS,
            )
            if self._request_field_was_explicitly_set(
                request, "width"
            ) or self._request_field_was_explicitly_set(request, "height"):
                provider_params.pop("size", None)
            payload.update(provider_params)

        if request.seed is not None and self.provider == "custom":
            payload["seed"] = request.seed

        passthrough_extra_params = dict(request.extra_params or {})
        for managed_key in _OPENAI_IMAGE_DEFAULT_PARAM_KEYS | {
            "quality",
            "style",
            "seed",
        }:
            passthrough_extra_params.pop(managed_key, None)
        payload.update(passthrough_extra_params)
        if self._is_gpt_image_model() and self.provider != "custom":
            payload.pop("response_format", None)
        return payload

    def _multipart_edit_body(
        self, payload: dict[str, Any], images: list[str]
    ) -> dict[str, Any]:
        files = []
        for index, image in enumerate(images):
            if not image.startswith("data:image/") or ";base64," not in image:
                raise InvalidRequestError(
                    message="OpenAI image edits require an uploaded or inline image",
                    field=f"images[{index}]",
                    provider=self.provider,
                    model=self.model_id,
                )
            mime_type, encoded = image[5:].split(";base64,", 1)
            extension = mime_type.removeprefix("image/")
            files.append(
                (
                    "image[]" if len(images) > 1 else "image",
                    (
                        f"image-{index}.{extension}",
                        base64.b64decode(encoded),
                        mime_type,
                    ),
                )
            )
        for key, value in payload.items():
            if isinstance(value, (dict, list, tuple, set)):
                raise InvalidRequestError(
                    message=(
                        "OpenAI multipart image edits require flattened parameters; "
                        f"unsupported nested field: {key}"
                    ),
                    field=key,
                    provider=self.provider,
                    model=self.model_id,
                )
        return {"data": payload, "files": files}

    def _is_dalle_model(self) -> bool:
        return self.model_id in {"dall-e-3", "dall-e-2"}

    def _is_gpt_image_model(self) -> bool:
        return (
            self.model_id.startswith("gpt-image")
            or self.model_id == "chatgpt-image-latest"
        )

    def _get_size(self, width: int, height: int) -> str:
        """将宽高转换为 DALL-E / GPT Image 支持的尺寸"""
        if self.model_id == "dall-e-3":
            if width > height:
                return "1792x1024"
            if height > width:
                return "1024x1792"
            return "1024x1024"

        if self._is_gpt_image_model():
            return openai_image_size(width, height, self.model_id)

        if width <= 256 or height <= 256:
            return "256x256"
        if width <= 512 or height <= 512:
            return "512x512"
        return "1024x1024"
