"""MAF agent setup with Playwright MCP tool."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from agent_framework import Agent, MCPStdioTool, SkillsProvider
from agent_framework.foundry import FoundryChatClient
from azure.identity.aio import AzureCliCredential, ChainedTokenCredential, EnvironmentCredential

if TYPE_CHECKING:
    from .config import Settings

_SKILLS_DIR = Path(__file__).parent / "skills"

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are a web scraping assistant with access to a headless browser via Playwright MCP tools.
You receive a URL and a plain-language instruction.
Use the spa-screen-scraping skill for every task.
"""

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
            "--user-agent",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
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
            allowed_tools=["browser_wait_for_load_state", "browser_navigate", "browser_snapshot", "browser_click", "browser_fill", "browser_evaluate"],
        )
        await self._mcp_tool.__aenter__()
        try:
            client = FoundryChatClient(credential=self._credential)
            skills_provider = SkillsProvider(skill_paths=_SKILLS_DIR)
            self._agent = Agent(
                client=client,
                name="PlaywrightAgent",
                instructions=SYSTEM_PROMPT,
                context_providers=[skills_provider],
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
