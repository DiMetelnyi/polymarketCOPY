"""
TradeScaler — proportionally scales the target trader's trade amounts
to fit within the bot's budget.

Scaling strategy
----------------
1. Estimate the trader's portfolio size using a rolling window of recent
   trades.  If the Gamma/CLOB APIs expose the trader's position value,
   that is used directly; otherwise a configurable fallback value is used.
2. Compute the scale ratio:
       scale_ratio = my_current_balance / trader_estimated_portfolio
3. Scale the trade amount:
       my_amount = trader_amount * scale_ratio
4. Enforce a minimum order of MIN_ORDER_AMOUNT ($0.50).
5. Apply an adaptive cap so that no single trade uses more than
   MAX_SINGLE_TRADE_FRACTION (default 20 %) of the remaining balance.
"""

from __future__ import annotations

import os

import config
from logger_setup import setup_logger

logger = setup_logger()

# Maximum fraction of remaining balance to use in a single trade (safety cap)
MAX_SINGLE_TRADE_FRACTION: float = 0.20

# Fallback estimate of the target trader's portfolio (USD) when it cannot
# be fetched from the API.  Adjust this if you have better information.
DEFAULT_TRADER_PORTFOLIO_ESTIMATE: float = float(
    os.getenv("TRADER_PORTFOLIO_ESTIMATE", "500000")
)


class TradeScaler:
    """Scales trade amounts proportionally to the bot's remaining balance."""

    def __init__(self, trader_portfolio_size: float | None = None) -> None:
        """
        Args:
            trader_portfolio_size: Estimated total portfolio of the trader in
                USD.  When *None* the default estimate is used.
        """
        self._trader_portfolio: float = (
            trader_portfolio_size
            if trader_portfolio_size is not None
            else DEFAULT_TRADER_PORTFOLIO_ESTIMATE
        )

    # ── Portfolio estimate ─────────────────────────────────────────────────

    def update_trader_portfolio(self, estimated_size: float) -> None:
        """Refresh the estimated trader portfolio size."""
        if estimated_size > 0:
            self._trader_portfolio = estimated_size
            logger.debug(
                "Updated trader portfolio estimate to $%.2f", estimated_size
            )

    # ── Core scaling logic ─────────────────────────────────────────────────

    def scale(self, trade: dict, current_balance: float) -> dict:
        """
        Return a copy of *trade* with the amount scaled to the bot's budget.

        Args:
            trade:            A trade dict as returned by TraderTracker.
            current_balance:  The bot's current USDC balance.

        Returns:
            A new trade dict with the ``amount`` field adjusted.
        """
        trader_amount: float = float(trade.get("amount", 0))

        if trader_amount <= 0 or self._trader_portfolio <= 0:
            logger.warning("Invalid trade amount or trader portfolio size — skipping")
            return {**trade, "amount": 0.0}

        # Base scale ratio
        scale_ratio: float = current_balance / self._trader_portfolio
        my_amount: float = trader_amount * scale_ratio

        logger.debug(
            "Scaling: trader_amount=$%.4f  scale_ratio=%.6f  raw_my_amount=$%.4f",
            trader_amount,
            scale_ratio,
            my_amount,
        )

        # Enforce minimum order amount
        if my_amount < config.MIN_ORDER_AMOUNT:
            my_amount = config.MIN_ORDER_AMOUNT
            logger.debug(
                "Amount below minimum — using MIN_ORDER_AMOUNT=$%.2f",
                config.MIN_ORDER_AMOUNT,
            )

        # Adaptive cap: never use more than MAX_SINGLE_TRADE_FRACTION of balance
        max_allowed: float = current_balance * MAX_SINGLE_TRADE_FRACTION
        if my_amount > max_allowed and max_allowed >= config.MIN_ORDER_AMOUNT:
            logger.debug(
                "Amount capped from $%.4f to $%.4f (%.0f%% of balance)",
                my_amount,
                max_allowed,
                MAX_SINGLE_TRADE_FRACTION * 100,
            )
            my_amount = max_allowed

        # Round to 2 decimal places (USDC)
        my_amount = round(my_amount, 2)

        logger.info(
            "Scaled trade: market=%s side=%s outcome=%s  "
            "trader=$%.2f → bot=$%.2f (ratio=%.4f)",
            trade.get("market_id", "?"),
            trade.get("side", "?"),
            trade.get("outcome", "?"),
            trader_amount,
            my_amount,
            scale_ratio,
        )

        return {**trade, "amount": my_amount}

    # ── Convenience ────────────────────────────────────────────────────────

    def is_affordable(self, scaled_trade: dict, current_balance: float) -> bool:
        """Return True if the bot has enough balance to place the scaled trade."""
        amount = float(scaled_trade.get("amount", 0))
        affordable = current_balance >= amount >= config.MIN_ORDER_AMOUNT
        if not affordable:
            logger.warning(
                "Trade not affordable: amount=$%.2f  balance=$%.2f",
                amount,
                current_balance,
            )
        return affordable
