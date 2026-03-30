"""
main.py — entry point for the Polymarket Copy-Trading Bot.

Main loop:
  1. Fetch new trades made by the target trader.
  2. Scale each trade proportionally to the bot's budget.
  3. Execute the scaled trade if the bot has sufficient balance.
  4. Update portfolio state.
  5. Sleep for POLL_INTERVAL_SECONDS and repeat.

Graceful shutdown is handled on SIGINT (Ctrl-C) and SIGTERM.
"""

from __future__ import annotations

import signal
import sys
import time
from typing import Optional

import config
from executor import TradeExecutor
from logger_setup import setup_logger
from portfolio import PortfolioManager
from scaler import TradeScaler
from tracker import TraderTracker

logger = setup_logger()

_SHUTDOWN_REQUESTED: bool = False


def _handle_signal(signum: int, _frame: object) -> None:
    global _SHUTDOWN_REQUESTED
    logger.info("Received signal %d — initiating graceful shutdown…", signum)
    _SHUTDOWN_REQUESTED = True


def main() -> None:
    global _SHUTDOWN_REQUESTED

    # Register signal handlers for graceful shutdown
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("=" * 60)
    logger.info("Polymarket Copy-Trading Bot starting")
    logger.info("Target trader : %s", config.TARGET_TRADER_ADDRESS)
    logger.info("My budget     : $%.2f", config.MY_BUDGET)
    logger.info("Poll interval : %ds", config.POLL_INTERVAL_SECONDS)
    logger.info("=" * 60)

    # Initialise components
    tracker = TraderTracker()
    scaler = TradeScaler()
    portfolio = PortfolioManager()

    executor: Optional[TradeExecutor] = None
    try:
        executor = TradeExecutor()
        executor.ensure_approvals()
    except ValueError as exc:
        logger.error("Executor init failed: %s", exc)
        logger.warning(
            "Running in observation-only mode — trades will NOT be executed."
        )

    # Sync actual balance from chain (if executor is available)
    if executor is not None:
        on_chain_balance = executor.fetch_usdc_balance()
        if on_chain_balance is not None:
            portfolio.set_balance(on_chain_balance)
            logger.info("On-chain USDC balance: $%.2f", on_chain_balance)
        else:
            logger.info("Using configured budget: $%.2f", portfolio.balance)

    iteration = 0

    while not _SHUTDOWN_REQUESTED:
        iteration += 1
        logger.info("─── Poll #%d (balance=$%.2f) ───", iteration, portfolio.balance)

        try:
            new_trades = tracker.get_new_trades()
        except Exception as exc:
            logger.error("Error fetching trades: %s", exc)
            new_trades = []

        if not new_trades:
            logger.debug("No new trades found")
        else:
            for trade in new_trades:
                if _SHUTDOWN_REQUESTED:
                    break

                # Scale the trade
                scaled_trade = scaler.scale(trade, portfolio.balance)

                if scaled_trade["amount"] <= 0:
                    logger.warning("Scaled amount is 0 — skipping trade %s", trade["id"])
                    continue

                # Check affordability
                if not portfolio.has_sufficient_balance(scaled_trade):
                    logger.warning(
                        "Insufficient balance ($%.2f) for trade %s ($%.2f) — skipping",
                        portfolio.balance,
                        trade["id"],
                        scaled_trade["amount"],
                    )
                    continue

                # Execute the trade
                if executor is not None:
                    try:
                        executor.execute_trade(
                            market_id=scaled_trade["market_id"],
                            token_id=scaled_trade.get("token_id", ""),
                            side=scaled_trade["side"],
                            amount=scaled_trade["amount"],
                            price=float(scaled_trade.get("price", 0.5)),
                        )
                        portfolio.update(scaled_trade)
                    except RuntimeError as exc:
                        logger.error(
                            "Failed to execute trade %s: %s", trade["id"], exc
                        )
                else:
                    # Observation mode — just log
                    logger.info(
                        "[OBS] Would execute: %s %s %s $%.2f @ %.4f",
                        scaled_trade.get("side"),
                        scaled_trade.get("outcome"),
                        scaled_trade.get("market_id", "?")[:16],
                        scaled_trade["amount"],
                        float(scaled_trade.get("price", 0.5)),
                    )

        # Periodically re-sync balance from chain
        if executor is not None and iteration % 10 == 0:
            refreshed = executor.fetch_usdc_balance()
            if refreshed is not None:
                portfolio.set_balance(refreshed)

        # Log portfolio summary every 20 iterations
        if iteration % 20 == 0:
            logger.info("Portfolio summary:\n%s", portfolio.summary())

        # Wait for the next poll
        for _ in range(config.POLL_INTERVAL_SECONDS):
            if _SHUTDOWN_REQUESTED:
                break
            time.sleep(1)

    logger.info("Bot stopped cleanly after %d poll iterations", iteration)
    logger.info("Final portfolio:\n%s", portfolio.summary())
    sys.exit(0)


if __name__ == "__main__":
    main()
