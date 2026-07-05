# Operations & Deployment Hardening

Checklist for running this stack on a public cloud host (Hetzner, DigitalOcean, etc.).

## If your server was locked / flagged by your provider

A cloud box running the pre-hardening version of this stack exposed PostgreSQL
(5432) and RabbitMQ (5672/15672) to the internet with default credentials.
Internet scanners find such services within hours, and exposed Postgres with
default credentials is routinely exploited for remote code execution
(`COPY FROM PROGRAM`), after which the host is used for crypto-mining or
outbound port scanning — exactly the behaviour that triggers provider abuse
locks.

**Treat the old host as compromised.** Do not simply unlock and restart:

1. Rebuild the server from a fresh OS image (all state in this project is
   re-derived from the public API and the geoJSON assets in this repo).
2. Rotate every credential that ever touched the box: SSH keys, any reused
   passwords, and the database/Grafana/RabbitMQ passwords in `.env`.
3. Deploy the current version of this stack following the checklist below.

## Network exposure

- The compose file publishes **only Grafana (3000)**. Keep it that way —
  TimescaleDB and RabbitMQ never need to be internet-reachable; services talk
  over the internal Docker network.
- **Docker publishes ports by bypassing ufw/firewalld.** A `ports:` mapping
  inserts iptables rules ahead of host firewall chains, so "ufw deny 5432"
  does not protect a published port. The only reliable protections are: don't
  publish the port, bind it to localhost (`127.0.0.1:5432:5432`), or use your
  provider's external firewall (e.g. Hetzner Cloud Firewalls).
- For ad-hoc admin access, use an SSH tunnel instead of publishing ports:
  `ssh -L 5432:localhost:5432 user@server` (after temporarily binding the port
  to 127.0.0.1), or `docker compose exec timescaledb psql -U postgres mtr`.
- Ideally put Grafana behind a reverse proxy with TLS (Caddy is a two-line
  config with automatic Let's Encrypt certificates) and publish only 80/443.

## Host basics

- SSH: key-based auth only (`PasswordAuthentication no`), and consider
  fail2ban or provider-level source IP restrictions.
- Enable unattended security upgrades (`unattended-upgrades` on Debian/Ubuntu).
- Enable a provider firewall allowing only 22 and 443 (or 3000 if running
  Grafana without a proxy).

## Disk & log hygiene (handled in the repo, verify after deploy)

- Container logs are capped via the compose `x-logging` anchor
  (json-file, 10 MB × 3 per service). Verify with `docker inspect` if you
  override logging elsewhere.
- Raw ETA rows expire automatically: `train_eta_raw` is a hypertable with
  1-hour chunks and a 6-hour retention policy (`db-init/01_init.sql`). No cron
  needed.
- The `current_train_positions` view is created once at init and refreshed
  in place — no per-cycle DROP/CREATE churn in the WAL.
- Periodically check `docker system df` and prune unused images after
  redeploys: `docker image prune -f`.

## Credentials

- All secrets live in `.env` (gitignored). Set strong unique values; generate
  with `openssl rand -hex 24`.
- Grafana anonymous access is **Viewer**-only by design (public dashboard).
  The admin password must still be strong — admin can create datasources and
  execute arbitrary SQL against the configured database.
- RabbitMQ uses a dedicated user from `.env`; the default `guest` account only
  ever works from localhost, and is not used by this stack.
