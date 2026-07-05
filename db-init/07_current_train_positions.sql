-- Materialized view: current_train_positions
--  - Interpolates each train's current position along its line
--  - Produces lat/lon so Grafana can plot points
--
-- Created once (empty) at init time; data-service refreshes it after each
-- ingest cycle with REFRESH MATERIALIZED VIEW. Recreating it per cycle
-- (the old approach) bloats the catalog/WAL and briefly breaks readers.
CREATE MATERIALIZED VIEW IF NOT EXISTS current_train_positions AS
WITH cte AS (
    SELECT
        t.line_code,
        t.line_name,
        t.direction,
        t.destination,
        t.station_code,
        s.station_code      AS prev_station_code,
        t.progress          AS prog_to,
        s.progress          AS prog_from,
        t.eta,
        t.polled_at,
        LEAST(1.0, GREATEST(0.0,
            1.0 - EXTRACT(EPOCH from t.eta - now()) /
            (3600.0 * t.dist_from_prev / t.line_kmph)
        )) AS frac
    FROM train_eta_progress t
    JOIN station_progress s
      ON (t.line_code, t.stop_number - 1, t.direction) = (s.line_code, s.stop_number, s.direction)
)
SELECT
    c.line_code,
    c.line_name,
    c.direction,
    c.destination,
    c.prog_from + (c.prog_to - c.prog_from) * c.frac    AS progress_now,

    -- Real interpolated point on curved geometry
    ST_Y(point) AS lat,
    ST_X(point) AS lon
FROM cte c
JOIN line_shapes ls
  ON ls.line_code = c.line_code
  AND ls.direction = c.direction
CROSS JOIN LATERAL
    ST_LineInterpolatePoint(ls.geom, c.prog_from + (c.prog_to - c.prog_from) * c.frac) AS point
WITH DATA;

-- Index for quick Grafana queries
CREATE INDEX IF NOT EXISTS current_train_positions_line_dir_idx
    ON current_train_positions (line_code, direction);
