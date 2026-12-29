"""Dimensions shared by the OpenAI Images and Responses APIs."""

import re


def supports_openai_custom_image_size(model: str) -> bool:
    return model == "gpt-image-2" or model.startswith(
        ("gpt-image-2-", "gpt-image-2.5-", "gpt-image-2.6-")
    )


def is_openai_custom_image_size(size: object) -> bool:
    if not isinstance(size, str) or not re.fullmatch(
        r"[1-9][0-9]{0,3}x[1-9][0-9]{0,3}", size
    ):
        return False
    width, height = map(int, size.split("x"))
    return (
        width % 16 == height % 16 == 0
        and max(width, height) <= 3840
        and max(width, height) <= 3 * min(width, height)
        and 655_360 <= width * height <= 8_294_400
    )


def openai_image_size(width: int, height: int, model: str) -> str:
    exact_size = f"{width}x{height}"
    if supports_openai_custom_image_size(model) and is_openai_custom_image_size(
        exact_size
    ):
        return exact_size
    if width > height:
        return "1536x1024"
    if height > width:
        return "1024x1536"
    return "1024x1024"
