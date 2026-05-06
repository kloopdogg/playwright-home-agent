"""Azure Service Bus receive / send helpers."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from azure.identity.aio import DefaultAzureCredential
from azure.servicebus import ServiceBusMessage
from azure.servicebus.aio import ServiceBusClient, ServiceBusReceiver

from .config import Settings

logger = logging.getLogger(__name__)

# Renew the message lock every 30 s (well within the default 60 s lock duration).
_LOCK_RENEWAL_INTERVAL = 30.0

# Type alias for the completion callback yielded to callers.
CompleteCallback = Callable[[], Coroutine[Any, Any, None]]


# ---------------------------------------------------------------------------
# Inbound task order
# ---------------------------------------------------------------------------

@dataclass
class TaskOrder:
    """Parsed inbound task from Service Bus."""

    url: str
    instruction: str
    correlation_id: str
    reply_to: str

    @classmethod
    def from_message(cls, msg: ServiceBusMessage) -> TaskOrder:
        """Deserialize a Service Bus message into a ``TaskOrder``.

        Raises ``ValueError`` if required fields are missing.
        """
        body = _read_body(msg)
        url = body.get("url")
        instruction = body.get("instruction")
        if not url or not instruction:
            raise ValueError(
                f"Message body must contain 'url' and 'instruction'. Got keys: {list(body.keys())}"
            )

        # CorrelationId and reply_to come from the native AMQP message properties
        # (set by the sender as msg.correlation_id and msg.reply_to).
        correlation_id = msg.correlation_id
        reply_to = msg.reply_to
        if not correlation_id:
            raise ValueError("Missing required message property: CorrelationId")
        if not reply_to:
            raise ValueError("Missing required message property: ReplyTo")

        return cls(
            url=url,
            instruction=instruction,
            correlation_id=correlation_id,
            reply_to=reply_to,
        )


def _read_body(msg: ServiceBusMessage) -> dict:
    """Decode a ServiceBusMessage body to a dict regardless of encoding.

    The SDK may return the body as ``bytes``, a generator of ``bytes`` chunks
    (AMQP data sections), or a ``str``.  Using ``str(msg)`` relies on an
    undocumented ``__str__`` implementation, so we read ``msg.body`` directly.
    """
    raw = msg.body
    if isinstance(raw, bytes):
        data: bytes = raw
    elif isinstance(raw, str):
        # str is iterable but must be encoded first, before the generic iter check
        data = raw.encode("utf-8")
    elif hasattr(raw, "__iter__"):
        # AMQP data body: generator / sequence of bytes chunks
        data = b"".join(raw)
    else:
        data = str(raw).encode("utf-8")
    return json.loads(data.decode("utf-8"))


# ---------------------------------------------------------------------------
# Outbound response
# ---------------------------------------------------------------------------

def _build_response_message(
    *,
    correlation_id: str,
    to: str,
    result: str | None = None,
    error: str | None = None,
) -> ServiceBusMessage:
    """Create a Service Bus message for the response topic."""
    result_data = json.loads(result) if result is not None else None
    status = "success" if error is None and result_data is not None and result_data["status"] == "success" else "error"
    payload: dict = {
        "status": status,
        "correlation_id": correlation_id,
    }
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result

    msg = ServiceBusMessage(body=json.dumps(payload))
    msg.correlation_id = correlation_id
    msg.to = to  # Note: Azure Service Bus does not route on the 'to' field, but we include it for sender reference.
    msg.subject = "playwright-task"
    return msg


# ---------------------------------------------------------------------------
# Lock renewal helper
# ---------------------------------------------------------------------------

async def _renew_lock_periodically(
    receiver: ServiceBusReceiver,
    msg: ServiceBusMessage,
    correlation_id: str,
) -> None:
    """Background task: renew the message lock every ``_LOCK_RENEWAL_INTERVAL`` seconds.

    Runs until cancelled by the completion callback.  A failed renewal is logged
    as a warning but does not raise — the message will be redelivered if the lock
    expires, and systemd will restart the service if needed.
    """
    try:
        while True:
            await asyncio.sleep(_LOCK_RENEWAL_INTERVAL)
            try:
                await receiver.renew_message_lock(msg)
                logger.debug("Renewed message lock for CorrelationId=%s", correlation_id)
            except Exception:
                logger.warning(
                    "Failed to renew message lock for CorrelationId=%s — "
                    "task may be redelivered if it exceeds the lock duration",
                    correlation_id,
                    exc_info=True,
                )
    except asyncio.CancelledError:
        pass


# ---------------------------------------------------------------------------
# Messaging client wrapper
# ---------------------------------------------------------------------------

class MessagingClient:
    """Async wrapper around Azure Service Bus receive and send operations."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._credential = DefaultAzureCredential()
        self._client = ServiceBusClient(
            fully_qualified_namespace=settings.servicebus_namespace,
            credential=self._credential,
        )

    async def receive_tasks(self) -> AsyncIterator[tuple[TaskOrder, CompleteCallback]]:
        """Yield ``(TaskOrder, complete_fn)`` pairs from the task subscription.

        ``complete_fn`` is an async callable that the caller **must** await after
        processing (whether the task succeeded or failed).  It cancels the
        lock-renewal background task and completes the Service Bus message so
        it is not redelivered.

        Unparseable messages are dead-lettered automatically and not yielded.
        """
        receiver = self._client.get_subscription_receiver(
            topic_name=self._settings.servicebus_task_topic,
            subscription_name=self._settings.servicebus_task_subscription,
            max_wait_time=30,  # seconds; returns control if no messages arrive
        )
        async with receiver:
            async for msg in receiver:
                try:
                    task = TaskOrder.from_message(msg)
                except Exception:
                    logger.exception("Failed to parse inbound message — dead-lettering")
                    await receiver.dead_letter_message(
                        msg,
                        reason="ParseError",
                        error_description="Could not parse task order",
                    )
                    continue

                # Keep the message lock alive for the duration of processing, which
                # may far exceed the default 60-second lock duration on a Raspberry Pi.
                renewal = asyncio.create_task(
                    _renew_lock_periodically(receiver, msg, task.correlation_id)
                )

                async def _complete(
                    _receiver: ServiceBusReceiver = receiver,
                    _msg: ServiceBusMessage = msg,
                    _renewal: asyncio.Task = renewal,
                ) -> None:
                    _renewal.cancel()
                    try:
                        await _renewal
                    except asyncio.CancelledError:
                        pass
                    await _receiver.complete_message(_msg)

                yield task, _complete

    async def send_result(
        self,
        *,
        correlation_id: str,
        to: str,
        result: str,
    ) -> None:
        """Publish a success response to the response topic."""
        msg = _build_response_message(
            correlation_id=correlation_id,
            to=to,
            result=result,
        )
        async with self._client.get_topic_sender(
            topic_name=self._settings.servicebus_response_topic,
        ) as sender:
            await sender.send_messages(msg)
        logger.info(
            "Sent success response for CorrelationId=%s to topic=%s",
            correlation_id,
            self._settings.servicebus_response_topic,
        )

    async def send_error(
        self,
        *,
        correlation_id: str,
        to: str,
        error: str,
    ) -> None:
        """Publish an error response to the response topic."""
        msg = _build_response_message(
            correlation_id=correlation_id,
            to=to,
            error=error,
        )
        async with self._client.get_topic_sender(
            topic_name=self._settings.servicebus_response_topic,
        ) as sender:
            await sender.send_messages(msg)
        logger.warning(
            "Sent error response for CorrelationId=%s: %s",
            correlation_id,
            error,
        )

    async def close(self) -> None:
        """Shut down the underlying Service Bus client and credential."""
        await self._client.close()
        await self._credential.close()
