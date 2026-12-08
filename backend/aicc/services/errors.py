"""Fachliche Fehler der Service-Schicht; die API übersetzt sie in HTTP-Statuscodes."""

from __future__ import annotations


class ServiceError(Exception):
    status_code = 400

    def __init__(self, message: str, *, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []


class NotFoundError(ServiceError):
    status_code = 404


class ConflictError(ServiceError):
    status_code = 409


class ValidationFailedError(ServiceError):
    status_code = 422


class UnavailableError(ServiceError):
    """Ein benötigter lokaler Dienst (z. B. Ollama) ist nicht erreichbar."""

    status_code = 503


class UnauthorizedError(ServiceError):
    status_code = 401
