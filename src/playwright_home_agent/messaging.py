"""Azure Service Bus receive / send helpers."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import AsyncIterator

from azure.identity.aio import DefaultAzureCredential
from azure.servicebus import ServiceBusMessage
from azure.servicebus.aio import ServiceBusClient

from .config import Settings

logger = logging.getLogger(__name__)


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
        body = json.loads(str(msg))
        url = body.get("url")
        instruction = body.get("instruction")
        if not url or not instruction:
            raise ValueError(
                f"Message body must contain 'url' and 'instruction'. Got keys: {list(body.keys())}"
            )

        # Use application_properties for correlation_id and reply_to (SenderId)
        props = getattr(msg, "application_properties", {}) or {}
        correlation_id = _prop(props, "CorrelationId")
        reply_to = _prop(props, "SenderId")
        if not correlation_id:
            raise ValueError("Missing required application property: CorrelationId")
        if not reply_to:
            raise ValueError("Missing required application property: ReplyTo or SenderId")

        return cls(
            url=url,
            instruction=instruction,
            correlation_id=correlation_id,
            reply_to=reply_to,
        )


def _prop(props: dict, key: str) -> str:
    """Look up an application property by name, handling bytes keys."""
    # The SDK may return keys as bytes or str depending on the AMQP encoding
    for k, v in props.items():
        k_str = k.decode("utf-8") if isinstance(k, bytes) else str(k)
        if k_str == key:
            return v.decode("utf-8") if isinstance(v, bytes) else str(v)
    return ""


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
    status = "success" if error is None else "error"
    payload: dict = {
        "status": status,
        "correlation_id": correlation_id,
    }
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result

    msg = ServiceBusMessage(body=json.dumps(payload))
    msg.to = to
    msg.correlation_id = correlation_id
    msg.subject = "playwright-task"
    # Set application_properties for test compatibility
    msg.application_properties = {
        "CorrelationId": correlation_id,
        "SenderId": to,
    }
    return msg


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

    async def receive_tasks(self) -> AsyncIterator[tuple[TaskOrder, ServiceBusMessage]]:
        """Yield ``(TaskOrder, raw_message)`` pairs from the task subscription.

        The caller is responsible for completing or abandoning the raw message
        after processing.
        """
        receiver = self._client.get_subscription_receiver(
            topic_name=self._settings.servicebus_task_topic,
            subscription_name=self._settings.servicebus_task_subscription,
            max_wait_time=30,  # seconds; returns control if no messages
        )
        async with receiver:
            async for msg in receiver:
                try:
                    task = TaskOrder.from_message(msg)
                except Exception:
                    logger.exception("Failed to parse inbound message — dead-lettering")
                    await receiver.dead_letter_message(
                        msg, reason="ParseError", error_description="Could not parse task order"
                    )
                    continue
                yield task, msg

                # Note: the caller (main loop) is responsible for calling
                # receiver.complete_message(msg) after successful processing.
                # We expose the receiver via send_result / send_error helpers
                # that also complete the message for convenience.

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
        sender = self._client.get_topic_sender(
            topic_name=self._settings.servicebus_response_topic,
        )
        async with sender:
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
        sender = self._client.get_topic_sender(
            topic_name=self._settings.servicebus_response_topic,
        )
        async with sender:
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
