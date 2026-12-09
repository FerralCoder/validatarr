"""On-disk state: ~/.validatarr/state/ — plain JSON/JSONL, not a database.

See docs/design/engine-design.md's "Storage" section for why: this scale
(thousands of files, one job at a time) doesn't need a real database, and
JSON/JSONL stays trivially human-inspectable, matching the original
tooling's own convention.

Every function here takes an optional `base_dir` so tests never touch the
real ~/.validatarr/state/ — see docs/design/testing-ci.md's fixture
policy.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from validatarr.engine.config import config_dir
from validatarr.engine.models import HeldFile, Job, OptInFolder, PlanEntry

STATE_DIR_NAME = "state"
JOBS_DIR_NAME = "jobs"
OPT_IN_FOLDERS_FILE = "opt_in_folders.json"
HELD_FILES_FILE = "held_files.json"


def state_dir(base_dir: Path | None = None) -> Path:
    return base_dir or (config_dir() / STATE_DIR_NAME)


def jobs_dir(base_dir: Path | None = None) -> Path:
    return state_dir(base_dir) / JOBS_DIR_NAME


def opt_in_folders_path(base_dir: Path | None = None) -> Path:
    return state_dir(base_dir) / OPT_IN_FOLDERS_FILE


def held_files_path(base_dir: Path | None = None) -> Path:
    return state_dir(base_dir) / HELD_FILES_FILE


def job_json_path(job_id: str, base_dir: Path | None = None) -> Path:
    return jobs_dir(base_dir) / f"{job_id}.json"


def job_status_jsonl_path(job_id: str, base_dir: Path | None = None) -> Path:
    return jobs_dir(base_dir) / f"{job_id}.status.jsonl"


def job_log_path(job_id: str, base_dir: Path | None = None) -> Path:
    return jobs_dir(base_dir) / f"{job_id}.log"


def ensure_dirs(base_dir: Path | None = None) -> None:
    jobs_dir(base_dir).mkdir(parents=True, exist_ok=True)


def _write_json_atomic(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _read_json(path: Path) -> object | None:
    if not path.exists():
        return None
    # utf-8-sig tolerates a leading UTF-8 BOM (e.g. from hand-editing
    # one of these human-inspectable files in Notepad on Windows) while
    # reading a BOM-less file identically to plain utf-8.
    with path.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


# --- opt-in folders ---------------------------------------------------


def load_opt_in_folders(base_dir: Path | None = None) -> list[OptInFolder]:
    raw = _read_json(opt_in_folders_path(base_dir))
    if raw is None:
        return []
    return [OptInFolder.model_validate(item) for item in raw]


def save_opt_in_folders(
    folders: list[OptInFolder], base_dir: Path | None = None
) -> None:
    _write_json_atomic(
        opt_in_folders_path(base_dir), [f.model_dump(mode="json") for f in folders]
    )


# --- held files ---------------------------------------------------------


def load_held_files(base_dir: Path | None = None) -> list[HeldFile]:
    raw = _read_json(held_files_path(base_dir))
    if raw is None:
        return []
    return [HeldFile.model_validate(item) for item in raw]


def save_held_files(files: list[HeldFile], base_dir: Path | None = None) -> None:
    _write_json_atomic(
        held_files_path(base_dir), [f.model_dump(mode="json") for f in files]
    )


def remove_stale_held_files(
    base_dir: Path | None = None,
) -> list[HeldFile]:
    """Drop held-file entries whose file no longer exists on disk.

    Removed outright, not just hidden — fully automatic, per the
    decision in docs/design/media-pass-features.md section 5. Returns
    the remaining (kept) list.
    """
    held = load_held_files(base_dir)
    kept = [h for h in held if Path(h.path).exists()]
    if len(kept) != len(held):
        save_held_files(kept, base_dir)
    return kept


# --- jobs -----------------------------------------------------------------


def load_job(job_id: str, base_dir: Path | None = None) -> Job | None:
    raw = _read_json(job_json_path(job_id, base_dir))
    if raw is None:
        return None
    return Job.model_validate(raw)


def save_job(job: Job, base_dir: Path | None = None) -> None:
    _write_json_atomic(job_json_path(job.id, base_dir), job.model_dump(mode="json"))


def list_job_ids(base_dir: Path | None = None) -> list[str]:
    d = jobs_dir(base_dir)
    if not d.exists():
        return []
    return sorted(p.stem for p in d.glob("*.json"))


def append_status_line(
    job_id: str, entry: PlanEntry, base_dir: Path | None = None
) -> None:
    """Append one line to a job's status.jsonl — a plain append, not an
    atomic rewrite. A crash mid-append loses at most the one in-flight
    line, which is an acceptable, well-understood failure mode for an
    append-only log (distinct from a full-file rewrite, which does use
    the atomic temp-file-then-replace pattern everywhere else in this
    module).
    """
    path = job_status_jsonl_path(job_id, base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(entry.model_dump_json())
        f.write("\n")


def read_status_lines(job_id: str, base_dir: Path | None = None) -> list[PlanEntry]:
    path = job_status_jsonl_path(job_id, base_dir)
    if not path.exists():
        return []
    entries = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(PlanEntry.model_validate_json(line))
    return entries
