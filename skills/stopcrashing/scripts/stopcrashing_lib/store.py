"""State shared by every stopcrashing process: jobs, history and recent readings.

One SQLite file in ~/.stopcrashing. There is no daemon, so any process may read
or change it, and every change happens inside a transaction.
"""

import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

QUEUED, STARTING, RUNNING, PAUSED = "queued", "starting", "running", "paused"
DONE, FAILED, CANCELLED, STOPPED, SKIPPED, LOST = (
    "done", "failed", "cancelled", "stopped", "skipped", "lost")
ACTIVE = (STARTING, RUNNING, PAUSED)

KEEP_JOBS = 300
KEEP_READINGS_SECONDS = 2 * 86400


@dataclass
class Job:
    command: str
    cwd: str
    name: str
    key: str  # jobs with the same key share a usage history
    submitted: float
    supervisor: int
    supervisor_start: str
    mem: int  # bytes this job is expected to need
    cores: float
    source: str  # where that estimate came from
    asked_mem: int = 0  # what the caller asked for, if anything
    asked_cores: float = 0.0
    measured: bool = False  # the estimate comes from earlier runs
    id: int = 0
    state: str = QUEUED
    priority: int = 0
    gpu: bool = False
    locks: List[str] = field(default_factory=list)
    after: List[int] = field(default_factory=list)
    retries: int = 0
    app: str = ""  # a desktop app this job holds room for; it is never paused or stopped
    app_seen: float = 0.0  # when that app was last open
    log: str = ""
    waiting_for: str = ""
    # Filled in while it runs
    pid: int = 0
    pid_start: str = ""
    started: float = 0.0
    ended: float = 0.0
    mem_now: int = 0
    mem_peak: int = 0
    cores_now: float = 0.0
    core_seconds: float = 0.0
    active_seconds: float = 0.0
    paused_by: str = ""  # "memory", "disk", "heat" or "user"
    paused_at: float = 0.0
    pauses: int = 0
    stop_reason: str = ""  # "cancelled" or "memory"
    stop_at: float = 0.0
    exit_code: Optional[int] = None

    @property
    def finished(self) -> bool:
        return self.state not in (QUEUED,) + ACTIVE

    @property
    def average_cores(self) -> float:
        return self.core_seconds / self.active_seconds if self.active_seconds else 0.0


def home() -> Path:
    return Path(os.environ.get("STOPCRASHING_HOME") or Path.home() / ".stopcrashing")


def fallback_home() -> Path:
    return Path(tempfile.gettempdir()) / f"stopcrashing-{os.getuid()}"


def load_job(text: str) -> Job:
    """Ignores fields written by a newer version."""
    known = {f.name for f in fields(Job)}
    return Job(**{k: v for k, v in json.loads(text).items() if k in known})


SCHEMA = """
create table if not exists jobs (id integer primary key autoincrement, finished integer, data text);
create index if not exists jobs_finished on jobs (finished);
create table if not exists usage (key text, time real, mem integer, cores real, seconds real);
create index if not exists usage_key on usage (key, time);
create table if not exists readings (time real, data text);
create index if not exists readings_time on readings (time);
create table if not exists meta (key text primary key, value text);
"""


class Store:
    def __init__(self) -> None:
        try:
            self._open(home())
        except sqlite3.OperationalError as error:
            if "locked" in str(error):
                raise
            self._open(fallback_home())
        except OSError:
            # A sandbox may only allow writing to the temp folder. Jobs there still get
            # scheduled, just without seeing the ones in the usual place.
            self._open(fallback_home())

    def _open(self, folder: Path) -> None:
        self.dir = folder
        # Commands and logs can contain private things, so keep them to this user.
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        (self.dir / "logs").mkdir(mode=0o700, exist_ok=True)
        path = self.dir / "state.db"
        try:
            self._connect(path)
        except sqlite3.OperationalError:
            raise
        except sqlite3.DatabaseError:
            # Damaged, most likely by a crash. Set it aside; only the history is lost.
            path.replace(path.with_suffix(".damaged"))
            self._connect(path)

    def _connect(self, path: Path) -> None:
        self.db = sqlite3.connect(str(path), timeout=60, isolation_level=None)
        os.chmod(path, 0o600)
        self.db.execute("pragma synchronous = normal")
        self.db.executescript(SCHEMA)

    @contextmanager
    def change(self) -> Iterator[None]:
        """Everything inside happens at once, with no other process in between."""
        self.db.execute("begin immediate")
        try:
            yield
        except BaseException:
            self.db.execute("rollback")
            raise
        self.db.execute("commit")

    def add(self, job: Job) -> int:
        cursor = self.db.execute("insert into jobs (finished, data) values (0, '{}')")
        job.id = int(cursor.lastrowid or 0)
        self.save(job)
        self.wake()
        return job.id

    def wake(self) -> None:
        """Let the scheduler run again now instead of waiting out the rest of its second."""
        self.set_meta("tick", 0)

    def save(self, job: Job) -> None:
        self.db.execute("update jobs set finished = ?, data = ? where id = ?",
                        (int(job.finished), json.dumps(asdict(job)), job.id))

    def get(self, job_id: int) -> Optional[Job]:
        row = self.db.execute("select data from jobs where id = ?", (job_id,)).fetchone()
        return load_job(row[0]) if row else None

    def open_jobs(self) -> List[Job]:
        rows = self.db.execute("select data from jobs where finished = 0 order by id")
        return [load_job(row[0]) for row in rows]

    def recent(self, count: int) -> List[Job]:
        rows = self.db.execute("select data from jobs where finished = 1 order by id desc limit ?", (count,))
        return [load_job(row[0]) for row in rows]

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("select value from meta where key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key: str, value: Any) -> None:
        self.db.execute("replace into meta values (?, ?)", (key, json.dumps(value)))

    def record_usage(self, job: Job) -> None:
        self.db.execute("insert into usage values (?, ?, ?, ?, ?)",
                        (job.key, time.time(), job.mem_peak, job.average_cores, job.active_seconds))

    def past_usage(self, key: str) -> Optional[Dict[str, float]]:
        """The most a job like this used over its last five successful runs."""
        row = self.db.execute(
            "select max(mem), max(cores), avg(seconds), count(*) from "
            "(select * from usage where key = ? order by time desc limit 5)", (key,)).fetchone()
        return dict(mem=row[0], cores=row[1], seconds=row[2], runs=row[3]) if row[3] else None

    def known_small(self, command: str, cwd: str) -> bool:
        """True if this exact command has only ever been quick and light here."""
        runs = [j for j in self.recent(KEEP_JOBS) if j.command == command and j.cwd == cwd and j.state == DONE][:5]
        return len(runs) >= 2 and all(j.mem_peak < 512 * 1024 ** 2 and j.ended - j.started < 20 for j in runs)

    def learn(self, job: Job) -> bool:
        """Replace a job's estimate with what earlier runs measured."""
        past = self.past_usage(job.key)
        if not past:
            return False
        # A measurement wins over a lower request, so a hopeful number cannot overfill the machine.
        job.mem = max(int(past["mem"] * 1.15), job.asked_mem)
        job.cores = job.asked_cores or past["cores"]
        job.measured = True
        job.source = f"measured over {past['runs']} runs" if past["runs"] > 1 else "measured last time"
        return True

    def add_reading(self, now: float, data: Dict[str, Any]) -> None:
        self.db.execute("insert into readings values (?, ?)", (now, json.dumps(data)))
        self.db.execute("delete from readings where time < ?", (now - KEEP_READINGS_SECONDS,))

    def readings(self, start: float, end: float) -> List[Dict[str, Any]]:
        rows = self.db.execute("select time, data from readings where time between ? and ? order by time", (start, end))
        return [dict(json.loads(data), time=when) for when, data in rows]

    def prune(self) -> None:
        """Forget old jobs and delete the log files that belonged to them."""
        old = self.db.execute("select id, data from jobs where finished = 1 order by id desc limit -1 offset ?",
                              (KEEP_JOBS,)).fetchall()
        for job_id, data in old:
            log = json.loads(data).get("log")
            if log:
                Path(log).unlink(missing_ok=True)
            self.db.execute("delete from jobs where id = ?", (job_id,))
