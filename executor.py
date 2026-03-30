"""
TradeExecutor — places orders on Polymarket via the py-clob-client library.

Supports:
  • BUY YES / BUY NO
  • SELL YES / SELL NO

Each call to execute_trade() retries up to MAX_RETRIES times with
exponential back-off before giving up and raising an exception.
"""

from __future__ import annotations

import time
from typing import Any

import config
from logger_setup import setup_logger

logger = setup_logger()

try:
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import (
        ApiCreds,
        BuyOrderArgs,
        MarketOrderArgs,
        OrderArgs,
        OrderType,
    )
    from py_clob_client.constants import POLYGON
    _CLOB_AVAILABLE = True
except ImportError:
    _CLOB_AVAILABLE = False
    logger.warning(
        "py-clob-client is not installed.  Orders will be simulated (dry-run mode)."
    )


class TradeExecutor:
    """Executes scaled trades on Polymarket using the CLOB API."""

    def __init__(self) -> None:
        if not config.PRIVATE_KEY:
            raise ValueError(
                "PRIVATE_KEY is not set in .env.  "
                "The executor cannot sign orders without it."
            )
        self._dry_run: bool = not _CLOB_AVAILABLE
        self._client: Any = None
        if not self._dry_run:
            self._client = self._build_client()

    # ── Client construction ────────────────────────────────────────────────

    def _build_client(self) -> Any:
        """Initialise and return a configured ClobClient instance."""
        creds: Any = None
        if (
            config.POLYMARKET_API_KEY
            and config.POLYMARKET_API_SECRET
            and config.POLYMARKET_API_PASSPHRASE
        ):
            creds = ApiCreds(
                api_key=config.POLYMARKET_API_KEY,
                api_secret=config.POLYMARKET_API_SECRET,
                api_passphrase=config.POLYMARKET_API_PASSPHRASE,
            )
            logger.debug("Using API credentials from .env")

        client = ClobClient(
            host=config.POLYMARKET_API_URL,
            chain_id=POLYGON,
            key=config.PRIVATE_KEY,
            creds=creds,
        )

        # Derive API keys from the wallet if no explicit keys were provided
        if creds is None:
            try:
                api_creds = client.create_or_derive_api_creds()
                client.set_api_creds(api_creds)
                logger.info("API credentials derived from private key")
            except Exception as exc:
                logger.warning(
                    "Could not derive API creds — proceeding without them: %s", exc
                )

        return client

    # ── Approval helpers ───────────────────────────────────────────────────

    def ensure_approvals(self) -> None:
        """Approve USDC and CTF token spending if not already approved."""
        if self._dry_run or self._client is None:
            return
        try:
            self._client.approve_all(True)
            logger.info("Token approvals confirmed")
        except Exception as exc:
            logger.warning("Could not confirm token approvals: %s", exc)

    # ── Balance fetch ──────────────────────────────────────────────────────

    def fetch_usdc_balance(self) -> float | None:
        """
        Return the wallet's USDC balance (in USD).
        Returns None if the balance cannot be fetched.
        """
        if self._dry_run or self._client is None:
            return None
        try:
            balance_raw = self._client.get_balance()
            if balance_raw is not None:
                return float(balance_raw) / 1_000_000  # USDC has 6 decimals
        except Exception as exc:
            logger.warning("Could not fetch USDC balance: %s", exc)
        return None

    # ── Core execution ─────────────────────────────────────────────────────

    def execute_trade(
        self,
        market_id: str,
        token_id: str,
        side: str,
        amount: float,
        price: float,
    ) -> dict[str, Any]:
        """
        Place an order on Polymarket.

        Args:
            market_id: The market's condition ID.
            token_id:  The outcome token ID (YES or NO token).
            side:      "BUY" or "SELL".
            amount:    Order size in USDC.
            price:     Limit price in [0, 1].

        Returns:
            A dict with the order response (or a simulation record in dry-run).

        Raises:
            RuntimeError: If all retry attempts fail.
        """
        side_upper = side.upper()
        if side_upper not in ("BUY", "SELL"):
            raise ValueError(f"Invalid side '{side}' — must be BUY or SELL")

        logger.info(
            "Placing %s order: market=%s token=%s amount=$%.2f price=%.4f",
            side_upper,
            market_id[:16] + "…",
            token_id[:16] + "…" if token_id else "?",
            amount,
            price,
        )

        if self._dry_run:
            return self._simulate_order(market_id, token_id, side_upper, amount, price)

        last_exc: Exception | None = None
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                result = self._place_order(
                    market_id, token_id, side_upper, amount, price
                )
                logger.info(
                    "Order placed successfully on attempt %d: %s",
                    attempt,
                    result,
                )
                return result
            except Exception as exc:
                last_exc = exc
                wait = config.RETRY_BASE_DELAY ** attempt
                logger.warning(
                    "Order attempt %d/%d failed: %s — retrying in %.1fs",
                    attempt,
                    config.MAX_RETRIES,
                    exc,
                    wait,
                )
                time.sleep(wait)

        raise RuntimeError(
            f"All {config.MAX_RETRIES} order attempts failed for "
            f"market {market_id}: {last_exc}"
        ) from last_exc

    # ── Internal order placement ───────────────────────────────────────────

    def _place_order(
        self,
        market_id: str,
        token_id: str,
        side: str,
        amount: float,
        price: float,
    ) -> dict[str, Any]:
        """
        Construct and sign a limit order via py-clob-client.
        """
        # Convert USDC amount to shares at the given price
        # shares = cost / price_per_share
        if price <= 0:
            raise ValueError(
                f"Invalid price {price!r} — cannot place an order with a "
                "zero or negative price"
            )
        shares = round(amount / price, 4)

        order_args = OrderArgs(
            price=price,
            size=shares,
            side=side,
            token_id=token_id,
        )
        signed_order = self._client.create_limit_order(order_args)
        resp = self._client.post_order(signed_order, OrderType.GTC)
        return resp if isinstance(resp, dict) else {"status": "ok", "response": resp}

    # ── Dry-run simulation ─────────────────────────────────────────────────

    @staticmethod
    def _simulate_order(
        market_id: str,
        token_id: str,
        side: str,
        amount: float,
        price: float,
    ) -> dict[str, Any]:
        """Return a simulated order record when py-clob-client is unavailable."""
        record = {
            "simulated": True,
            "market_id": market_id,
            "token_id": token_id,
            "side": side,
            "amount": amount,
            "price": price,
            "timestamp": time.time(),
        }
        logger.info("[DRY-RUN] Simulated order: %s", record)
        return record
