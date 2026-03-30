"""
TraderTracker — monitors the target trader's on-chain activity on Polygon
and detects new trades by combining:
  • Polymarket Gamma API (market metadata)
  • PolygonScan API (ERC-20 token transfers & internal transactions)
  • Polymarket CLOB API (trade history endpoint)

New trades are returned as dicts:
{
    "id":         "<unique_trade_id>",
    "market_id":  "<condition_id>",
    "token_id":   "<outcome_token_id>",
    "side":       "BUY" | "SELL",
    "outcome":    "YES" | "NO",
    "amount":     <float USDC>,
    "price":      <float 0-1>,
    "timestamp":  <int unix>,
}
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import requests

import config
from logger_setup import setup_logger

logger = setup_logger()

# Polymarket CLOB trade-history endpoint for a specific maker address
_CLOB_TRADES_URL = f"{config.POLYMARKET_API_URL}/data/trades"

# Gamma markets endpoint
_GAMMA_MARKETS_URL = f"{config.GAMMA_API_URL}/markets"

# PolygonScan token-transfer endpoint
_POLYGONSCAN_TOKEN_TX_URL = config.POLYGONSCAN_API_URL


class TraderTracker:
    """Tracks new trades made by the target trader and returns unseen ones."""

    def __init__(self) -> None:
        self.trader_address: str = config.TARGET_TRADER_ADDRESS
        self._processed: set[str] = set()
        self._processed_file: str = config.PROCESSED_TRADES_FILE
        self._load_processed()
        self._market_cache: dict[str, dict[str, Any]] = {}

    # ── Persistence ────────────────────────────────────────────────────────

    def _load_processed(self) -> None:
        """Load the set of already-processed trade IDs from disk."""
        if os.path.exists(self._processed_file):
            try:
                with open(self._processed_file, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                    self._processed = set(data.get("processed_ids", []))
                logger.debug(
                    "Loaded %d processed trade IDs from %s",
                    len(self._processed),
                    self._processed_file,
                )
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Could not load processed trades file: %s", exc)
                self._processed = set()

    def _save_processed(self) -> None:
        """Persist the set of processed trade IDs to disk."""
        try:
            with open(self._processed_file, "w", encoding="utf-8") as fh:
                json.dump({"processed_ids": list(self._processed)}, fh)
        except OSError as exc:
            logger.error("Failed to save processed trades: %s", exc)

    # ── HTTP helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _get(url: str, params: dict | None = None, timeout: int = 15) -> Any:
        """HTTP GET with basic retry logic."""
        for attempt in range(config.MAX_RETRIES):
            try:
                resp = requests.get(url, params=params, timeout=timeout)
                resp.raise_for_status()
                return resp.json()
            except requests.RequestException as exc:
                wait = config.RETRY_BASE_DELAY ** (attempt + 1)
                logger.warning(
                    "GET %s failed (attempt %d/%d): %s — retrying in %.1fs",
                    url,
                    attempt + 1,
                    config.MAX_RETRIES,
                    exc,
                    wait,
                )
                time.sleep(wait)
        logger.error("GET %s failed after %d attempts", url, config.MAX_RETRIES)
        return None

    # ── CLOB trade history ─────────────────────────────────────────────────

    def _fetch_clob_trades(self) -> list[dict]:
        """
        Fetch the maker's recent trades from the Polymarket CLOB API.
        Returns a list of raw trade objects.
        """
        params = {
            "maker_address": self.trader_address,
            "limit": 100,
        }
        data = self._get(_CLOB_TRADES_URL, params=params)
        if data is None:
            return []
        # The CLOB API returns {"data": [...], "next_cursor": "..."}
        if isinstance(data, dict) and "data" in data:
            return data["data"]
        if isinstance(data, list):
            return data
        return []

    # ── PolygonScan fallback ───────────────────────────────────────────────

    def _fetch_polygonscan_trades(self) -> list[dict]:
        """
        Fetch ERC-20 token transfer events for the trader from PolygonScan.
        Only used when the CLOB API returns no results or for cross-validation.
        Returns a simplified list of trade-like dicts.
        """
        if not config.POLYGONSCAN_API_KEY:
            logger.debug("POLYGONSCAN_API_KEY not set — skipping PolygonScan fallback")
            return []

        params = {
            "module": "account",
            "action": "tokentx",
            "address": self.trader_address,
            "contractaddress": config.USDC_ADDRESS,
            "sort": "desc",
            "offset": 50,
            "page": 1,
            "apikey": config.POLYGONSCAN_API_KEY,
        }
        data = self._get(_POLYGONSCAN_TOKEN_TX_URL, params=params)
        if not data or data.get("status") != "1":
            return []

        trades: list[dict] = []
        for tx in data.get("result", []):
            # Only consider outgoing USDC transfers (purchases) from the trader
            if tx.get("from", "").lower() != self.trader_address:
                continue
            try:
                usdc_amount = int(tx["value"]) / 1_000_000  # USDC has 6 decimals
            except (KeyError, ValueError):
                continue
            if usdc_amount < config.MIN_ORDER_AMOUNT:
                continue
            trades.append(
                {
                    "id": tx["hash"],
                    "market_id": "",      # Cannot determine from ERC-20 transfer alone
                    "token_id": "",
                    "side": "BUY",
                    "outcome": "YES",
                    "amount": usdc_amount,
                    "price": 0.5,         # Unknown — default to 0.5
                    "timestamp": int(tx.get("timeStamp", 0)),
                    "source": "polygonscan",
                }
            )
        return trades

    # ── Market metadata ────────────────────────────────────────────────────

    def _get_market_info(self, condition_id: str) -> dict[str, Any]:
        """Return cached market metadata from the Gamma API."""
        if condition_id in self._market_cache:
            return self._market_cache[condition_id]
        data = self._get(
            f"{_GAMMA_MARKETS_URL}/{condition_id}"
        )
        if data and isinstance(data, dict):
            self._market_cache[condition_id] = data
            return data
        return {}

    # ── Trade normalisation ────────────────────────────────────────────────

    def _normalise_clob_trade(self, raw: dict) -> dict | None:
        """
        Convert a raw CLOB trade record into the standard trade dict.

        CLOB trade fields (relevant subset):
          id, market (condition_id), asset_id (token_id), side, size, price,
          match_time, maker_address, taker_address, status
        """
        trade_id: str = str(raw.get("id", ""))
        if not trade_id:
            return None

        # The maker can be buyer or seller; we care about the trader's side.
        maker = raw.get("maker_address", "").lower()
        taker = raw.get("taker_address", "").lower()

        if maker == self.trader_address:
            side = raw.get("side", "BUY").upper()
        elif taker == self.trader_address:
            # If the trader is the taker, flip the side recorded by the maker
            maker_side = raw.get("side", "BUY").upper()
            side = "SELL" if maker_side == "BUY" else "BUY"
        else:
            return None  # Trade not involving the tracked trader

        try:
            amount = float(raw.get("size", 0))
            price = float(raw.get("price", 0.5))
        except (TypeError, ValueError):
            return None

        if amount <= 0:
            return None

        market_id: str = str(raw.get("market", raw.get("condition_id", "")))
        token_id: str = str(raw.get("asset_id", raw.get("token_id", "")))

        # Determine YES/NO from token metadata (best-effort)
        outcome = self._resolve_outcome(market_id, token_id)

        timestamp = raw.get("match_time") or raw.get("timestamp", 0)
        if isinstance(timestamp, str):
            try:
                # Normalise common ISO 8601 variants to a format Python accepts
                normalised = (
                    timestamp
                    .replace("Z", "+00:00")
                    .replace(" ", "T")
                )
                from datetime import datetime
                dt = datetime.fromisoformat(normalised)
                timestamp = int(dt.timestamp())
            except (ValueError, TypeError):
                timestamp = 0

        return {
            "id": trade_id,
            "market_id": market_id,
            "token_id": token_id,
            "side": side,
            "outcome": outcome,
            "amount": amount,
            "price": price,
            "timestamp": int(timestamp),
            "source": "clob",
        }

    def _resolve_outcome(self, condition_id: str, token_id: str) -> str:
        """
        Attempt to determine whether token_id is the YES or NO token.
        Falls back to 'YES' if metadata is unavailable.
        """
        if not condition_id or not token_id:
            return "YES"
        market = self._get_market_info(condition_id)
        tokens = market.get("tokens", [])
        for tok in tokens:
            if str(tok.get("token_id", "")) == token_id:
                outcome = str(tok.get("outcome", "YES")).upper()
                return "YES" if outcome == "YES" else "NO"
        # Fallback: try clob markets endpoint
        try:
            resp = self._get(
                f"{config.POLYMARKET_API_URL}/markets/{condition_id}"
            )
            if resp and isinstance(resp, dict):
                for tok in resp.get("tokens", []):
                    if str(tok.get("token_id", "")) == token_id:
                        outcome = str(tok.get("outcome", "YES")).upper()
                        return "YES" if outcome == "YES" else "NO"
        except Exception:
            pass
        return "YES"

    # ── Public interface ───────────────────────────────────────────────────

    def get_new_trades(self) -> list[dict]:
        """
        Fetch all recent trades by the tracked trader and return only those
        not yet processed.  Updates and persists the processed-ID set.
        """
        raw_trades = self._fetch_clob_trades()

        # If CLOB returned nothing, attempt PolygonScan fallback
        if not raw_trades:
            logger.debug("CLOB returned no trades — trying PolygonScan fallback")
            raw_trades = self._fetch_polygonscan_trades()
            new_trades = [
                t for t in raw_trades if t["id"] not in self._processed
            ]
        else:
            new_trades_raw: list[dict] = []
            for raw in raw_trades:
                normalised = self._normalise_clob_trade(raw)
                if normalised and normalised["id"] not in self._processed:
                    new_trades_raw.append(normalised)
            new_trades = new_trades_raw

        if new_trades:
            logger.info("Found %d new trade(s) from target trader", len(new_trades))
            for trade in new_trades:
                self._processed.add(trade["id"])
            self._save_processed()

        return new_trades
