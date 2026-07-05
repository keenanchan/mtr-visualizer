import json
import logging
import os
import sys
import time
from random import random

import pika
import requests
from pika.exchange_type import ExchangeType

from line_station import Line, line_stations

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("producer")

API_URL = "https://rt.data.gov.hk/v1/transport/mtr/getSchedule.php"
REQUEST_TIMEOUT_S = 10
POLL_INTERVAL_S = int(os.getenv("POLL_INTERVAL_SECONDS", "10"))
RECONNECT_DELAY_S = 5

# Hardcoded routing_key for now!
LINES = [Line.ISL, Line.TWL, Line.KTL]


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
            connection = pika.BlockingConnection(params)
            channel = connection.channel()
            channel.exchange_declare(
                exchange='mtr',
                exchange_type=ExchangeType.topic.value
            )
            return connection, channel
        except pika.exceptions.AMQPConnectionError as exc:
            logger.warning("RabbitMQ not reachable (%s); retrying in %ss", exc, RECONNECT_DELAY_S)
            time.sleep(RECONNECT_DELAY_S)


def poll_lines(connection):
    """Fetch the next-train schedule for every station on every tracked line.

    A failed station is skipped rather than failing the whole cycle.
    """
    payload = []
    for line in LINES:
        for station in line_stations[line]:
            try:
                response = requests.get(
                    API_URL,
                    params={"line": line.value, "sta": station.value},
                    timeout=REQUEST_TIMEOUT_S,
                )
                response.raise_for_status()
                payload.append(response.json())
            except (requests.RequestException, ValueError) as exc:
                logger.warning("Skipping %s-%s: %s", line.value, station.value, exc)

            # A full poll cycle takes longer than the AMQP heartbeat interval,
            # so service the connection between requests; also stay polite to
            # the public API with a small jittered delay.
            connection.sleep(random() * 0.4)
    return payload


def main():
    logger.info(" [*] Started producer loop.")

    while True:
        connection, channel = connect_mq()
        try:
            while True:
                payload = poll_lines(connection)
                if payload:
                    channel.basic_publish(
                        exchange='mtr',
                        routing_key='eta',
                        body=json.dumps(payload)
                    )
                    logger.info(" [x] Sent API payload to queue (%d station responses)", len(payload))
                else:
                    logger.warning("No station data fetched this cycle")
                connection.sleep(POLL_INTERVAL_S)
        except pika.exceptions.AMQPError as exc:
            logger.warning("RabbitMQ connection lost (%s); reconnecting", exc)
            time.sleep(RECONNECT_DELAY_S)
        except Exception:
            logger.exception("Unexpected error in producer loop; restarting")
            time.sleep(RECONNECT_DELAY_S)
        finally:
            try:
                connection.close()
            except Exception:
                pass


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logger.info("Interrupted")
        try:
            sys.exit(0)
        except SystemExit:
            os._exit(0)
