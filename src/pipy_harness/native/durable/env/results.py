"""Results and errors of an execution environment (Pi ``env/index.ts``).

Every fallible environment operation returns :class:`Ok` or :class:`Err`
instead of raising, so an adapter in another process can ship a failure as
data. :func:`get_or_throw` raises the error of an :class:`Err`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, Literal, TypeAlias, TypeVar

T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)
E_co = TypeVar("E_co", bound=Exception, covariant=True)
E = TypeVar("E", bound=Exception)

FileErrorCode = Literal[
    "aborted",
    "not_found",
    "permission_denied",
    "not_directory",
    "is_directory",
    "invalid",
    "not_supported",
    "unknown",
]

ExecutionErrorCode = Literal[
    "aborted",
    "timeout",
    "shell_unavailable",
    "spawn_error",
    "callback_error",
    "unknown",
]


class Ok(Generic[T_co]):
    """A successful result (immutable)."""

    __slots__ = ("_value",)
    _value: T_co

    def __init__(self, value: T_co) -> None:
        object.__setattr__(self, "_value", value)

    @property
    def value(self) -> T_co:
        return self._value

    @property
    def ok(self) -> Literal[True]:
        return True

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Ok is immutable")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Ok) and other._value == self._value

    def __hash__(self) -> int:
        return hash(("Ok", self._value))

    def __repr__(self) -> str:
        return f"Ok({self._value!r})"


class Err(Generic[E_co]):
    """An expected failure (immutable)."""

    __slots__ = ("_error",)
    _error: E_co

    def __init__(self, error: E_co) -> None:
        object.__setattr__(self, "_error", error)

    @property
    def error(self) -> E_co:
        return self._error

    @property
    def ok(self) -> Literal[False]:
        return False

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Err is immutable")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Err) and other._error is self._error

    def __hash__(self) -> int:
        return hash(("Err", id(self._error)))

    def __repr__(self) -> str:
        return f"Err({self._error!r})"


Result: TypeAlias = Ok[T] | Err[E]


def get_or_throw(result: Ok[T] | Err[E]) -> T:
    """The value of ``result``, or raise its error (Pi ``getOrThrow``)."""

    if isinstance(result, Err):
        raise result.error
    return result.value


class FileError(Exception):
    """A file-system failure with a code and the path it names."""

    def __init__(
        self, code: FileErrorCode, message: str, path: str | None = None
    ) -> None:
        super().__init__(message)
        self.code: FileErrorCode = code
        self.message = message
        self.path = path

    def __repr__(self) -> str:
        return f"FileError({self.code!r}, {self.message!r}, {self.path!r})"


@dataclass(frozen=True, slots=True)
class ShellExited:
    """The exit code of a command's own process, and how long after its
    start it exited."""

    exit_code: int
    after_ms: float


class ExecutionError(Exception):
    """A command that could not run or did not finish."""

    def __init__(self, code: ExecutionErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ExecutionErrorCode = code
        self.message = message
        # Spill file of a command that timed out or was aborted after its
        # output crossed the spill thresholds.
        self.spill_path: str | None = None
        # On a timeout, set when the command's own process had exited before
        # the deadline: the call only waited for output of processes it left
        # running (Pi 1.12).
        self.exited: ShellExited | None = None

    def __repr__(self) -> str:
        return f"ExecutionError({self.code!r}, {self.message!r})"


__all__ = [
    "Err",
    "ExecutionError",
    "ExecutionErrorCode",
    "FileError",
    "FileErrorCode",
    "Ok",
    "Result",
    "ShellExited",
    "get_or_throw",
]
