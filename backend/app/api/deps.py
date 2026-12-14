"""API dependencies: container access and optional bearer-token auth."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, HTTPException, Request, WebSocket, status

if TYPE_CHECKING:
    from app.services.container import Container


def get_container(request: Request) -> Container:
    return request.app.state.container  # type: ignore[no-any-return]


def _check_token(expected: str | None, provided: str | None) -> bool:
    if not expected:
        return True
    return provided is not None and secrets.compare_digest(expected, provided)


async def require_auth(request: Request) -> None:
    c: Container = request.app.state.container
    expected = c.settings.api_token.get_secret_value() if c.settings.api_token else None
    if not expected:
        return
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else None
    if not _check_token(expected, token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid or missing API token")


def ws_authorized(ws: WebSocket) -> bool:
    c: Container = ws.app.state.container
    expected = c.settings.api_token.get_secret_value() if c.settings.api_token else None
    return _check_token(expected, ws.query_params.get("token"))


ContainerDep = Annotated["Container", Depends(get_container)]
