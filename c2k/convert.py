from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq

MANIFEST = "segments"

# From the comma2k19 README: chunks 1-2 are the RAV4, chunks 3-10 the Civic.
DONGLE_VEHICLE: dict[str, str] = {
    "b0c9d2329ad1606b": "RAV4",
    "99c94dc769b5d96e": "Civic",
}

# global_pose holds: frame_gps_times (week, time-of-week), ECEF positions (m),
# ECEF velocities (m/s) and quaternions (component order not documented upstream).
POSE_COLUMNS: list[str] = [
    "gps_week", "gps_tow_s",
    "ecef_x_m", "ecef_y_m", "ecef_z_m",
    "vel_x_mps", "vel_y_mps", "vel_z_mps",
    "q0", "q1", "q2", "q3",
]


@dataclass(frozen=True)
class SignalSpec:
    name: str
    files: tuple[str, ...]
    kept: tuple[str, ...]
    dtypes: dict[str, str]

    def sql_type(self, col: str) -> str:
        return self.dtypes.get(col, "DOUBLE")


SPECS: tuple[SignalSpec, ...] = (
    SignalSpec(
        name="can_speed",
        files=("processed_log/CAN/speed/value", "can/speed/value", "speed.npy"),
        kept=("speed_mps",),
        dtypes={"speed_mps": "DOUBLE"},
    ),
    SignalSpec(
        name="can_steering",
        files=("processed_log/CAN/steering_angle/value", "can/steering_angle/value", "steering_angle.npy"),
        kept=("steering_angle_deg",),
        dtypes={"steering_angle_deg": "DOUBLE"},
    ),
    SignalSpec(
        name="can_radar",
        files=("processed_log/CAN/radar/value", "processed_log/CAN/radar/lead_one", "can/radar/lead_one", "radar.npy"),
        # Order must match the array columns: [forward dist, left dist, relative speed, ...]
        kept=("lead_dist_long_m", "lead_dist_lat_m", "rel_speed_mps"),
        dtypes={
            "lead_dist_long_m": "DOUBLE",
            "rel_speed_mps": "DOUBLE",
            "lead_dist_lat_m": "DOUBLE",
        },
    ),
)

TABLE_NAMES: tuple[str, ...] = tuple(s.name for s in SPECS) + ("pose",)

_ROUTE_RE = re.compile(
    r"^(?P<dongle>.+?)(?:\||--|_|--)(?P<route>\d{4}-\d{2}-\d{2}--\d{2}-\d{2}-\d{2})$"
)
_CHUNK_RE = re.compile(r"^Chunk_(\d+)$")


@dataclass(frozen=True)
class SegmentTask:
    dongle_id: str
    route: str
    segment: int
    src_dir: Path


def parse_segment_path(seg_path: Path | str) -> tuple[str, str, int, int]:
    p = Path(seg_path)
    if not p.name.isdigit():
        raise ValueError(f"Segment directory must be numeric: {p}")
    segment = int(p.name)
    route_dir = p.parent
    chunk_dir = route_dir.parent
    cm = _CHUNK_RE.match(chunk_dir.name)
    if not cm:
        raise ValueError(f"Expected Chunk_<n> parent directory, got: {chunk_dir}")
    chunk_num = int(cm.group(1))
    rm = _ROUTE_RE.match(route_dir.name)
    if not rm:
        raise ValueError(f"Unrecognized route directory name: {route_dir.name}")
    return rm.group("dongle"), rm.group("route"), segment, chunk_num


def _parse_segment_dir(seg_dir: Path, src_root: Path) -> SegmentTask | None:
    if not seg_dir.is_dir() or not seg_dir.name.isdigit():
        return None
    segment = int(seg_dir.name)
    route_dir = seg_dir.parent
    parent = route_dir.parent

    m = _ROUTE_RE.match(route_dir.name)
    if m:
        return SegmentTask(
            dongle_id=m.group("dongle"),
            route=m.group("route"),
            segment=segment,
            src_dir=seg_dir,
        )

    if parent != src_root and parent.parent != src_root:
        dongle_id = parent.name
        route = route_dir.name
        if dongle_id and route:
            return SegmentTask(
                dongle_id=dongle_id,
                route=route,
                segment=segment,
                src_dir=seg_dir,
            )

    if parent.parent == src_root:
        dongle_id = parent.name
        route = route_dir.name
        if dongle_id and route:
            return SegmentTask(
                dongle_id=dongle_id,
                route=route,
                segment=segment,
                src_dir=seg_dir,
            )

    return None


def _discover_tasks(src_root: Path, max_segments: int | None = None) -> list[SegmentTask]:
    tasks: list[SegmentTask] = []
    for candidate in sorted(src_root.rglob("*")):
        if candidate.is_dir() and candidate.name.isdigit():
            task = _parse_segment_dir(candidate, src_root)
            if task is not None:
                tasks.append(task)
                if max_segments is not None and len(tasks) >= max_segments:
                    break
    return tasks


def _find_array_file(seg_dir: Path, rel_candidates: tuple[str, ...]) -> Path | None:
    for rel in rel_candidates:
        p = seg_dir / rel
        if p.is_file():
            return p
        npy = p.with_suffix(".npy") if p.suffix != ".npy" else p
        if npy.is_file():
            return npy
    return None


def _extract_columns(arr: np.ndarray, kept: tuple[str, ...]) -> dict[str, np.ndarray]:
    if arr.ndim == 0 or arr.size == 0:
        return {k: np.empty(0, dtype=np.float64) for k in kept}

    if arr.dtype.names:
        names = set(arr.dtype.names)
        out: dict[str, np.ndarray] = {}
        for idx, col in enumerate(kept):
            if col in names:
                out[col] = np.asarray(arr[col], dtype=np.float64).ravel()
            elif len(arr.dtype.names) > idx:
                out[col] = np.asarray(arr[arr.dtype.names[idx]], dtype=np.float64).ravel()
            else:
                out[col] = np.full(len(arr), np.nan, dtype=np.float64)
        return out

    arr_2d = np.atleast_2d(np.asarray(arr, dtype=np.float64))
    if arr_2d.shape[0] == 1 and arr.ndim == 1 and len(kept) == 1:
        arr_2d = arr_2d.reshape(-1, 1)
    elif arr_2d.shape[0] < arr_2d.shape[1] and len(kept) > 1 and arr_2d.shape[0] == len(kept):
        arr_2d = arr_2d.T

    n_rows = arr_2d.shape[0]
    out = {}
    for idx, col in enumerate(kept):
        if idx < arr_2d.shape[1]:
            out[col] = arr_2d[:, idx].astype(np.float64, copy=False)
        else:
            out[col] = np.full(n_rows, np.nan, dtype=np.float64)
    return out


def _build_time_and_signal(
    seg_dir: Path,
    rel_candidates: tuple[str, ...],
    kept: tuple[str, ...],
    default_hz: float = 10.0,
    allow_speed_t_fallback: bool = True,
    ref_t0: float | None = None,
) -> tuple[dict[str, np.ndarray], float | None, float]:
    arr_path = _find_array_file(seg_dir, rel_candidates)
    if arr_path is None:
        empty = {c: np.empty(0, dtype=np.float64) for c in ("t", "t_rel", *kept)}
        return empty, None, 0.0

    raw = np.load(arr_path, allow_pickle=False)
    cols = _extract_columns(raw, kept)
    n = len(next(iter(cols.values()))) if kept else len(raw)
    if n == 0:
        empty = {c: np.empty(0, dtype=np.float64) for c in ("t", "t_rel", *kept)}
        return empty, None, 0.0

    t_candidates: list[str] = [str(Path(rel_candidates[0]).parent / "t")]
    if allow_speed_t_fallback:
        t_candidates.append("processed_log/CAN/speed/t")
    t_candidates.append("t.npy")

    t_path = _find_array_file(seg_dir, tuple(t_candidates))
    if t_path is not None and t_path != arr_path:
        t_arr = np.asarray(np.load(t_path, allow_pickle=False), dtype=np.float64).ravel()
        if len(t_arr) != n:
            raise ValueError(f"unexpected shape: signal rows ({n}) != timestamp rows ({len(t_arr)})")
    else:
        raise ValueError(
            f"no timestamp array found for {arr_path.name}; refusing to invent one"
        )

    t0 = float(t_arr[0])
    base_t0 = ref_t0 if ref_t0 is not None else t0
    t_rel = t_arr - base_t0
    duration = float(t_rel[-1]) if n > 1 else 0.0
    return {"t": t_arr, "t_rel": t_rel, **cols}, t0, duration


def _write_single_partition(
    out_root: Path,
    table_name: str,
    task: SegmentTask,
    columns: dict[str, Any],
) -> None:
    target_dir = (
        out_root
        / table_name
        / f"dongle_id={task.dongle_id}"
        / f"route={task.route}"
        / f"segment={task.segment}"
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    table = pa.table(columns)
    pq.write_table(table, target_dir / "data.parquet", compression="zstd")


def _chunk_of(path: Path) -> int:
    """Chunk number from a ``Chunk_<n>`` ancestor folder, or -1 if there is none."""
    for part in reversed(Path(path).parts):
        m = _CHUNK_RE.match(part)
        if m:
            return int(m.group(1))
    return -1


def _source_label(path: Path) -> str:
    """Portable provenance (no drive letters or user names in published data)."""
    return "/".join(Path(path).parts[-3:])


def _load_pose(seg_dir: Path, ref_t0: float | None):
    """Read global_pose with its real per-frame timestamps; None if absent."""
    gp = seg_dir / "global_pose"
    names = ("frame_times", "frame_gps_times", "frame_positions",
             "frame_velocities", "frame_orientations")
    paths = [_find_array_file(gp, (n,)) for n in names]
    if any(p is None for p in paths):
        return None
    times, gps, pos, vel, ori = (
        np.asarray(np.load(p, allow_pickle=False), dtype=np.float64) for p in paths
    )
    times = times.ravel()
    n = len(times)
    if not (n and gps.shape == (n, 2) and pos.shape == (n, 3)
            and vel.shape == (n, 3) and ori.shape == (n, 4)):
        raise ValueError(f"unexpected shape: global_pose arrays disagree for {n} frame times")
    stacked = np.column_stack([gps, pos, vel, ori])
    base = ref_t0 if ref_t0 is not None else float(times[0])
    cols: dict[str, Any] = {"t": times, "t_rel": times - base}
    for i, name in enumerate(POSE_COLUMNS):
        cols[name] = stacked[:, i]
    return cols, float(times[0])


def _convert_one(task: SegmentTask, out_root: Path, force: bool) -> str:
    manifest_file = (
        out_root
        / MANIFEST
        / f"dongle_id={task.dongle_id}"
        / f"route={task.route}"
        / f"segment={task.segment}"
        / "data.parquet"
    )
    if manifest_file.exists() and not force:
        return "skipped"

    row_counts: dict[str, int] = {}
    t0_candidates: list[float] = []
    durations: dict[str, float] = {}

    speed_t_file = _find_array_file(task.src_dir, ("processed_log/CAN/speed/t",))
    ref_t0: float | None = None
    if speed_t_file is not None:
        st_arr = np.asarray(np.load(speed_t_file, allow_pickle=False), dtype=np.float64).ravel()
        if st_arr.size > 0:
            ref_t0 = float(st_arr[0])

    for spec in SPECS:
        data, t0, dur = _build_time_and_signal(
            task.src_dir,
            spec.files,
            spec.kept,
            ref_t0=ref_t0,
        )
        n_rows = len(data["t_rel"])
        row_counts[spec.name] = n_rows
        if t0 is not None:
            t0_candidates.append(t0)
        durations[spec.name] = dur
        if n_rows > 0:
            _write_single_partition(out_root, spec.name, task, data)

    pose = _load_pose(task.src_dir, ref_t0)
    pose_rows = 0
    if pose is not None:
        pose_data, pose_t0 = pose
        pose_rows = len(pose_data["t_rel"])
        t0_candidates.append(pose_t0)
        if pose_rows > 0:
            _write_single_partition(out_root, "pose", task, pose_data)
    row_counts["pose"] = pose_rows

    # Duration comes from the CAN speed clock, never from a derived time axis.
    max_duration = durations.get("can_speed") or max(durations.values(), default=0.0)

    manifest_cols: dict[str, Any] = {
        "chunk": [_chunk_of(task.src_dir)],
        "vehicle": [DONGLE_VEHICLE.get(task.dongle_id, "unknown")],
        "source": [_source_label(task.src_dir)],
        "t0": [min(t0_candidates) if t0_candidates else 0.0],
        "duration_s": [max_duration if max_duration > 0 else 60.0],
    }
    for name in TABLE_NAMES:
        manifest_cols[f"n_{name}"] = [row_counts.get(name, 0)]

    _write_single_partition(out_root, MANIFEST, task, manifest_cols)
    return "converted"


def convert(
    src: Path,
    out: Path,
    workers: int = 1,
    force: bool = False,
    max_segments: int | None = None,
) -> dict[str, Any]:
    src_path = Path(src)
    out_path = Path(out)
    out_path.mkdir(parents=True, exist_ok=True)

    tasks = _discover_tasks(src_path, max_segments=max_segments)
    summary: dict[str, Any] = {
        "found": len(tasks),
        "converted": 0,
        "skipped": 0,
        "errors": [],
    }
    if not tasks:
        return summary

    if workers <= 1:
        for t in tasks:
            try:
                status = _convert_one(t, out_path, force)
                summary[status] += 1
            except Exception as exc:
                summary["errors"].append(f"{t.dongle_id}/{t.route}/{t.segment}: {exc}")
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_convert_one, t, out_path, force): t for t in tasks}
            for fut in as_completed(futures):
                t = futures[fut]
                try:
                    status = fut.result()
                    summary[status] += 1
                except Exception as exc:
                    summary["errors"].append(f"{t.dongle_id}/{t.route}/{t.segment}: {exc}")

    return summary


def build_s3_filesystem() -> tuple[pafs.S3FileSystem, str]:
    fs = pafs.S3FileSystem(
        endpoint_override=os.getenv("S3_ENDPOINT", "localhost:9000"),
        access_key=os.getenv("S3_ACCESS_KEY", "lakehouseadmin"),
        secret_key=os.getenv("S3_SECRET_KEY", "lakehouseadmin123"),
        scheme=os.getenv("S3_SCHEME", "http"),
        force_virtual_addressing=False,
    )
    bucket = os.getenv("S3_BUCKET", "comma2k19-lake")
    return fs, bucket


def sync_local_parquet_to_s3(local_parquet_root: Path) -> int:
    fs, bucket = build_s3_filesystem()
    local_root = Path(local_parquet_root)
    uploaded = 0
    for local_file in local_root.rglob("*.parquet"):
        rel_key = local_file.relative_to(local_root).as_posix()
        remote_path = f"{bucket}/{rel_key}"
        remote_dir = remote_path.rsplit("/", 1)[0]
        fs.create_dir(remote_dir, recursive=True)
        with open(local_file, "rb") as src_f, fs.open_output_stream(remote_path) as dst_f:
            dst_f.write(src_f.read())
        uploaded += 1
    return uploaded
