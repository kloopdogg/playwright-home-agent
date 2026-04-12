"""Entry point — async service loop that ties messaging and the agent together."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from pathlib import Path

from dotenv import load_dotenv

from .agent import PlaywrightAgent
from .config import Settings
from .messaging import MessagingClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _configure_logging() -> None:
    """Set up structured-ish logging to stdout (for systemd/journald)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    # Quiet noisy Azure SDK loggers
    logging.getLogger("azure").setLevel(logging.WARNING)
    logging.getLogger("uamqp").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

async def _run(settings: Settings) -> None:
    """Core service loop: receive → agent → respond."""
    messaging = MessagingClient(settings)
    # Graceful shutdown flag
    shutting_down = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, shutting_down.set)

    try:
        async with PlaywrightAgent(settings) as agent:
            logger.info(
                "Listening on topic=%s subscription=%s …",
                settings.servicebus_task_topic,
                settings.servicebus_task_subscription,
            )

            while not shutting_down.is_set():
                try:
                    async for task, complete in messaging.receive_tasks():
                        if shutting_down.is_set():
                            # Cancel the lock-renewal task and leave the message
                            # unacknowledged so the broker redelivers it after restart.
                            await complete()
                            break

                        logger.info(
                            "Received task CorrelationId=%s from ReplyTo=%s — url=%s",
                            task.correlation_id,
                            task.reply_to,
                            task.url,
                        )

                        try:
                            result = await agent.run_task(
                                url=task.url,
                                instruction=task.instruction,
                            )
                            await messaging.send_result(
                                correlation_id=task.correlation_id,
                                to=task.reply_to,
                                result=result,
                            )
                        except Exception:
                            logger.exception(
                                "Agent failed for CorrelationId=%s",
                                task.correlation_id,
                            )
                            await messaging.send_error(
                                correlation_id=task.correlation_id,
                                to=task.reply_to,
                                error="Agent execution failed — see service logs for details",
                            )
                        finally:
                            # Always complete the message (success or error) so it is
                            # not redelivered.  The completion callback also cancels the
                            # lock-renewal background task started in receive_tasks().
                            await complete()

                except Exception:
                    # Service Bus connectivity issue — log and retry after a pause.
                    # If the problem persists, systemd will restart us.
                    logger.exception("Error in receive loop — retrying in 10s")
                    await asyncio.sleep(10)

    finally:
        logger.info("Shutting down…")
        await messaging.close()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Load config and run the async loop."""
    # Explicitly target the .env at the project root (three levels above this
    # file: src/playwright_home_agent/main.py → project root).
    # This prevents load_dotenv() from walking up the directory tree and
    # accidentally loading a .env from a parent directory.
    _env_path = Path(__file__).resolve().parents[2] / ".env"
    load_dotenv(dotenv_path=_env_path, override=True)
    _configure_logging()

    try:
        settings = Settings.from_env()
    except EnvironmentError as exc:
        logger.error("Configuration error: %s", exc)
        sys.exit(1)

    asyncio.run(_run(settings))


if __name__ == "__main__":
    main()
