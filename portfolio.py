"""
PortfolioManager — tracks the bot's USDC balance, open positions,
and trade history.  Persists state to a JSON file between restarts.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import config
from logger_setup import setup_logger

logger = setup_logger()


class PortfolioManager:
    """Manages balances, open positions, and trade history for the bot."""

    def __init__(self) -> None:
        self._balance: float = config.MY_BUDGET       # Starting USDC balance
        self._positions: dict[str, dict[str, Any]] = {}  # market_id → position
        self._trade_history: list[dict[str, Any]] = []
        self._history_file: str = config.TRADE_HISTORY_FILE
        self._load()

    # ── Persistence ────────────────────────────────────────────────────────

    def _load(self) -> None:
        """Load persisted state from disk."""
        if not os.path.exists(self._history_file):
            return
        try:
            with open(self._history_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self._balance = float(data.get("balance", config.MY_BUDGET))
            self._positions = data.get("positions", {})
            self._trade_history = data.get("trade_history", [])
            logger.info(
                "Loaded portfolio: balance=$%.2f  positions=%d  history=%d",
                self._balance,
                len(self._positions),
                len(self._trade_history),
            )
        except (json.JSONDecodeError, OSError, KeyError) as exc:
            logger.warning("Could not load portfolio state: %s", exc)

    def _save(self) -> None:
        """Persist current state to disk."""
        data = {
            "balance": self._balance,
            "positions": self._positions,
            "trade_history": self._trade_history,
            "last_updated": time.time(),
        }
        try:
            with open(self._history_file, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
        except OSError as exc:
            logger.error("Failed to save portfolio state: %s", exc)

    # ── Balance ────────────────────────────────────────────────────────────

    @property
    def balance(self) -> float:
        """Current available USDC balance."""
        return self._balance

    def set_balance(self, balance: float) -> None:
        """Sync the balance with the actual on-chain / API value."""
        self._balance = max(0.0, balance)
        logger.info("Balance updated to $%.2f", self._balance)
        self._save()

    def has_sufficient_balance(self, trade: dict) -> bool:
        """Return True if the balance covers the trade amount."""
        amount = float(trade.get("amount", 0))
        if amount < config.MIN_ORDER_AMOUNT:
            logger.warning(
                "Trade amount $%.2f is below MIN_ORDER_AMOUNT $%.2f",
                amount,
                config.MIN_ORDER_AMOUNT,
            )
            return False
        if self._balance < amount:
            logger.warning(
                "Insufficient balance: need $%.2f, have $%.2f",
                amount,
                self._balance,
            )
            return False
        return True

    # ── Positions ──────────────────────────────────────────────────────────

    @property
    def positions(self) -> dict[str, dict[str, Any]]:
        """Currently open positions keyed by (market_id, outcome)."""
        return dict(self._positions)

    def _position_key(self, market_id: str, outcome: str) -> str:
        return f"{market_id}:{outcome}"

    # ── Update after a trade ───────────────────────────────────────────────

    def update(self, trade: dict) -> None:
        """
        Record an executed trade and update balance + positions.

        Args:
            trade: The executed trade dict (same schema as tracker output,
                   but with ``amount`` already scaled by the scaler).
        """
        amount = float(trade.get("amount", 0))
        side = trade.get("side", "BUY").upper()
        market_id = str(trade.get("market_id", ""))
        outcome = str(trade.get("outcome", "YES")).upper()
        price = float(trade.get("price", 0.5))
        key = self._position_key(market_id, outcome)

        # Adjust balance
        if side == "BUY":
            self._balance -= amount
            self._balance = max(0.0, self._balance)
        elif side == "SELL":
            # For a SELL, `amount` represents the USDC proceeds received
            # (shares_sold × price).  Credit the full amount back to balance.
            self._balance += amount

        # Update position tracking
        if key not in self._positions:
            self._positions[key] = {
                "market_id": market_id,
                "outcome": outcome,
                "shares": 0.0,
                "avg_price": 0.0,
                "cost_basis": 0.0,
            }

        pos = self._positions[key]
        if side == "BUY":
            shares_bought = amount / price if price > 0 else 0
            total_shares = pos["shares"] + shares_bought
            total_cost = pos["cost_basis"] + amount
            pos["shares"] = total_shares
            pos["cost_basis"] = total_cost
            pos["avg_price"] = (total_cost / total_shares) if total_shares > 0 else 0
        elif side == "SELL":
            shares_sold = amount / price if price > 0 else 0
            pos["shares"] = max(0.0, pos["shares"] - shares_sold)
            if pos["shares"] == 0:
                pos["cost_basis"] = 0.0
                pos["avg_price"] = 0.0

        # Append to history
        record = {**trade, "executed_at": time.time()}
        self._trade_history.append(record)

        logger.info(
            "Portfolio updated: balance=$%.2f  %s %s %s $%.2f @ %.4f",
            self._balance,
            side,
            outcome,
            market_id[:12] + "…",
            amount,
            price,
        )
        self._save()

    # ── Reporting ──────────────────────────────────────────────────────────

    def total_value(self) -> float:
        """Estimate total portfolio value (cash + open positions at cost basis)."""
        positions_value = sum(
            pos["cost_basis"] for pos in self._positions.values()
        )
        return self._balance + positions_value

    def summary(self) -> str:
        """Return a human-readable portfolio summary string."""
        lines = [
            f"Balance:    ${self._balance:.2f}",
            f"Total est:  ${self.total_value():.2f}",
            f"Positions:  {len(self._positions)}",
            f"Trades:     {len(self._trade_history)}",
        ]
        for key, pos in self._positions.items():
            if pos["shares"] > 0:
                lines.append(
                    f"  {key}: {pos['shares']:.4f} shares @ "
                    f"avg ${pos['avg_price']:.4f}"
                )
        return "\n".join(lines)
