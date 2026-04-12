"""Tests for message parsing and response serialization."""

import json
import pytest
from unittest.mock import MagicMock

from azure.servicebus import ServiceBusMessage

from playwright_home_agent.messaging import TaskOrder, _build_response_message


class TestTaskOrderParsing:
    """Verify TaskOrder.from_message() handles valid and invalid inputs."""

    def _make_message(self, body: dict, app_props: dict | None = None) -> MagicMock:
        """Create a mock ServiceBusMessage."""
        msg = MagicMock(spec=ServiceBusMessage)
        msg.__str__ = lambda _self: json.dumps(body)
        msg.application_properties = app_props or {}
        return msg

    def test_valid_message(self):
        msg = self._make_message(
            body={"url": "https://example.com", "instruction": "Get the title"},
            app_props={"CorrelationId": "abc-123", "SenderId": "my-service"},
        )
        task = TaskOrder.from_message(msg)
        assert task.url == "https://example.com"
        assert task.instruction == "Get the title"
        assert task.correlation_id == "abc-123"
        assert task.reply_to == "my-service"

    def test_valid_message_bytes_keys(self):
        """Service Bus SDK sometimes delivers app property keys as bytes."""
        msg = self._make_message(
            body={"url": "https://example.com", "instruction": "Do stuff"},
            app_props={b"CorrelationId": b"id-1", b"SenderId": b"svc-a"},
        )
        task = TaskOrder.from_message(msg)
        assert task.correlation_id == "id-1"
        assert task.reply_to == "svc-a"

    def test_missing_url(self):
        msg = self._make_message(
            body={"instruction": "Do something"},
            app_props={"CorrelationId": "x", "SenderId": "y"},
        )
        with pytest.raises(ValueError, match="url"):
            TaskOrder.from_message(msg)

    def test_missing_instruction(self):
        msg = self._make_message(
            body={"url": "https://example.com"},
            app_props={"CorrelationId": "x", "SenderId": "y"},
        )
        with pytest.raises(ValueError, match="instruction"):
            TaskOrder.from_message(msg)

    def test_missing_correlation_id(self):
        msg = self._make_message(
            body={"url": "https://example.com", "instruction": "Go"},
            app_props={"SenderId": "y"},
        )
        with pytest.raises(ValueError, match="CorrelationId"):
            TaskOrder.from_message(msg)

    def test_missing_reply_to(self):
        msg = self._make_message(
            body={"url": "https://example.com", "instruction": "Go"},
            app_props={"CorrelationId": "x"},
        )
        with pytest.raises(ValueError, match="ReplyTo"):
            TaskOrder.from_message(msg)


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
        assert body["correlation_id"] == "abc-123"
        assert "error" not in body

        props = msg.application_properties
        assert props["CorrelationId"] == "abc-123"
        assert props["SenderId"] == "my-service"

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
