import json
import logging
import os
import sys
import time
from datetime import datetime

import pika
import psycopg2
import pytz
from pika.exchange_type import ExchangeType
from psycopg2.extras import execute_values

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("consumer")

HK_TZ = pytz.timezone("Asia/Hong_Kong")
RECONNECT_DELAY_S = 5

# SQL to insert into train_eta_raw table
INSERT_SQL = """
INSERT INTO train_eta_raw
(line_code, station_code, destination, platform, direction, eta)
VALUES %s
"""

conn = None


def get_conn():
    """Return a live DB connection, retrying until Postgres is reachable."""
    global conn
    while conn is None or conn.closed:
        try:
            conn = psycopg2.connect(
                host=os.getenv("DB_HOST", "timescaledb"),
                port=os.getenv("DB_PORT", 5432),
                dbname=os.getenv("DB_NAME", "mtr"),
                user=os.getenv("DB_USER", "postgres"),
                password=os.getenv("DB_PASSWORD", ""),
            )
        except psycopg2.OperationalError as exc:
            logger.warning("Postgres not reachable (%s); retrying in %ss", exc, RECONNECT_DELAY_S)
            time.sleep(RECONNECT_DELAY_S)
    return conn


# Helper fn turning API JSON to list-of-tuples
def unpack_eta_snapshot(payloads):

    rows = []

    for payload in payloads:
        if payload.get("status", 0) == 0 or payload.get("sys_time", "-") == "-":
            continue
        for line_station, station_data in payload.get("data", {}).items():
            try:
                line_code, station_code = line_station.split('-')
            except ValueError:
                logger.warning("Skipping unexpected data key %r", line_station)
                continue
            for direction in ("UP", "DOWN"):
                for eta in station_data.get(direction, []):
                    try:
                        eta_utc = HK_TZ.localize(
                            datetime.strptime(
                                eta["time"],
                                "%Y-%m-%d %H:%M:%S"
                            )
                        ).astimezone(pytz.UTC)
                    except (KeyError, ValueError):
                        logger.warning("Skipping ETA with bad timestamp: %r", eta)
                        continue

                    rows.append((
                        line_code,          # line_code     TEXT
                        station_code,       # station_code  TEXT
                        eta.get('dest'),    # destination   TEXT
                        eta.get('plat'),    # platform      TEXT
                        direction,          # direction     TEXT
                        eta_utc,            # eta           TIMESTAMPTZ
                    ))
    return rows


# Callback fn to be called on message received
def callback(channel, method, properties, body):
    global conn

    try:
        payloads = json.loads(body)
        rows = unpack_eta_snapshot(payloads)
    except (ValueError, TypeError, AttributeError):
        # Malformed message: drop it rather than redeliver it forever
        logger.exception("Discarding malformed message")
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        return

    if not rows:    # just ack if nothing to save
        channel.basic_ack(delivery_tag=method.delivery_tag)
        return

    try:
        db = get_conn()
        with db, db.cursor() as cur:    # commit on success
            execute_values(cur, INSERT_SQL, rows, page_size=100)
    except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
        # Transient: reconnect on the next delivery. get_conn() throttles
        # retries, so redelivery cannot hot-loop while the DB is down.
        logger.warning("DB connection lost (%s); requeueing message", exc)
        try:
            conn.close()
        except Exception:
            pass
        conn = None
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
        return
    except psycopg2.Error:
        # Data/schema problem: requeueing would poison-loop, so drop it
        logger.exception("Insert failed; discarding message")
        try:
            conn.rollback()
        except Exception:
            pass
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        return

    channel.basic_ack(delivery_tag=method.delivery_tag)

    # Notify data-service that ingestion is done so it refreshes the
    # materialized view. Best effort: if this publish fails the next
    # cycle triggers the refresh instead.
    channel.basic_publish(
        exchange='mtr',
        routing_key='ingest.done',
        body=json.dumps({'status': 'success'})
    )

    logger.info("Inserted %d ETA rows", len(rows))


def connect_mq():
    """Connect to RabbitMQ, retrying until the broker is reachable."""
    credentials = pika.PlainCredentials(
        os.getenv("RABBITMQ_USER", "guest"),
        os.getenv("RABBITMQ_PASSWORD", "guest"),
    )
    params = pika.ConnectionParameters(
        host=os.getenv("RABBITMQ_HOST", "localhost"),
        credentials=credentials,
        heartbeat=120,
    )
    while True:
        try:
            return pika.BlockingConnection(params)
        except pika.exceptions.AMQPConnectionError as exc:
            logger.warning("RabbitMQ not reachable (%s); retrying in %ss", exc, RECONNECT_DELAY_S)
            time.sleep(RECONNECT_DELAY_S)


def main():
    while True:
        mq_connection = connect_mq()
        try:
            mq_channel = mq_connection.channel()

            # Declare the shared topic exchange
            mq_channel.exchange_declare(
                exchange='mtr',
                exchange_type=ExchangeType.topic.value
            )

            # Declare a queue on the channel. Msgs sent to a non-existent queue just get dropped!
            mq_channel.queue_declare(queue="mtr_eta", durable=True)

            # Declare another queue - this one notifies data-service when ingestion is done
            # This is to trigger materialized view updates
            mq_channel.queue_declare(queue="ingest.done", durable=True)

            # Bind the queue names to the exchange.
            mq_channel.queue_bind(
                exchange='mtr',
                queue="mtr_eta",
                routing_key="eta"
            )

            mq_channel.queue_bind(
                exchange='mtr',
                queue='ingest.done',
                routing_key='ingest.done'
            )

            # Process one message at a time
            mq_channel.basic_qos(prefetch_count=1)

            # Define consume behaviour
            mq_channel.basic_consume(
                queue="mtr_eta",
                on_message_callback=callback
            )

            # Announce waiting for messages
            logger.info(' [*] Waiting for messages...')
            mq_channel.start_consuming()
        except pika.exceptions.AMQPError as exc:
            logger.warning("RabbitMQ connection lost (%s); reconnecting", exc)
            time.sleep(RECONNECT_DELAY_S)
        finally:
            try:
                mq_connection.close()
            except Exception:
                pass


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        try:
            sys.exit(0)
        except SystemExit:
            os._exit(0)
