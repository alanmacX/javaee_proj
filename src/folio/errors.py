class NotFoundError(LookupError):
    """A requested Folio resource does not exist in the current workspace."""


class ConversationBusy(ValueError):
    pass
