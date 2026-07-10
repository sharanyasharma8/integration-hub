"""
RQ worker process entrypoint.

Run with:  python -m app.workers.worker

This process is entirely separate from the FastAPI application
process — it is started as its own container/service (see
docker-compose.yml) and does nothing but pull jobs off the "webhooks"
queue and execute them. Scaling webhook delivery throughput means
scaling the number of these worker processes, independently of the
API's own scaling.

`--with-scheduler` equivalent: RQ's `Queue.enqueue_in` schedules a job
for future execution via RQ's built-in scheduler, which requires the
worker to be started with scheduling enabled (handled here via
`Worker(..., )` combined with running the queue's scheduler in the
same process for this project's scope).
"""

import logging

import redis
from rq import Queue, Worker

from app.core.config import settings

logger = logging.getLogger("integrationhub.worker")

_redis_conn = redis.from_url(settings.REDIS_URL)
_QUEUE_NAME = "webhooks"


def get_delivery_queue() -> Queue:
    """Returns the RQ Queue used for webhook delivery jobs."""
    return Queue(_QUEUE_NAME, connection=_redis_conn)


def main() -> None:
    logging.basicConfig(level=settings.LOG_LEVEL)
    queue = get_delivery_queue()
    worker = Worker([queue], connection=_redis_conn)
    logger.info("Starting IntegrationHub worker on queue '%s'", _QUEUE_NAME)
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
