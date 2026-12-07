"""Regression tests for converter bugs that silently corrupted the published report.

Each test pins one bug that actually happened:
  * radar lateral distance and relative speed were swapped,
  * pose got an invented time axis (and six NaN columns),
  * manifest duration was derived from that invented axis (hours doubled),
  * Civic segments were labelled "unknown" and the chunk number was wrong,
  * the manifest stored the local drive path (leaks user names when published).

Folder names use "_" between dongle id and route so the tests also run on Windows,
where "|" is not allowed in file names.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest

from c2k import convert

CIVIC = "99c94dc769b5d96e"
RAV4 = "b0c9d2329ad1606b"
ROUTE = "2018-08-02--08-34-47"
T0 = 1000.0


def _save(path: Path, arr: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:  # no .npy suffix, like upstream
        np.save(f, arr)


def _segment(root: Path, chunk: int, dongle: str, seg_no: int, pose: bool = True) -> Path:
    seg = root / f"Chunk_{chunk}" / f"{dongle}_{ROUTE}" / str(seg_no)
    pl = seg / "processed_log"
    t = T0 + np.arange(0, 60, 1 / 83.0)
    _save(pl / "CAN/speed/t", t)
    _save(pl / "CAN/speed/value", np.full((len(t), 1), 25.0))
    _save(pl / "CAN/steering_angle/t", t)
    _save(pl / "CAN/steering_angle/value", np.zeros(len(t)))

    rt = T0 + np.arange(0, 60, 0.05)
    n = len(rt)
    # upstream column order: [forward dist, left dist, relative speed, nan, nan, address, new_track]
    radar = np.column_stack([
        np.full(n, 30.0), np.full(n, 0.5), np.full(n, -4.0),
        np.full(n, np.nan), np.full(n, np.nan), np.full(n, 528.0), np.zeros(n),
    ])
    _save(pl / "CAN/radar/t", rt)
    _save(pl / "CAN/radar/value", radar)

    if pose:
        m = 1200  # 20 Hz for 60 s
        gp = seg / "global_pose"
        _save(gp / "frame_times", T0 + np.arange(m) / 20.0)
        _save(gp / "frame_gps_times", np.column_stack([np.full(m, 2012.0), 404000.0 + np.arange(m) / 20.0]))
        _save(gp / "frame_positions", np.tile([-2712087.0, -4261670.0, 3881014.0], (m, 1)))
        _save(gp / "frame_velocities", np.tile([2.9, 4.0, 6.2], (m, 1)))
        _save(gp / "frame_orientations", np.tile([0.2, -0.8, -0.4, -0.3], (m, 1)))
    return seg


def _read(out: Path, table: str, dongle: str, seg_no: int) -> dict:
    p = out / table / f"dongle_id={dongle}" / f"route={ROUTE}" / f"segment={seg_no}" / "data.parquet"
    return pq.read_table(p).to_pydict()


@pytest.fixture()
def converted(tmp_path):
    src, out = tmp_path / "src", tmp_path / "out"
    _segment(src, 3, CIVIC, 5)
    _segment(src, 1, RAV4, 7)
    summary = convert.convert(src, out)
    assert summary["errors"] == [] and summary["converted"] == 2
    return out


def test_radar_columns_are_not_swapped(converted):
    r = _read(converted, "can_radar", CIVIC, 5)
    assert set(r["lead_dist_long_m"]) == {30.0}
    assert set(r["lead_dist_lat_m"]) == {0.5}   # left distance
    assert set(r["rel_speed_mps"]) == {-4.0}    # relative speed


def test_pose_uses_real_timestamps_and_real_columns(converted):
    p = _read(converted, "pose", CIVIC, 5)
    t_rel = np.array(p["t_rel"])
    assert len(t_rel) == 1200
    assert np.median(np.diff(t_rel)) == pytest.approx(0.05, abs=1e-6)   # 20 Hz, not 10
    assert abs(t_rel.min()) < 1 and 59 < t_rel.max() < 61               # not around -46000
    for col in ("gps_week", "ecef_x_m", "vel_z_mps", "q0", "q3"):
        assert not np.isnan(np.array(p[col])).any(), col
    assert "roll" not in p and "yaw" not in p                            # those were never in the data


def test_manifest_duration_comes_from_can_clock(converted):
    m = _read(converted, "segments", CIVIC, 5)
    assert m["duration_s"][0] == pytest.approx(60.0, abs=0.1)
    assert m["n_pose"][0] == 1200


def test_vehicle_and_chunk_labels(converted):
    civic = _read(converted, "segments", CIVIC, 5)
    rav4 = _read(converted, "segments", RAV4, 7)
    assert (civic["vehicle"][0], civic["chunk"][0]) == ("Civic", 3)
    assert (rav4["vehicle"][0], rav4["chunk"][0]) == ("RAV4", 1)


def test_manifest_source_is_portable(converted):
    src = _read(converted, "segments", CIVIC, 5)["source"][0]
    assert src == f"Chunk_3/{CIVIC}_{ROUTE}/5"
    assert ":" not in src and "\\" not in src


def test_missing_timestamps_are_an_error_not_invented(tmp_path):
    seg = _segment(tmp_path / "src", 3, CIVIC, 5)
    (seg / "processed_log/CAN/speed/t").unlink()   # the reference clock is gone
    s = convert.convert(tmp_path / "src", tmp_path / "out")
    assert s["converted"] == 0 and len(s["errors"]) == 1
    assert "refusing to invent" in s["errors"][0]


def test_pickled_arrays_are_rejected(tmp_path):
    seg = _segment(tmp_path / "src", 3, CIVIC, 5)
    evil = np.empty(1, dtype=object)
    evil[0] = {"not": "an array"}
    path = seg / "processed_log/CAN/speed/value"
    with open(path, "wb") as f:
        np.save(f, evil, allow_pickle=True)
    s = convert.convert(tmp_path / "src", tmp_path / "out")
    assert s["converted"] == 0 and len(s["errors"]) == 1
