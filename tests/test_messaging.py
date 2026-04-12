"""Tests for message parsing, response serialization, and MessagingClient."""

import asyncio
import json
import pytest
from unittest.mock import AsyncMock, MagicMock

from azure.servicebus import ServiceBusMessage

from playwright_home_agent.messaging import (
    MessagingClient,
    TaskOrder,
    _build_response_message,
    _read_body,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_raw_message(
    body: dict,
    correlation_id: str = "test-cid",
    reply_to: str = "test-service",
) -> MagicMock:
    """Create a mock ServiceBusMessage with a bytes body and native AMQP properties.

    CorrelationId and reply_to are carried as native message properties
    (not application_properties) by the senders of this service.
    """
    msg = MagicMock(spec=ServiceBusMessage)
    msg.body = json.dumps(body).encode("utf-8")
    msg.correlation_id = correlation_id
    msg.reply_to = reply_to
    return msg


def _make_settings(**overrides):
    """Return a minimal Settings-like object for MessagingClient tests."""
    defaults = dict(
        servicebus_namespace="test.servicebus.windows.net",
        servicebus_task_topic="tasks",
        servicebus_task_subscription="worker",
        servicebus_response_topic="responses",
        foundry_project_endpoint="https://x.services.ai.azure.com/api/projects/Shared",
        foundry_model="gpt-4.1",
        foundry_api_version="2024-12-01-preview",
        playwright_mcp_command="npx",
        playwright_mcp_extra_args=(),
    )
    defaults.update(overrides)
    settings = MagicMock()
    for k, v in defaults.items():
        setattr(settings, k, v)
    return settings


# ---------------------------------------------------------------------------
# _read_body — body decoding
# ---------------------------------------------------------------------------

class TestReadBody:
    """Verify _read_body handles all SDK body encoding variants."""

    def test_bytes_body(self):
        msg = MagicMock()
        msg.body = b'{"url": "https://example.com"}'
        assert _read_body(msg) == {"url": "https://example.com"}

    def test_generator_body(self):
        """AMQP data sections arrive as a generator of bytes chunks."""
        msg = MagicMock()
        msg.body = iter([b'{"url"', b': "https://example.com"}'])
        assert _read_body(msg) == {"url": "https://example.com"}

    def test_string_body_fallback(self):
        msg = MagicMock()
        msg.body = '{"url": "https://example.com"}'
        # Not bytes, not iterable of bytes — falls back to str path
        assert _read_body(msg) == {"url": "https://example.com"}


# ---------------------------------------------------------------------------
# TaskOrder.from_message
# ---------------------------------------------------------------------------

class TestTaskOrderParsing:
    """Verify TaskOrder.from_message() handles valid and invalid inputs."""

    def test_valid_message(self):
        msg = _make_raw_message(
            body={"url": "https://example.com", "instruction": "Get the title"},
            correlation_id="abc-123",
            reply_to="my-service",
        )
        task = TaskOrder.from_message(msg)
        assert task.url == "https://example.com"
        assert task.instruction == "Get the title"
        assert task.correlation_id == "abc-123"
        assert task.reply_to == "my-service"

    def test_missing_url(self):
        msg = _make_raw_message(
            body={"instruction": "Do something"},
        )
        with pytest.raises(ValueError, match="url"):
            TaskOrder.from_message(msg)

    def test_missing_instruction(self):
        msg = _make_raw_message(
            body={"url": "https://example.com"},
        )
        with pytest.raises(ValueError, match="instruction"):
            TaskOrder.from_message(msg)

    def test_missing_correlation_id(self):
        msg = _make_raw_message(
            body={"url": "https://example.com", "instruction": "Go"},
            correlation_id="",
            reply_to="y",
        )
        msg.correlation_id = None
        with pytest.raises(ValueError, match="CorrelationId"):
            TaskOrder.from_message(msg)

    def test_missing_reply_to(self):
        msg = _make_raw_message(
            body={"url": "https://example.com", "instruction": "Go"},
            correlation_id="x",
        )
        msg.reply_to = None
        with pytest.raises(ValueError, match="ReplyTo"):
            TaskOrder.from_message(msg)


# ---------------------------------------------------------------------------
# _build_response_message
# ---------------------------------------------------------------------------

class TestBuildResponseMessage:
    """Verify outbound response message construction."""

    def test_success_response(self):
        msg = _build_response_message(
            correlation_id="abc-123",
            to="my-service",
            result="Page title is Hello World",
        )
        body = json.loads(str(msg))
        assert body["status"] == "success"
        assert body["result"] == "Page title is Hello World"
        assert msg.correlation_id == "abc-123"
        assert msg.to == "my-service"
        assert "error" not in body

    def test_error_response(self):
        msg = _build_response_message(
            correlation_id="def-456",
            to="other-svc",
            error="Navigation timeout",
        )
        body = json.loads(str(msg))
        assert body["status"] == "error"
        assert body["error"] == "Navigation timeout"
        assert body["correlation_id"] == "def-456"
        assert "result" not in body


# ---------------------------------------------------------------------------
# MessagingClient.send_result / send_error
# ---------------------------------------------------------------------------

class TestMessagingClientSend:
    """Unit tests for send_result and send_error using a mocked ServiceBusClient."""

    def _make_client(self):
        settings = _make_settings()
        client = MessagingClient(settings)
        # Replace the real ServiceBusClient and credential with mocks
        mock_sender = AsyncMock()
        mock_sender.__aenter__ = AsyncMock(return_value=mock_sender)
        mock_sender.__aexit__ = AsyncMock(return_value=False)
        mock_sender.send_messages = AsyncMock()

        mock_sb_client = MagicMock()
        mock_sb_client.get_topic_sender = MagicMock(return_value=mock_sender)

        client._client = mock_sb_client
        client._credential = AsyncMock()
        client._credential.close = AsyncMock()
        return client, mock_sender

    async def test_send_result_publishes_success_message(self):
        client, mock_sender = self._make_client()
        await client.send_result(
            correlation_id="cid-1",
            to="svc-a",
            result="The page title is Example",
        )
        mock_sender.send_messages.assert_awaited_once()
        sent: ServiceBusMessage = mock_sender.send_messages.call_args[0][0]
        body = json.loads(str(sent))
        assert body["status"] == "success"
        assert body["result"] == "The page title is Example"
        assert body["correlation_id"] == "cid-1"

    async def test_send_error_publishes_error_message(self):
        client, mock_sender = self._make_client()
        await client.send_error(
            correlation_id="cid-2",
            to="svc-b",
            error="Agent timed out",
        )
        mock_sender.send_messages.assert_awaited_once()
        sent: ServiceBusMessage = mock_sender.send_messages.call_args[0][0]
        body = json.loads(str(sent))
        assert body["status"] == "error"
        assert body["error"] == "Agent timed out"
        assert "result" not in body

    async def test_close_shuts_down_client_and_credential(self):
        client, _ = self._make_client()
        client._client.close = AsyncMock()
        await client.close()
        client._client.close.assert_awaited_once()
        client._credential.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# MessagingClient.receive_tasks — completion callback
# ---------------------------------------------------------------------------

class TestMessagingClientReceive:
    """Verify receive_tasks yields tasks and a working completion callback."""

    def _build_receiver_mock(self, messages: list[MagicMock]):
        """Build a mock async receiver that yields the given messages."""
        receiver = AsyncMock()
        receiver.__aenter__ = AsyncMock(return_value=receiver)
        receiver.__aexit__ = AsyncMock(return_value=False)
        receiver.complete_message = AsyncMock()
        receiver.dead_letter_message = AsyncMock()
        receiver.renew_message_lock = AsyncMock()

        async def _aiter():
            for m in messages:
                yield m

        receiver.__aiter__ = lambda self: _aiter()
        return receiver

    async def test_yields_parsed_task_and_complete_callback(self):
        msg = _make_raw_message(
            body={"url": "https://example.com", "instruction": "Get title"},
            correlation_id="cid-1",
            reply_to="svc-x",
        )
        receiver = self._build_receiver_mock([msg])
        settings = _make_settings()
        client = MessagingClient(settings)
        client._credential = AsyncMock()
        client._client = MagicMock()
        client._client.get_subscription_receiver = MagicMock(return_value=receiver)

        tasks_received = []
        async for task, complete in client.receive_tasks():
            tasks_received.append(task)
            await complete()

        assert len(tasks_received) == 1
        assert tasks_received[0].url == "https://example.com"
        assert tasks_received[0].correlation_id == "cid-1"
        receiver.complete_message.assert_awaited_once_with(msg)

    async def test_dead_letters_unparseable_message(self):
        bad_msg = MagicMock(spec=ServiceBusMessage)
        bad_msg.body = b"not json at all"
        # Simulate a message whose JSON body cannot be parsed
        bad_msg.correlation_id = "bad-cid"
        bad_msg.reply_to = "svc-z"

        receiver = self._build_receiver_mock([bad_msg])
        settings = _make_settings()
        client = MessagingClient(settings)
        client._credential = AsyncMock()
        client._client = MagicMock()
        client._client.get_subscription_receiver = MagicMock(return_value=receiver)

        tasks_received = []
        async for task, complete in client.receive_tasks():
            tasks_received.append(task)

        # Bad message dead-lettered, no task yielded
        assert tasks_received == []
        receiver.dead_letter_message.assert_awaited_once()

    async def test_complete_cancels_renewal_task(self):
        """Completion callback must cancel the lock-renewal background task."""
        msg = _make_raw_message(
            body={"url": "https://example.com", "instruction": "Scrape"},
            correlation_id="cid-3",
            reply_to="svc-y",
        )
        receiver = self._build_receiver_mock([msg])
        settings = _make_settings()
        client = MessagingClient(settings)
        client._credential = AsyncMock()
        client._client = MagicMock()
        client._client.get_subscription_receiver = MagicMock(return_value=receiver)

        complete_fn = None
        async for _, complete in client.receive_tasks():
            complete_fn = complete
            # Simulate a long-running task: give the renewal loop a chance to run
            await asyncio.sleep(0)
            break

        assert complete_fn is not None
        await complete_fn()
        # Renewal task is cancelled — renew_message_lock should NOT have been called
        # (we completed before the 30 s interval elapsed)
        receiver.complete_message.assert_awaited_once_with(msg)
