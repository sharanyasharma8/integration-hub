"""Redis integration smoke; CI requires a live disposable Redis service."""
import os
import uuid

import pytest

from app.core.redis_client import get_redis_connection
from app.core.rate_limit import _INCREMENT_SCRIPT


def test_redis_atomic_rate_counter():
    client = get_redis_connection()
    key = f"ihub:test-rate:{uuid.uuid4()}"
    try:
        first = client.eval(_INCREMENT_SCRIPT, 1, key, 30)
        second = client.eval(_INCREMENT_SCRIPT, 1, key, 30)
    except Exception:
        if os.getenv("REQUIRE_REDIS_TESTS") == "1":
            raise
        pytest.skip("Redis integration service is not available.")
    else:
        assert int(first[0]) == 1
        assert int(second[0]) == 2
        assert int(second[1]) > 0
    finally:
        try:
            client.delete(key)
        except Exception:
            pass
