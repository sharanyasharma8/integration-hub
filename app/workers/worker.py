"""RQ worker and durable PostgreSQL outbox dispatcher lifecycle."""
import logging
import threading

import redis
from rq import Queue, Worker

from app.core.config import settings
from app.core.logging_config import configure_logging
from app.core.metrics import QUEUE_DEPTH
from app.workers.outbox_dispatcher import run_outbox_dispatcher
from app.workers.catalog_recovery_scheduler import run_catalog_recovery_scheduler

logger = logging.getLogger("integrationhub.worker")

_redis_conn = redis.from_url(settings.REDIS_URL)
_QUEUE_NAME = "webhooks"


def get_delivery_queue() -> Queue:
    return Queue(_QUEUE_NAME, connection=_redis_conn)


def main() -> None:
    configure_logging()
    queue = get_delivery_queue()
    stop_event = threading.Event()
    dispatcher = threading.Thread(
        target=run_outbox_dispatcher,
        args=(stop_event,),
        name="webhook-outbox-dispatcher",
        daemon=True,
    )
    dispatcher.start()
    recovery_scheduler = threading.Thread(
        target=run_catalog_recovery_scheduler,
        args=(stop_event,),
        name="catalog-abandoned-run-recovery",
        daemon=True,
    )
    recovery_scheduler.start()
    worker = Worker([queue], connection=_redis_conn)
    logger.info("Starting IntegrationHub worker", extra={"extra_fields": {"queue": _QUEUE_NAME}})
    try:
        worker.work(with_scheduler=False, logging_level=settings.LOG_LEVEL)
    finally:
        stop_event.set()
        dispatcher.join(timeout=10)
        recovery_scheduler.join(timeout=10)
        try:
            QUEUE_DEPTH.set(queue.count)
            _redis_conn.close()
        except redis.RedisError:
            logger.warning("Redis connection cleanup failed")


if __name__ == "__main__":
    main()
