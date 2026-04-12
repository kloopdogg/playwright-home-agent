"""Tests for the config module."""

import os
import pytest
from playwright_home_agent.config import Settings


class TestSettingsFromEnv:
    """Verify Settings.from_env() validation and defaults."""

    REQUIRED_VARS = {
        "FOUNDRY_PROJECT_ENDPOINT": "https://test.services.ai.azure.com/api/projects/Shared",
        "FOUNDRY_MODEL": "gpt-4.1",
        "SERVICEBUS_NAMESPACE": "test.servicebus.windows.net",
        "SERVICEBUS_TASK_TOPIC": "tasks",
        "SERVICEBUS_TASK_SUBSCRIPTION": "worker",
        "SERVICEBUS_RESPONSE_TOPIC": "responses",
    }

    def _set_env(self, monkeypatch, overrides=None):
        env = {**self.REQUIRED_VARS, **(overrides or {})}
        for k, v in env.items():
            monkeypatch.setenv(k, v)

    def test_loads_all_required(self, monkeypatch):
        self._set_env(monkeypatch)
        s = Settings.from_env()
        assert s.foundry_project_endpoint == "https://test.services.ai.azure.com/api/projects/Shared"
        assert s.foundry_model == "gpt-4.1"
        assert s.servicebus_task_topic == "tasks"

    def test_defaults_api_version(self, monkeypatch):
        self._set_env(monkeypatch)
        s = Settings.from_env()
        assert s.foundry_api_version == "2024-12-01-preview"

    def test_custom_api_version(self, monkeypatch):
        self._set_env(monkeypatch, {"FOUNDRY_API_VERSION": "2025-01-01"})
        s = Settings.from_env()
        assert s.foundry_api_version == "2025-01-01"

    def test_defaults_playwright_command(self, monkeypatch):
        self._set_env(monkeypatch)
        s = Settings.from_env()
        assert s.playwright_mcp_command == "npx"
        # Extra args defaults to an empty tuple (immutable, frozen dataclass)
        assert s.playwright_mcp_extra_args == ()

    def test_custom_playwright_args(self, monkeypatch):
        self._set_env(monkeypatch, {"PLAYWRIGHT_MCP_EXTRA_ARGS": "--browser chromium --timeout 30000"})
        s = Settings.from_env()
        assert s.playwright_mcp_extra_args == ("--browser", "chromium", "--timeout", "30000")

    def test_custom_playwright_args_quoted_path(self, monkeypatch):
        """shlex.split must keep quoted paths with spaces as a single argument."""
        self._set_env(monkeypatch, {"PLAYWRIGHT_MCP_EXTRA_ARGS": '--executable-path "/usr/bin/chromium browser"'})
        s = Settings.from_env()
        assert s.playwright_mcp_extra_args == ("--executable-path", "/usr/bin/chromium browser")

    def test_missing_single_var(self, monkeypatch):
        self._set_env(monkeypatch)
        monkeypatch.delenv("FOUNDRY_PROJECT_ENDPOINT")
        with pytest.raises(EnvironmentError, match="FOUNDRY_PROJECT_ENDPOINT"):
            Settings.from_env()

    def test_missing_multiple_vars(self, monkeypatch):
        # Set nothing — all required vars missing
        for k in self.REQUIRED_VARS:
            monkeypatch.delenv(k, raising=False)
        with pytest.raises(EnvironmentError) as exc_info:
            Settings.from_env()
        msg = str(exc_info.value)
        assert "FOUNDRY_PROJECT_ENDPOINT" in msg
        assert "SERVICEBUS_NAMESPACE" in msg
