"""Domain errors. Each carries the HTTP status the API layer should return."""


class RoundhouseError(Exception):
    status = 400
    code = "BAD_REQUEST"

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.message = message
        self.extra = extra


class BadRequest(RoundhouseError):
    status, code = 400, "BAD_REQUEST"


class Forbidden(RoundhouseError):
    status, code = 403, "FORBIDDEN"


class NotFound(RoundhouseError):
    status, code = 404, "NOT_FOUND"


class Conflict(RoundhouseError):
    status, code = 409, "CONFLICT"


class RightsBlocked(RoundhouseError):
    """K1: the item's rights do not allow external (model) processing."""
    status, code = 409, "RIGHTS_BLOCKED"


class Unprocessable(RoundhouseError):
    status, code = 422, "UNPROCESSABLE"


class ExtractionError(RoundhouseError):
    """A single extraction attempt failed (timeout, bad JSON, provider error)."""
    status, code = 502, "EXTRACTION_ERROR"
