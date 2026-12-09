"""Broker protocol: plan rules, message framing, and strict message parsing.

The elevated broker (``resources/broker.ps1``) enforces the same rules on its
side; this module is the app's copy, used to build plans the broker will
accept and to parse what the broker sends back. Both sides are checked
against the shared vectors in ``tests/fixtures/protocol_vectors.json``.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from wingbay.exceptions import ProtocolError
from wingbay.models import Action, PlanItem

PROTOCOL_VERSION: Final = 3
ID_PATTERN: Final = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}\Z")
VERSION_PATTERN: Final = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}\Z")
SOURCE_PATTERN: Final = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
SHA256_PATTERN: Final = re.compile(r"\A[0-9a-f]{64}\Z")
OPS: Final = frozenset({"install", "upgrade", "uninstall"})
SCOPES: Final = frozenset({"machine", "user"})
ENTRY_KEYS: Final = frozenset({"seq", "op", "id", "version", "source", "scope"})
REQUIRED_ENTRY_KEYS: Final = frozenset({"seq", "op", "id", "source"})
MAX_ITEMS: Final = 500
MAX_SEQ: Final = 100_000
MAX_LINE_BYTES: Final = 65_536
MAX_REASON_CHARS: Final = 500
# winget's console bytes, relayed as they arrive, at most this many per message.
MAX_CHUNK_BYTES: Final = 4096
CHUNK_PATTERN: Final = re.compile(r"\A[A-Za-z0-9+/]{1,5464}={0,2}\Z")
DEFAULT_SOURCES: Final = frozenset({"winget"})
INT32_MIN: Final = -(2**31)
UINT32_MAX: Final = 2**32 - 1  # HRESULTs and exit codes arrive signed or unsigned


@dataclass(frozen=True, slots=True)
class PlanEntry:
    """One item of the plan the app sends to the broker."""

    seq: int
    op: str
    id: str
    source: str
    version: str | None = None
    scope: str | None = None

    def to_json(self) -> dict[str, object]:
        """Return the wire form, omitting absent optional fields."""
        data: dict[str, object] = {
            "seq": self.seq,
            "op": self.op,
            "id": self.id,
            "source": self.source,
        }
        if self.version is not None:
            data["version"] = self.version
        if self.scope is not None:
            data["scope"] = self.scope
        return data


class PlanRules:
    """The broker's plan rules, applied on the app side."""

    def __init__(self, sources: Iterable[str] = DEFAULT_SOURCES) -> None:
        self._sources = frozenset(s.lower() for s in sources)

    def entry_for(self, item: PlanItem) -> PlanEntry | None:
        """Return the broker entry for ``item``, or None if it may not run there."""
        source = item.package.source
        if source is None or source.lower() not in self._sources:
            return None
        entry = PlanEntry(
            seq=item.seq,
            op=str(item.action),
            id=item.package.id,
            source=source.lower(),
            version=item.target_version,
            # Upgrades leave the scope to WinGet, which keeps the installed scope but
            # accepts manifests that declare none; an explicit --scope would not.
            scope=item.scope.cli_value if item.action is Action.UNINSTALL else None,
        )
        try:
            self.validate_entry(entry.to_json())
        except ProtocolError:
            return None
        return entry

    def validate_plan(self, raw: object) -> list[PlanEntry]:
        """Validate a decoded plan exactly as the broker does.

        Raises:
            ProtocolError: If anything in the plan breaks a rule; the whole
                plan is rejected.
        """
        if not isinstance(raw, list) or not raw:
            msg = "plan must be a non-empty list"
            raise ProtocolError(msg)
        if len(raw) > MAX_ITEMS:
            msg = f"plan has {len(raw)} items; the limit is {MAX_ITEMS}"
            raise ProtocolError(msg)
        entries = [self.validate_entry(item) for item in raw]
        seqs = [entry.seq for entry in entries]
        if len(set(seqs)) != len(seqs):
            msg = "plan repeats a seq"
            raise ProtocolError(msg)
        return entries

    def validate_entry(self, raw: object) -> PlanEntry:
        """Validate one plan entry.

        Raises:
            ProtocolError: If a key is unknown or missing, or a value breaks a rule.
        """
        data = MessageParser.object_of(raw, "plan entry")
        unknown = set(data) - ENTRY_KEYS
        if unknown:
            msg = f"plan entry has unknown keys: {sorted(unknown)}"
            raise ProtocolError(msg)
        missing = REQUIRED_ENTRY_KEYS - set(data)
        if missing:
            msg = f"plan entry is missing keys: {sorted(missing)}"
            raise ProtocolError(msg)
        return PlanEntry(
            seq=self._seq(data["seq"]),
            op=self._token(data["op"], "op", OPS),
            id=self._match(data["id"], "id", ID_PATTERN),
            source=self._source(data["source"]),
            version=self._optional(data, "version", VERSION_PATTERN),
            scope=self._optional_token(data, "scope", SCOPES),
        )

    # Internals

    def _source(self, value: object) -> str:
        """Require a well-formed, allowlisted source name."""
        name = self._match(value, "source", SOURCE_PATTERN)
        if name.lower() not in self._sources:
            msg = f"source {name!r} is not allowlisted"
            raise ProtocolError(msg)
        return name

    @staticmethod
    def _seq(value: object) -> int:
        """Require an integer seq in range (booleans are not integers here)."""
        if isinstance(value, bool) or not isinstance(value, int):
            msg = "seq must be an integer"
            raise ProtocolError(msg)
        if not 1 <= value <= MAX_SEQ:
            msg = f"seq must be between 1 and {MAX_SEQ}"
            raise ProtocolError(msg)
        return value

    @staticmethod
    def _match(value: object, name: str, pattern: re.Pattern[str]) -> str:
        """Require a string that fully matches ``pattern``."""
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            msg = f"{name} is not valid"
            raise ProtocolError(msg)
        return value

    @staticmethod
    def _token(value: object, name: str, allowed: frozenset[str]) -> str:
        """Require one of ``allowed``, exactly."""
        if not isinstance(value, str) or value not in allowed:
            msg = f"{name} must be one of {sorted(allowed)}"
            raise ProtocolError(msg)
        return value

    @classmethod
    def _optional(
        cls, data: Mapping[str, object], key: str, pattern: re.Pattern[str]
    ) -> str | None:
        """Validate an optional pattern field."""
        if key not in data:
            return None
        return cls._match(data[key], key, pattern)

    @classmethod
    def _optional_token(
        cls, data: Mapping[str, object], key: str, allowed: frozenset[str]
    ) -> str | None:
        """Validate an optional token field."""
        if key not in data:
            return None
        return cls._token(data[key], key, allowed)


@dataclass(frozen=True, slots=True)
class Hello:
    """The broker's first message: protocol version and its own script hash."""

    protocol: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Accepted:
    """The broker froze the plan; these seqs will run."""

    seqs: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Rejected:
    """The broker refused the plan and will exit."""

    reason: str


@dataclass(frozen=True, slots=True)
class ProgressNote:
    """The broker started a seq, or is still running it while winget is silent."""

    seq: int
    status: str


@dataclass(frozen=True, slots=True)
class Outcome:
    """The broker finished a seq."""

    seq: int
    exit_code: int
    hresult: int
    reboot_required: bool


@dataclass(frozen=True, slots=True)
class OutputChunk:
    """Bytes winget printed for a running seq: data to show, never to act on."""

    seq: int
    data: bytes


@dataclass(frozen=True, slots=True)
class Failure:
    """The broker hit an error and will exit."""

    reason: str


type BrokerMessage = Hello | Accepted | Rejected | ProgressNote | OutputChunk | Outcome | Failure

MESSAGE_KEYS: Final[Mapping[str, frozenset[str]]] = {
    "hello": frozenset({"type", "protocol", "sha256"}),
    "accepted": frozenset({"type", "seqs"}),
    "rejected": frozenset({"type", "reason"}),
    "progress": frozenset({"type", "seq", "status"}),
    "output": frozenset({"type", "seq", "data"}),
    "result": frozenset({"type", "seq", "exitCode", "hresult", "rebootRequired"}),
    "error": frozenset({"type", "reason"}),
}
PROGRESS_STATUSES: Final = frozenset({"running"})


class MessageParser:
    """Strict parsing of broker messages: anything unexpected is an error."""

    @staticmethod
    def encode(message: Mapping[str, object]) -> bytes:
        """Return one framed message: compact JSON and a newline."""
        line = json.dumps(message, separators=(",", ":"), ensure_ascii=True)
        data = (line + "\n").encode("ascii")
        if len(data) > MAX_LINE_BYTES:
            msg = f"message is {len(data)} bytes; the limit is {MAX_LINE_BYTES}"
            raise ProtocolError(msg)
        return data

    @classmethod
    def plan_message(cls, entries: Sequence[PlanEntry]) -> bytes:
        """Return the framed plan message."""
        return cls.encode({"type": "plan", "items": [entry.to_json() for entry in entries]})

    @classmethod
    def run_message(cls, seq: int) -> bytes:
        """Return the framed request to run one frozen seq."""
        return cls.encode({"type": "run", "seq": seq})

    @classmethod
    def decode(cls, line: bytes) -> BrokerMessage:
        """Parse one framed line from the broker.

        Raises:
            ProtocolError: If the line is oversized, not JSON, or not exactly
                one known message shape.
        """
        if len(line) > MAX_LINE_BYTES:
            msg = "broker message exceeds the line limit"
            raise ProtocolError(msg)
        try:
            raw = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as err:
            msg = "broker message is not JSON"
            raise ProtocolError(msg) from err
        data = cls.object_of(raw, "broker message")
        kind = data.get("type")
        if not isinstance(kind, str) or kind not in MESSAGE_KEYS:
            msg = f"unknown broker message type: {kind!r}"
            raise ProtocolError(msg)
        if set(data) != MESSAGE_KEYS[kind]:
            msg = f"broker {kind} message has the wrong keys"
            raise ProtocolError(msg)
        return cls._build(kind, data)

    @staticmethod
    def object_of(raw: object, what: str) -> dict[str, object]:
        """Require a JSON object with string keys."""
        if not isinstance(raw, dict):
            msg = f"{what} must be a JSON object"
            raise ProtocolError(msg)
        return {str(key): value for key, value in raw.items()}

    # Internals

    @classmethod
    def _build(cls, kind: str, data: Mapping[str, object]) -> BrokerMessage:  # noqa: PLR0911
        """Construct the typed message for a known shape."""
        match kind:
            case "hello":
                return Hello(
                    protocol=cls._int(data["protocol"], 1, 1000),
                    sha256=cls._sha(data["sha256"]),
                )
            case "accepted":
                return Accepted(seqs=cls._seqs(data["seqs"]))
            case "rejected":
                return Rejected(reason=cls._reason(data["reason"]))
            case "progress":
                return ProgressNote(
                    seq=cls._int(data["seq"], 1, MAX_SEQ),
                    status=cls._status(data["status"]),
                )
            case "result":
                return Outcome(
                    seq=cls._int(data["seq"], 1, MAX_SEQ),
                    exit_code=cls._int(data["exitCode"], INT32_MIN, UINT32_MAX),
                    hresult=cls._int(data["hresult"], INT32_MIN, UINT32_MAX),
                    reboot_required=cls._bool(data["rebootRequired"]),
                )
            case "output":
                return OutputChunk(
                    seq=cls._int(data["seq"], 1, MAX_SEQ),
                    data=cls._chunk(data["data"]),
                )
            case _:
                return Failure(reason=cls._reason(data["reason"]))

    @staticmethod
    def _int(value: object, low: int, high: int) -> int:
        """Require an integer within bounds (booleans rejected)."""
        if isinstance(value, bool) or not isinstance(value, int):
            msg = "expected an integer"
            raise ProtocolError(msg)
        if not low <= value <= high:
            msg = f"integer {value} is out of range"
            raise ProtocolError(msg)
        return value

    @staticmethod
    def _bool(value: object) -> bool:
        """Require a JSON boolean."""
        if not isinstance(value, bool):
            msg = "expected a boolean"
            raise ProtocolError(msg)
        return value

    @staticmethod
    def _sha(value: object) -> str:
        """Require a lowercase SHA-256 hex digest."""
        if not isinstance(value, str) or SHA256_PATTERN.fullmatch(value) is None:
            msg = "sha256 is not a lowercase hex digest"
            raise ProtocolError(msg)
        return value

    @staticmethod
    def _reason(value: object) -> str:
        """Require a short string reason."""
        if not isinstance(value, str):
            msg = "reason must be a string"
            raise ProtocolError(msg)
        return value[:MAX_REASON_CHARS]

    @staticmethod
    def _chunk(value: object) -> bytes:
        """Require base64 of at most one chunk of winget's console bytes."""
        if not isinstance(value, str) or not CHUNK_PATTERN.match(value):
            msg = "output data must be base64"
            raise ProtocolError(msg)
        try:
            data = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as err:
            msg = "output data must be base64"
            raise ProtocolError(msg) from err
        if len(data) > MAX_CHUNK_BYTES:
            msg = "output chunk exceeds the limit"
            raise ProtocolError(msg)
        return data

    @staticmethod
    def _status(value: object) -> str:
        """Require a known progress status."""
        if not isinstance(value, str) or value not in PROGRESS_STATUSES:
            msg = "unknown progress status"
            raise ProtocolError(msg)
        return value

    @classmethod
    def _seqs(cls, value: object) -> tuple[int, ...]:
        """Require a list of distinct seqs."""
        if not isinstance(value, list) or len(value) > MAX_ITEMS:
            msg = "seqs must be a list of at most the plan limit"
            raise ProtocolError(msg)
        seqs = tuple(cls._int(item, 1, MAX_SEQ) for item in value)
        if len(set(seqs)) != len(seqs):
            msg = "seqs repeat"
            raise ProtocolError(msg)
        return seqs
