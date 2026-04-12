"""Centralized configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Application settings — all values come from environment variables.

    Call ``Settings.from_env()`` at startup.  Missing required variables
    raise immediately so problems surface before any I/O begins.
    """
    
    # Foundry
    foundry_project_endpoint: str
    foundry_model: str
    foundry_api_version: str

    # Azure OpenAI
    # azure_openai_endpoint: str
    # azure_openai_deployment: str
    # azure_openai_api_version: str

    # Azure Service Bus
    servicebus_namespace: str
    servicebus_task_topic: str
    servicebus_task_subscription: str
    servicebus_response_topic: str

    # Playwright MCP
    playwright_mcp_command: str
    playwright_mcp_extra_args: list[str]

    @classmethod
    def from_env(cls) -> Settings:
        """Build ``Settings`` from the current process environment.

        Raises ``EnvironmentError`` with a summary of every missing variable
        so the operator can fix them all in one pass.
        """

        def _require(name: str) -> str:
            value = os.environ.get(name, "").strip()
            if not value:
                missing.append(name)
                return ""
            return value

        missing: list[str] = []

        foundry_project_endpoint = _require("FOUNDRY_PROJECT_ENDPOINT")
        foundry_model = _require("FOUNDRY_MODEL")
        foundry_api_version = os.environ.get("FOUNDRY_API_VERSION", "2024-12-01-preview").strip()
        # azure_openai_endpoint = _require("AZURE_OPENAI_ENDPOINT")
        # azure_openai_deployment = _require("AZURE_OPENAI_DEPLOYMENT")
        # azure_openai_api_version = os.environ.get(
        #     "AZURE_OPENAI_API_VERSION", "2024-12-01-preview"
        # )

        servicebus_namespace = _require("SERVICEBUS_NAMESPACE")
        servicebus_task_topic = _require("SERVICEBUS_TASK_TOPIC")
        servicebus_task_subscription = _require("SERVICEBUS_TASK_SUBSCRIPTION")
        servicebus_response_topic = _require("SERVICEBUS_RESPONSE_TOPIC")

        playwright_mcp_command = os.environ.get("PLAYWRIGHT_MCP_COMMAND", "npx").strip()
        raw_extra = os.environ.get("PLAYWRIGHT_MCP_EXTRA_ARGS", "").strip()
        playwright_mcp_extra_args = raw_extra.split() if raw_extra else []

        if missing:
            joined = ", ".join(missing)
            raise EnvironmentError(
                f"Missing required environment variable(s): {joined}"
            )

        return cls(
            foundry_project_endpoint=foundry_project_endpoint,
            foundry_model=foundry_model,
            foundry_api_version=foundry_api_version,
            servicebus_namespace=servicebus_namespace,
            servicebus_task_topic=servicebus_task_topic,
            servicebus_task_subscription=servicebus_task_subscription,
            servicebus_response_topic=servicebus_response_topic,
            playwright_mcp_command=playwright_mcp_command,
            playwright_mcp_extra_args=playwright_mcp_extra_args,
        )
