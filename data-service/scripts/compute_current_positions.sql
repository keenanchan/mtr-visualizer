-- 1. Repopulate the train_eta_progress staging table from the latest raw poll
TRUNCATE TABLE train_eta_progress;

INSERT INTO train_eta_progress (line_code, line_name, direction, station_code, destination, eta, polled_at, progress, stop_number, dist_from_prev, line_kmph)
SELECT
    r.line_code,
    ls.line_name,
    r.direction,
    r.station_code,
    d.station_name      AS destination,
    r.eta,
    r.polled_at,
    sp.progress,
    sp.stop_number,
    sp.dist_from_prev,
    ls.kmph             AS line_kmph
FROM train_eta_raw r
JOIN station_progress sp
  ON (r.line_code, r.station_code, r.direction) = (sp.line_code, sp.station_code, sp.direction)
JOIN (select line_code, line_name, direction, kmph from line_shapes) ls
  ON (r.line_code, r.direction) = (ls.line_code, ls.direction)
JOIN (select line_code, station_code, direction, station_name from station_metadata) d
  ON (r.line_code, r.destination, r.direction) = (d.line_code, d.station_code, d.direction)
WHERE r.polled_at > now() - interval '10 second' -- keep the table small for demo
      -- cull overly far ETAs (calc. dist > 2.0 * station_dist, after accounting for 45s dwell time)
  AND ls.kmph * 1/3600.0 * GREATEST(EXTRACT(EPOCH from r.eta - now()) - 45, 0.0) <= 1.6 * sp.dist_from_prev;

-- 2. Refresh the interpolated positions (view is created once in db-init)
REFRESH MATERIALIZED VIEW current_train_positions;
