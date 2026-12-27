"""The form of every answer of the server, and the checks of its arguments."""


class No(Exception):
    """The answer is no: ok is false, and the status is `refused` unless something may have happened."""

    def __init__(self, reason, status="refused", **fields):
        super().__init__(reason)
        self.status, self.fields = status, fields


def result(ok=True, status="confirmed", reason="", **fields):
    return {"ok": ok, "status": status, "reason": reason, **fields}


def whole(name, value, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise No(f"{name} must be a whole number from {low} to {high}")


def plain(name, value, limit=1000):
    broken = not isinstance(value, str) or "\0" in value or any("\ud800" <= c <= "\udfff" for c in value)
    if broken or len(value) > limit:
        raise No(f"{name} must be text without NUL, at most {limit} characters")
