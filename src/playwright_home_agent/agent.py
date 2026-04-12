"""MAF agent setup with Playwright MCP tool."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_framework import Agent, MCPStdioTool
from agent_framework.foundry import FoundryChatClient
from azure.identity.aio import AzureCliCredential, ChainedTokenCredential, EnvironmentCredential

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
  2. After navigation, use Playwright's waitForLoadState or waitForSelector to
     confirm the page is ready before extracting content. Only fall back to a
     timed wait if the page gives no other signal that it has finished loading.
  3. Be concise — return only the requested information.
  4. If the page requires interaction (clicking, scrolling, filling forms),
     use the appropriate Playwright tools.
  5. If the task cannot be completed (page blocked, element not found, etc.),
     explain clearly what went wrong.
  6. When the result is structured data, prefer returning JSON or a markdown
     table. For free-form answers, use plain text.
  7. If results are not found and a search feature is available, try searching
     for relevant keywords on the page before giving up.
  8. If the instruction is ambiguous, make a reasonable guess based on the URL
     and any page content you can access, but note the ambiguity in your response."""


class PlaywrightAgent:
    """Manages the MAF agent and its Playwright MCP tool lifecycle (subprocess pattern)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        # Use async credential so token acquisition never blocks the event loop.
        self._credential = ChainedTokenCredential(
            EnvironmentCredential(),
            AzureCliCredential(),
        )
        self._agent: Agent | None = None
        self._mcp_tool: MCPStdioTool | None = None

    async def __aenter__(self) -> PlaywrightAgent:
        mcp_args = [
            "@playwright/mcp",
            "--isolated",
            "--headless",
            *self._settings.playwright_mcp_extra_args,
        ]
        self._mcp_tool = MCPStdioTool(
            name="playwright",
            command=self._settings.playwright_mcp_command,
            args=mcp_args,
            description=(
                "Headless web browser controlled via Playwright "
                "to be used for web reading/scraping tasks."
            ),
            load_prompts=False,
        )
        await self._mcp_tool.__aenter__()
        try:
            client = FoundryChatClient(credential=self._credential)
            self._agent = Agent(
                client=client,
                name="PlaywrightAgent",
                instructions=SYSTEM_PROMPT,
            )
            await self._agent.__aenter__()
        except BaseException as exc:
            # Ensure the MCP subprocess is cleaned up if Agent startup fails.
            await self._mcp_tool.__aexit__(type(exc), exc, exc.__traceback__)
            self._mcp_tool = None
            raise
        logger.info("Playwright agent ready")
        return self

    async def __aexit__(self, exc_type: type | None, exc: BaseException | None, tb: object) -> None:
        if self._agent is not None:
            await self._agent.__aexit__(exc_type, exc, tb)
            self._agent = None
        if self._mcp_tool is not None:
            await self._mcp_tool.__aexit__(exc_type, exc, tb)
            self._mcp_tool = None
        await self._credential.close()
        self._credential = None
        logger.info("Playwright agent stopped")

    async def run_task(self, url: str, instruction: str) -> str:
        """Execute a single web-scraping task and return the result as text."""
        if self._agent is None or self._mcp_tool is None:
            raise RuntimeError("Agent not started — use 'async with' context")
        user_message = f"Navigate to {url} and then: {instruction}"
        logger.info("Running task: %s", user_message[:120])
        result = await self._agent.run(user_message, tools=self._mcp_tool)
        text = result.text
        logger.debug("Agent result text: %s", text[:500] if text else "(empty)")
        return text
