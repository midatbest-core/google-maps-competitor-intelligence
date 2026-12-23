"""Errors a user can act on. Each knows the HTTP status it should become.

They extend ValueError so that code written before they existed still catches them.
"""


class DomainError(ValueError):
    status_code = 400


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    status_code = 409


class InvalidInputError(DomainError):
    status_code = 422
