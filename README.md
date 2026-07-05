# MTR Real Time Map

## Introduction
Real-time dashboard for trains active in the Hong Kong MTR (Mass Transit Railway) system. 

For each station, estimated times of arrivals for the next few trains are polled from the publicly available [MTR Next Train API](https://data.gov.hk/en-data/dataset/mtr-data2-nexttrain-data), using RabbitMQ. At the same time, we use [Overpass Turbo](https://overpass-turbo.eu/) to obtain geoJSON assets of each line, including station / platform locations. These assets are stored using timescaleDB (time-series database), and PostGIS (geographical data).

Assuming each train travels at ~40 kmph and assuming roughly 45 seconds of dwell time per station, using the derived geographical assets we are able to filter station-wise ETAs to those that correspond to trains that are traveling from the immediately preceding station. By doing this, we can gain a rough measure of train locations by converting ETAs, first to remaining travel time and then to line-wise progress. 

Note that delay handling is still a work in progress; any delays or service disruptions will affect the accuracy of this visualization.

This visualization currently only displays three lines (Island Line, Tsuen Wan Line, Kwun Tong Line), but there are plans to add more lines. Another line of improvement is to use MTR's [Train Trip Planner](https://www.mtr.com.hk/en/customer/jp/index.php) for a better measure of travel times between stations.

## Architecture

```
MTR Next Train API ──▶ producer ──▶ RabbitMQ ──▶ consumer ──▶ TimescaleDB
                                       ▲                          │
                                       │ ingest.done              │ hypertable +
                                       │                          │ retention policy
                                  data-service ◀──────────────────┘
                                       │  (staging refresh +
                                       │   materialized view)
                                       ▼
                                    Grafana (port 3000, anonymous viewer)
```

- **producer** polls the Next Train API for every station on the tracked lines and publishes one snapshot per cycle to the `mtr` exchange.
- **consumer** unpacks snapshots into `train_eta_raw` (a TimescaleDB hypertable with an automatic retention policy) and emits an `ingest.done` notification.
- **data-service** bootstraps the geographical assets (station points, flattened line shapes, per-station line progress) and, on each `ingest.done`, repopulates the staging table and refreshes the `current_train_positions` materialized view.
- **Grafana** renders the interpolated train positions on a geomap; anonymous visitors get read-only access.

## Getting Started Locally

Ensure Docker is installed and running. After cloning this repo, create your environment file and set credentials:

```
cp .env.example .env
# edit .env and set POSTGRES_PASSWORD, RABBITMQ_PASSWORD, GRAFANA_ADMIN_PASSWORD
```

Then run the following command within the root folder:
```
docker compose up --build -d
```

You can then navigate to http://localhost:3000, which houses the exposed Grafana data visualization port. 

To stop the application, run:
```
docker compose down
```

> Note: if you are upgrading an existing deployment, the database schema changed
> (retention policy, materialized view created at init). The simplest migration is
> `docker compose down -v` to rebuild the data volume — all stored data is
> re-derived from the API and geoJSON assets within minutes.

## Security & Operations

Only Grafana (port 3000) is published to the host; TimescaleDB and RabbitMQ are reachable exclusively on the internal Docker network. All credentials come from `.env` (gitignored), container logs are rotated (10 MB × 3 files per service), and raw ETA data expires automatically via a TimescaleDB retention policy.

Deploying to a public server? Read [OPERATIONS.md](OPERATIONS.md) first — it covers firewalling (including the Docker/ufw pitfall), TLS, and recovering from a compromised host.

## Contact
Happy to answer any questions! Please contact me at keenanjchan@gmail.com.

Or, visit me at [my website](https://www.keenanchan.com). Let's talk more!
