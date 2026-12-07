"""Consistency checks to run after `python -m c2k all` and before committing results.

    python scripts/check_report.py --parquet data/parquet --out results

Exit code 0 = all checks passed, 1 = at least one FAIL. Prints a scope line you can
paste into the README, so the README numbers always come from the data.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from c2k.db import connect  # noqa: E402

REL_TOL = 0.02  # 2 % tolerance between independent hour counts


def _rows(con, sql: str) -> list[tuple]:
    return con.sql(sql).fetchall()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help="results directory")
    a = ap.parse_args()

    con = connect(a.parquet)
    results: list[tuple[str, bool, str]] = []

    def check(name: str, fn) -> None:
        try:
            ok, msg = fn()
        except Exception as exc:  # a broken schema is a failed check, not a crash
            ok, msg = False, f"{type(exc).__name__}: {exc}"
        results.append((name, ok, msg))

    # 1. Manifest hours must match the hours implied by the CAN speed clock.
    def hours_match():
        man = _rows(con, "SELECT coalesce(sum(duration_s), 0) / 3600.0 FROM segments")[0][0]
        can = _rows(con, "SELECT coalesce(sum(span), 0) / 3600.0 FROM (SELECT max(t_rel) - min(t_rel) AS span "
                         "FROM can_speed GROUP BY dongle_id, route, segment)")[0][0]
        ok = can > 0 and abs(man - can) / can <= REL_TOL
        return ok, f"manifest {man:.3f} h vs CAN speed clock {can:.3f} h"

    check("manifest hours match CAN clock", hours_match)

    # 2. The hours printed in REPORT.md must match its own speed-band table.
    def report_internal():
        report = (a.out / "REPORT.md").read_text(encoding="utf-8")
        m = re.search(r"\*\*Scope:\*\* (\d+) segment\(s\), ([0-9.]+) driving hours", report)
        if not m:
            return False, "could not find the Scope line in REPORT.md"
        scope_h = float(m.group(2))
        with open(a.out / "coverage_vehicle_speedband.csv", newline="", encoding="utf-8") as f:
            band_h = sum(float(r["driving_hours"]) for r in csv.DictReader(f))
        ok = band_h > 0 and abs(scope_h - band_h) / band_h <= REL_TOL
        return ok, f"scope says {scope_h:.3f} h, speed-band table sums to {band_h:.3f} h"

    check("REPORT.md scope matches its speed-band table", report_internal)

    # 3. Segment durations should be about a minute.
    def durations():
        med = _rows(con, "SELECT median(duration_s) FROM segments")[0][0]
        return med is not None and 55 <= med <= 65, f"median segment duration {med:.1f} s (expected ~60)"

    check("segment durations ~60 s", durations)

    # 4. Pose is a 20 Hz signal.
    def pose_rate():
        hz = _rows(con, "SELECT median(hz) FROM (SELECT (count(*) - 1) / (max(t_rel) - min(t_rel)) AS hz "
                        "FROM pose GROUP BY dongle_id, route, segment)")[0][0]
        return hz is not None and 18 <= hz <= 22, f"median pose rate {hz:.2f} Hz (expected ~20)"

    check("pose rate ~20 Hz", pose_rate)

    # 5. Pose columns must hold data (no all-NaN placeholders).
    def pose_filled():
        bad = _rows(con, "SELECT count(*) FROM pose WHERE isnan(ecef_x_m) OR isnan(q0) OR isnan(vel_x_mps)")[0][0]
        return bad == 0, f"{bad} pose rows with NaN position/velocity/orientation"

    check("pose columns are populated", pose_filled)

    # 6. Every segment has a known vehicle label.
    def vehicles():
        rows = _rows(con, "SELECT dongle_id, count(*) FROM segments WHERE vehicle IS NULL OR vehicle = 'unknown' GROUP BY 1")
        return not rows, "all dongle ids mapped to a vehicle" if not rows else f"unmapped dongle ids: {rows}"

    check("no 'unknown' vehicles", vehicles)

    # 7. No developer paths leaked into the manifest.
    def sources():
        n = _rows(con, "SELECT count(*) FROM segments WHERE source LIKE '%:%' OR source LIKE '%\\%' ESCAPE '^' "
                       "OR source LIKE '/home/%' OR source LIKE '/Users/%'")[0][0]
        return n == 0, f"{n} manifest rows contain an absolute or drive path"

    check("manifest has no local paths", sources)

    width = max(len(n) for n, _, _ in results)
    for name, ok, msg in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {msg}")

    try:
        seg, hrs, chunks, vehs, routes, d0, d1 = _rows(
            con,
            "SELECT count(*), round(sum(duration_s) / 3600.0, 2), "
            "string_agg(DISTINCT CAST(chunk AS VARCHAR), ', '), string_agg(DISTINCT vehicle, ', '), "
            "count(DISTINCT dongle_id || route), min(substr(route, 1, 10)), max(substr(route, 1, 10)) FROM segments",
        )[0]
        print(f"\nREADME scope line: Chunk {chunks}: {seg} segments, {hrs} h, vehicle {vehs}, "
              f"{routes} routes, route dates {d0} to {d1}.")
    except Exception:
        pass

    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
