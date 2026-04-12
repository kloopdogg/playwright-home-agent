"""MAF agent setup with Playwright MCP tool."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import os
import asyncio
from agent_framework import Agent, MCPStdioTool
from agent_framework.foundry import FoundryChatClient
from azure.identity import EnvironmentCredential, AzureCliCredential, ChainedTokenCredential
from dotenv import load_dotenv

if TYPE_CHECKING:
    from .config import Settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are a web reading/scraping assistant. You have access to a headless web browser
via the Playwright MCP tools.

When you receive a task you will be given:
  - A starting URL to navigate to.
  - A natural-language instruction describing what information to extract or
    what action to perform on the page.

Guidelines:
  1. Navigate to the URL first, then carry out the instruction.
  2. Always wait for 15 seconds for pages to load, assuming nearly all will be SPA apps.
  3. Be concise — return only the requested information.
  4. If the page requires interaction (clicking, scrolling, filling forms),
     use the appropriate Playwright tools.
  5. If the task cannot be completed (page blocked, element not found, etc.),
     explain clearly what went wrong.
  6. When the result is structured data, prefer returning JSON or a markdown
     table. For free-form answers, use plain text.
  7. If results are not found and a search feature is available, try searching for relevant keywords on the page to find the information before giving up.
  8. If the instruction is ambiguous, make a reasonable guess based on the URL and any page content you can access, but note the ambiguity in your response."""


# PlaywrightAgent using MCPStdioTool subprocess pattern (latest context style)
class PlaywrightAgent:
    """Manages the MAF agent and its Playwright MCP tool lifecycle (subprocess pattern)."""

    def __init__(self, settings: 'Settings') -> None:
        self._settings = settings
        load_dotenv()
        self._credential = ChainedTokenCredential(
            EnvironmentCredential(),
            AzureCliCredential(),
        )
        self._agent = None
        self._mcp_tool = None

    async def __aenter__(self):
        mcp_args = [
            "-y",
            "@playwright/mcp",
            "--isolated",
            "--headless",
            *self._settings.playwright_mcp_extra_args,
        ]
        self._mcp_tool = MCPStdioTool(
            name="playwright",
            command=self._settings.playwright_mcp_command,
            args=mcp_args,
            description="Headless web browser controlled via Playwright to be used for web reading/scraping tasks.",
            load_prompts=False,
        )
        self._mcp_tool_cm = self._mcp_tool.__aenter__()
        await self._mcp_tool_cm

        client = FoundryChatClient(credential=self._credential)

        self._agent = Agent(
            client=client,
            name="PlaywrightAgent",
            instructions=SYSTEM_PROMPT,
        )
        self._agent_cm = self._agent.__aenter__()
        await self._agent_cm
        logger.info("Playwright agent ready (subprocess)")
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._agent is not None:
            await self._agent.__aexit__(exc_type, exc, tb)
            self._agent = None
        if self._mcp_tool is not None:
            await self._mcp_tool.__aexit__(exc_type, exc, tb)
            self._mcp_tool = None
        self._credential = None
        logger.info("Playwright agent stopped (subprocess)")

    async def run_task(self, url: str, instruction: str) -> str:
        """Execute a single web-scraping task and return the result string."""
        if self._agent is None or self._mcp_tool is None:
            raise RuntimeError("Agent not started — use 'async with' context")
        user_message = f"Navigate to {url} and then: {instruction}"
        logger.info("Running task: %s", user_message[:120])
        result = await self._agent.run(user_message, tools=self._mcp_tool)
        # Try to log the most useful fields of the result
        try:
            logger.info("Agent result text: %s", getattr(result, "text", None))
            logger.info("Agent result raw: %s", getattr(result, "raw", None))
            logger.info("Agent result as dict: %r", result.to_dict() if hasattr(result, "to_dict") else vars(result))
        except Exception as e:
            logger.warning("Could not log full agent result details: %r", e)
        return str(result)
