"""
refresh_train_positions.py
    - On each 'ingest.done' notification, repopulate the train_eta_progress
      staging table and refresh the current_train_positions materialized view.

usage:
    python refresh_train_positions.py
"""

import logging
import os
import sys
import time

import pika
import psycopg2
from pika.exchange_type import ExchangeType

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("refresh_train_positions")

SQL_PATH = "/scripts/compute_current_positions.sql"
RECONNECT_DELAY_S = 5

with open(SQL_PATH, "r") as f:
    REFRESH_SQL = f.read()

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


def callback(channel, method, properties, body):
    # The message carries no data — it only signals "new raw rows landed".
    # On failure we ack anyway: the next ingest cycle retries the refresh,
    # so requeueing would only create a hot redelivery loop.
    global conn
    try:
        db = get_conn()
        with db, db.cursor() as cur:
            cur.execute(REFRESH_SQL)
        logger.info("Refreshed train positions.")
    except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
        logger.warning("DB connection lost during refresh (%s); will reconnect", exc)
        try:
            conn.close()
        except Exception:
            pass
        conn = None
    except psycopg2.Error:
        logger.exception("Refresh failed; skipping this cycle")
        try:
            conn.rollback()
        except Exception:
            pass
    channel.basic_ack(delivery_tag=method.delivery_tag)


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

            mq_channel.exchange_declare(
                exchange='mtr',
                exchange_type=ExchangeType.topic.value
            )

            # Queue notifying data-service that ingestion is done,
            # triggering a materialized view refresh
            mq_channel.queue_declare(queue="ingest.done", durable=True)
            mq_channel.queue_bind(
                exchange='mtr',
                queue='ingest.done',
                routing_key='ingest.done'
            )

            mq_channel.basic_qos(prefetch_count=1)
            mq_channel.basic_consume(
                queue="ingest.done",
                on_message_callback=callback
            )

            logger.info(" [*] Waiting for ingest notifications...")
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
