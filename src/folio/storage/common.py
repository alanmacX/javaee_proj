from uuid import uuid4


def uid() -> str:
    return uuid4().hex


def title_preview(request: str) -> str:
    return " ".join(request.split())[:32]
