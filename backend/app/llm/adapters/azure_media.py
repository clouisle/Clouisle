"""Azure OpenAI request routing for the image and speech APIs."""

from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from app.llm.errors import InvalidRequestError
from app.models.model import Model


def azure_media_endpoint(model: Model, operation: str) -> tuple[str, str | None]:
    """Return the endpoint and v1 model field, if the route uses one."""
    if not model.base_url:
        raise InvalidRequestError(
            message="Azure OpenAI requires a resource URL",
            field="base_url",
            provider="azure_openai",
            model=model.model_id,
        )

    config = getattr(model, "config", None) or {}
    deployment = config.get("deployment_name") or model.model_id
    base = urlsplit(model.base_url)
    path = base.path.rstrip("/")
    params = dict(parse_qsl(base.query))
    version = config.get("api_version") or params.get("api-version")
    if path.endswith(("/openai/v1", "/v1")):
        api_path = path
    elif "/openai/deployments/" in path:
        api_path = path
    elif version and version not in {"v1", "preview"}:
        prefix = path.removesuffix("/openai")
        api_path = f"{prefix}/openai/deployments/{quote(deployment, safe='')}"
    else:
        api_path = f"{path.removesuffix('/openai')}/openai/v1"

    legacy = "/openai/deployments/" in api_path
    if legacy:
        params["api-version"] = version or "2024-10-21"
    elif path.endswith(("/openai/v1", "/v1")):
        if version and version.lower().endswith("preview"):
            params["api-version"] = version
        else:
            params.pop("api-version", None)
    elif version and version != "v1":
        params["api-version"] = version
    url = urlunsplit(
        (base.scheme, base.netloc, f"{api_path}/{operation}", urlencode(params), "")
    )
    return url, None if legacy else deployment
