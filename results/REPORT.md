# comma2k19 coverage and gap report

**Scope:** 188 segment(s), 3.1218 driving hours, 21 route(s), 1 vehicle(s), route dates 2018-07-27 to 2018-08-17.

Cells with 0 are real gaps in *this* conversion, not necessarily in the full dataset.

## Driving hours by vehicle and route clock hour

Clock hour is derived from the route name (route start plus segment offset); upstream does not document its time zone.

| vehicle | route_clock_hours | segments | driving_hours |
|---|---|---|---|
| Civic | 00-06 | 0 | 0 |
| Civic | 06-12 | 0 | 0 |
| Civic | 12-18 | 0 | 0 |
| Civic | 18-24 | 0 | 0 |
| RAV4 | 00-06 | 0 | 0 |
| RAV4 | 06-12 | 77 | 1.2831 |
| RAV4 | 12-18 | 69 | 1.1388 |
| RAV4 | 18-24 | 42 | 0.6999 |

## Driving hours by vehicle and speed band

| vehicle | speed_kmh | driving_hours |
|---|---|---|
| Civic | <30 | 0 |
| Civic | 30-60 | 0 |
| Civic | 60-90 | 0 |
| Civic | 90-120 | 0 |
| Civic | >=120 | 0 |
| RAV4 | <30 | 0.4791 |
| RAV4 | 30-60 | 0.318 |
| RAV4 | 60-90 | 0.4213 |
| RAV4 | 90-120 | 1.8099 |
| RAV4 | >=120 | 0.0946 |

## Tagged events per driving hour

| vehicle | event_type | events | driving_hours | events_per_hour |
|---|---|---|---|---|
| Civic | moderate_braking | 0 | 0 | – |
| Civic | hard_braking | 0 | 0 | – |
| Civic | steering_rate_high | 0 | 0 | – |
| Civic | close_lead_caution | 0 | 0 | – |
| Civic | close_lead_critical | 0 | 0 | – |
| Civic | car_following | 0 | 0 | – |
| RAV4 | moderate_braking | 27 | 3.1218 | 8.65 |
| RAV4 | hard_braking | 4 | 3.1218 | 1.28 |
| RAV4 | steering_rate_high | 239 | 3.1218 | 76.56 |
| RAV4 | close_lead_caution | 12 | 3.1218 | 3.84 |
| RAV4 | close_lead_critical | 0 | 3.1218 | 0 |
| RAV4 | car_following | 253 | 3.1218 | 81.04 |

## Signal health

`median_hz` is per segment; radar rows are interleaved across tracks, so its rate is the aggregate over tracks.

| signal | segments_total | segments_with_data | pct_segments_present | rows | median_hz | max_gap_s |
|---|---|---|---|---|---|---|
| can_speed | 188 | 188 | 100 | 931815 | 82.9 | 0.035 |
| can_steering | 188 | 188 | 100 | 931821 | 82.9 | 0.038 |
| can_radar | 188 | 188 | 100 | 1388559 | 124.79 | 16.992 |
| pose | 188 | 188 | 100 | 224783 | 20 | 0.1 |

## Segments missing a signal

None: every converted segment has every signal.

## Event thresholds used

```
brake_flag_mps2=2.0
brake_hard_mps2=3.0
brake_min_bins=3
brake_tol_bins=2
steer_rate_degps=15.0
steer_min_bins=2
steer_tol_bins=2
lead_max_range_m=60.0
lead_max_lat_m=1.8
lead_min_speed_mps=2.0
ttc_caution_s=4.0
ttc_critical_s=2.0
ttc_min_bins=2
ttc_tol_bins=2
follow_min_bins=30
follow_tol_bins=3
```
