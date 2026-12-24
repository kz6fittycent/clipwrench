"""Errors meant for people and models: what went wrong, where, and what to do next."""


class UserError(Exception):
    def __init__(self, what: str, fix: str, where: str = "", log: str = "") -> None:
        self.what, self.fix, self.where, self.log = what, fix, where, log
        super().__init__(str(self))

    def __str__(self) -> str:
        text = f"{self.where}: {self.what}" if self.where else self.what
        text = f"{text} {self.fix}".strip()
        return f"{text} (Full log: {self.log})" if self.log else text


class ConflictError(UserError):
    """The timeline changed since the caller last read it."""
