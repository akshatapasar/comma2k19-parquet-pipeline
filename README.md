![CI](https://github.com/akshatapasar/comma2k19-parquet-pipeline/actions/workflows/ci.yml/badge.svg)

# comma2k19 → Partitioned Parquet Lakehouse & Scenario Tagging

A reproducible data engineering and scenario curation pipeline for the open
[comma2k19](https://github.com/commaai/comma2k19) driving dataset (33 h of
highway driving across 2019 one-minute segments, MIT-licensed). It converts
raw per-signal NumPy logs into Hive-partitioned Parquet, runs SQL scenario and
coverage queries in DuckDB, supports S3-compatible object storage (MinIO), and
verifies correctness with automated `pytest` checks.

## Engineering Highlights & Verified Results

- **189-Segment Pipeline Run:** Converted 189 `comma2k19` segments with 100% `can_radar` coverage (**1,398,659** radar rows) and tagged **800** kinematic and lead-vehicle events into `events.parquet`, `events.csv`, and `REPORT.md`.
- **Cross-Platform & Schema Hardening:** Added `parse_segment_path` and `--` route-separator handling so directory creation and parsing work reliably on Windows (`WinError 123` avoidance) as well as POSIX/NTFS layouts, while enforcing explicit signal-to-timestamp shape checks and accurate `can_radar` column mapping.
- **Idempotent Batch & S3 Sync:** Supports multi-worker conversion (`--workers`), manifest-based skip/resume (`--force`), graceful error capture on malformed segments, and `sync_local_parquet_to_s3` / `docker-compose.yml` for MinIO object storage.
- **Automated Test Suite:** 11/11 end-to-end tests in `tests/test_pipeline.py` pass via `python -m pytest`, covering synthetic ground-truth event injection, static-object exclusion, missing-signal reporting, idempotency, and malformed inputs.

## Core Questions Addressed

1. **Scenario Coverage:** Which driving regimes and kinematic events (`hard_braking`, `moderate_braking`, `steering_rate_high`, `close_lead_critical`, `close_lead_caution`, `car_following`) appear across segments, and where are safety-critical edge cases sparse or absent?
2. **Dataset Representativeness:** How heavily is the dataset skewed toward steady highway cruising versus lower-speed maneuvering, and how are segments distributed across vehicles (`dongle_id`), clock hours, and speed bands?
3. **Curated Snapshot Effectiveness:** How can stratified sampling policies retain rare safety-critical scenarios while downsampling routine highway segments into reproducible manifests and coverage reports?

## Architecture

1. **Ingestion & Partitioned Parquet (`c2k/convert.py`):** Discovers segment directories, validates array shapes and timestamps, extracts signal columns, and writes Hive-partitioned, `zstd`-compressed Parquet files plus a per-segment `segments` manifest.
2. **Object Storage (`docker-compose.yml` + PyArrow S3):** Provides a local MinIO setup and `build_s3_filesystem()` / `sync_local_parquet_to_s3()` helpers to push local Parquet partitions to S3-compatible buckets.
3. **SQL Event Tagging (`c2k/events.py` + `c2k/db.py`):** Uses DuckDB views over partitioned Parquet and gaps-and-islands window queries (`0.1 s` bins, `0.5 s` derivative windows) with configurable thresholds in `DEFAULTS`.
4. **Coverage & Gap Reporting (`c2k/coverage.py`):** Builds `CROSS JOIN` grids across vehicles, time-of-day buckets, speed bands, and event types so empty cells surface explicitly as `0` alongside signal health and missing-signal tables.

## Quickstart

```bash
pip install -r requirements.txt

# Clone the example segment from upstream comma2k19
git clone --depth 1 --no-recurse-submodules [https://github.com/commaai/comma2k19.git](https://github.com/commaai/comma2k19.git) raw/comma2k19

python -m c2k convert --src raw/comma2k19/Example_1 --out data/parquet
python -m c2k all --parquet data/parquet --out results
python -m pytest
