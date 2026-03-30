"""
Configuration for the Polymarket Copy-Trading Bot.
All sensitive values are loaded from the .env file.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ── Trader to copy ────────────────────────────────────────────────────────────
TARGET_TRADER_ADDRESS: str = os.getenv(
    "TARGET_TRADER_ADDRESS",
    "0xe1d6b51521bd4365769199f392f9818661bd907",
).lower()

# ── Budget ────────────────────────────────────────────────────────────────────
MY_BUDGET: float = float(os.getenv("MY_BUDGET", "150"))          # USD
MIN_ORDER_AMOUNT: float = float(os.getenv("MIN_ORDER_AMOUNT", "0.50"))  # USD

# ── Polling ───────────────────────────────────────────────────────────────────
POLL_INTERVAL_SECONDS: int = int(os.getenv("POLL_INTERVAL_SECONDS", "30"))

# ── Polymarket API ────────────────────────────────────────────────────────────
POLYMARKET_API_URL: str = os.getenv(
    "POLYMARKET_API_URL", "https://clob.polymarket.com"
)
GAMMA_API_URL: str = os.getenv(
    "GAMMA_API_URL", "https://gamma-api.polymarket.com"
)

# ── Polygon / PolygonScan ─────────────────────────────────────────────────────
POLYGON_RPC_URL: str = os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com")
POLYGONSCAN_API_KEY: str = os.getenv("POLYGONSCAN_API_KEY", "")
POLYGONSCAN_API_URL: str = "https://api.polygonscan.com/api"

# ── Wallet / CLOB credentials ─────────────────────────────────────────────────
PRIVATE_KEY: str = os.getenv("PRIVATE_KEY", "")
POLYMARKET_API_KEY: str = os.getenv("POLYMARKET_API_KEY", "")
POLYMARKET_API_SECRET: str = os.getenv("POLYMARKET_API_SECRET", "")
POLYMARKET_API_PASSPHRASE: str = os.getenv("POLYMARKET_API_PASSPHRASE", "")

# ── Persistence files ─────────────────────────────────────────────────────────
PROCESSED_TRADES_FILE: str = os.getenv(
    "PROCESSED_TRADES_FILE", "processed_trades.json"
)
TRADE_HISTORY_FILE: str = os.getenv(
    "TRADE_HISTORY_FILE", "trade_history.json"
)

# ── Retry settings ────────────────────────────────────────────────────────────
MAX_RETRIES: int = int(os.getenv("MAX_RETRIES", "3"))
RETRY_BASE_DELAY: float = float(os.getenv("RETRY_BASE_DELAY", "2.0"))

# ── USDC / CTF token addresses on Polygon ─────────────────────────────────────
USDC_ADDRESS: str = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
CTF_EXCHANGE_ADDRESS: str = "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E"
NEG_RISK_CTF_EXCHANGE_ADDRESS: str = "0xC5d563A36AE78145C45a50134d48A1215220f80a"
