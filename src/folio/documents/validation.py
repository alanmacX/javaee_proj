"""Actionable document-parameter failures without embedding document contents."""


class DocumentValidationError(ValueError):
    def __init__(self, code, path, message, *, received=None, allowed=None, slots=None):
        super().__init__(message)
        self.details = {"code": code, "path": list(path), "message": message}
        if received is not None:
            self.details["received"] = received
        if allowed is not None:
            self.details["allowed"] = allowed
        if slots is not None:
            self.details["slots"] = slots
        if code == "missing_key_mismatch" and isinstance(received, list):
            self.details["received_keys"] = received
