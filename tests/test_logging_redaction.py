import json
import logging

from app.core.logging_config import JSONFormatter


def test_formatter_redacts_credential_fields_and_bearer_tokens():
    record = logging.LogRecord(
        "test", logging.ERROR, __file__, 1,
        "request failed with Bearer abc.def.ghi", (), None,
    )
    record.extra_fields = {"api_key": "ihub-secret", "message_detail": "X-API-Key: ihub-raw"}
    rendered = JSONFormatter().format(record)
    parsed = json.loads(rendered)

    assert "abc.def.ghi" not in rendered
    assert "ihub-secret" not in rendered
    assert "ihub-raw" not in rendered
    assert parsed["api_key"] == "[REDACTED]"
