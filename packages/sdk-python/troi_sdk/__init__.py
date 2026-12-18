"""Transaction ROI Python SDK: send evidence events with batching, retries, idempotency and per-event receipts.

    from troi_sdk import TroiClient, make_event

    with TroiClient("https://troi.example.internal", api_key) as client:
        result = client.send_events([make_event(source="urn:acme:helpdesk", type="support.request.created",
                                                time="2026-12-15T09:00:00Z", id="tkt-881",
                                                data={"requested_amount": "40.00", "currency": "USD"})])
        assert result.ok, result.failed
"""

from .client import (
    DELIVERED,
    FAILED,
    BatchResult,
    DeliveryError,
    EventBuffer,
    Receipt,
    RetryPolicy,
    TroiClient,
    TroiError,
    __version__,
)
from .events import EventError, content_id, make_event, prepare

__all__ = ["DELIVERED", "FAILED", "BatchResult", "DeliveryError", "EventBuffer", "EventError", "Receipt",
           "RetryPolicy", "TroiClient", "TroiError", "__version__", "content_id", "make_event", "prepare"]
