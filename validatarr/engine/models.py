"""Job/plan/held-file data model — see docs/design/engine-design.md's
"Job model" section for the decisions this follows exactly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field, computed_field


class Mode(StrEnum):
    STRIP = "strip"
    CHECK = "check"
    ENCODE = "encode"


class PlanEntryStatus(StrEnum):
    """Mirrors the original tooling's status.jsonl vocabulary exactly —
    see docs/design/engine-design.md, so existing intuition carries over.
    """

    PENDING = "pending"
    DONE = "done"
    CHECKED = "checked"
    NOCHANGE = "nochange"
    SKIPPED = "skipped"
    FAILED = "failed"
    DAMAGED = "damaged"
    SUSPECT = "suspect"


# Every status except PENDING means "this entry is finished being
# processed for this job" — a damaged/suspect file was read, judged, and
# held; it still counts as "complete" for this job's own progress, even
# though it then goes into the held-file list for a future run.
_TERMINAL_ENTRY_STATUSES = frozenset(PlanEntryStatus) - {PlanEntryStatus.PENDING}


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


class HeldFileStatus(StrEnum):
    DAMAGED = "damaged"
    SUSPECT = "suspect"


class OptInFolder(BaseModel):
    """A folder that gets mode=encode; everything else defaults to
    strip/check. docs/design/media-pass-features.md section 5.
    """

    path: str
    crf: int = 25
    preset: str = "medium"


class PlanEntry(BaseModel):
    """One file within a job's plan."""

    path: str
    size: int
    title: str = ""
    keep_audio: list[int] = Field(default_factory=list)
    drop_audio: list[int] = Field(default_factory=list)
    keep_subs: list[int] = Field(default_factory=list)
    drop_subs: list[int] = Field(default_factory=list)
    mode: Mode = Mode.CHECK
    crf: int | None = None
    preset: str | None = None
    status: PlanEntryStatus = PlanEntryStatus.PENDING
    message: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL_ENTRY_STATUSES


class ProgressDimension(BaseModel):
    """total/complete/remaining/pct for one dimension (files or bytes).

    remaining and pct are computed, not stored, so they can never drift
    out of sync with total/complete.
    """

    total: int = 0
    complete: int = 0

    @computed_field  # included in JSON output, not just a Python property
    @property
    def remaining(self) -> int:
        return max(self.total - self.complete, 0)

    @computed_field
    @property
    def pct(self) -> float:
        if self.total <= 0:
            return 0.0
        return round(100.0 * self.complete / self.total, 1)


class Progress(BaseModel):
    """Both dimensions side by side — files and bytes can tell different
    stories (one huge file left looks "almost done" by file count but
    "barely started" by bytes). docs/design/engine-design.md.
    """

    files: ProgressDimension = Field(default_factory=ProgressDimension)
    bytes: ProgressDimension = Field(default_factory=ProgressDimension)

    @classmethod
    def from_entries(cls, entries: list[PlanEntry]) -> Progress:
        files_total = len(entries)
        files_complete = sum(1 for e in entries if e.is_terminal)
        bytes_total = sum(e.size for e in entries)
        bytes_complete = sum(e.size for e in entries if e.is_terminal)
        return cls(
            files=ProgressDimension(total=files_total, complete=files_complete),
            bytes=ProgressDimension(total=bytes_total, complete=bytes_complete),
        )


class Job(BaseModel):
    """One pass over a specific folder's current plan."""

    id: str
    folder: str
    status: JobStatus = JobStatus.QUEUED
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    entries: list[PlanEntry] = Field(default_factory=list)
    current_entry: str | None = None  # path of the entry being processed now

    @computed_field
    @property
    def progress(self) -> Progress:
        return Progress.from_entries(self.entries)

    @classmethod
    def new(cls, folder: str) -> Job:
        return cls(id=uuid.uuid4().hex, folder=folder, created_at=datetime.now(UTC))


class HeldFile(BaseModel):
    """A file held out of processing because it failed integrity.

    Skipped on later runs until its size or mtime changes (the "replaced
    file" signal) — see docs/design/media-pass-features.md section 1.
    """

    path: str
    size: int
    mtime: float
    status: HeldFileStatus
    message: str = ""
    first_seen: datetime
    last_checked: datetime

    def is_stale(self, current_size: int, current_mtime: float) -> bool:
        """True once the real file no longer matches what was held —
        i.e. it's been replaced and should be re-checked, not skipped.
        """
        return current_size != self.size or current_mtime != self.mtime
