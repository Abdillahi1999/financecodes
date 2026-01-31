import os
import ccxt
import pandas as pd
import time
from dotenv import load_dotenv

load_dotenv()


# ==========================================
# PART 1: HYPERLIQUID CLIENT
# ==========================================

class HyperliquidClient:
    """Synchronous Hyperliquid client with robust price fetching."""

    def __init__(self, wallet_address: str, private_key: str):
        if not wallet_address or not private_key:
            raise ValueError("Wallet address and private key required")
        self.exchange = ccxt.hyperliquid({
            "walletAddress": wallet_address,
            "privateKey": private_key,
            "enableRateLimit": True,
        })
        self.markets = {}
        self._load_markets()

    def _load_markets(self):
        self.markets = self.exchange.load_markets()

    def _amount_to_precision(self, symbol: str, amount: float) -> float:
        return float(self.exchange.amount_to_precision(symbol, amount))

    def _price_to_precision(self, symbol: str, price: float) -> float:
        return float(self.exchange.price_to_precision(symbol, price))

    def get_current_price(self, symbol: str) -> float:
        """Robustly get the last price, fallback to OHLCV."""
        price = self.markets.get(symbol, {}).get("info", {}).get("midPx")
        if price is not None and price != "null":
            try:
                return float(price)
            except:
                pass

        df = self.fetch_ohlcv(symbol, "1m", limit=1)
        if df.empty:
            raise ValueError(f"No OHLCV data for {symbol}")
        last_close = df["close"].iloc[-1]
        if pd.isna(last_close):
            raise ValueError(f"Last close is NaN for {symbol}")
        return float(last_close)

    def fetch_balance(self) -> dict:
        return self.exchange.fetch_balance()

    def fetch_positions(self, symbols: list[str]) -> list:
        positions = self.exchange.fetch_positions(symbols)
        return [p for p in positions if float(p.get("contracts", 0) or 0) != 0]

    def fetch_ohlcv(self, symbol: str, timeframe: str = "1d", limit: int = 100) -> pd.DataFrame:
        ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
        df = df.set_index("timestamp")
        df[["open", "high", "low", "close", "volume"]] = df[["open", "high", "low", "close", "volume"]].astype(float)
        return df

    def set_leverage(self, symbol: str, leverage: int):
        self.exchange.set_leverage(leverage, symbol)

    def set_margin_mode(self, symbol: str, margin_mode: str, leverage: int):
        self.exchange.set_margin_mode(margin_mode, symbol, params={"leverage": leverage})

    def place_market_order(self, symbol: str, side: str, amount: float,
                           reduce_only: bool = False,
                           take_profit_price: float | None = None,
                           stop_loss_price: float | None = None) -> dict:
        params = {"reduceOnly": reduce_only}
        if take_profit_price is not None:
            params["takeProfitPrice"] = self._price_to_precision(symbol, take_profit_price)
        if stop_loss_price is not None:
            params["stopLossPrice"] = self._price_to_precision(symbol, stop_loss_price)
        price = self.get_current_price(symbol)
        formatted_amount = self._amount_to_precision(symbol, amount)
        formatted_price = self._price_to_precision(symbol, price)
        order = self.exchange.create_order(
            symbol=symbol,
            type="market",
            side=side,
            amount=formatted_amount,
            price=formatted_price,
            params=params
        )
        return {"market_order": order["info"]}


def my_print(msg: str, verbose: bool = True):
    if verbose:
        print(msg)


# ==========================================
# PART 2: STRATEGY CONFIG
# ==========================================

params = {
    "symbol": "SOL/USDC:USDC",
    "timeframe": "5m",
    "leverage": 10,
    "margin_mode": "isolated",
    "tp_pct": 0.05,  # 5%
    "sl_pct": 0.03,  # 3%
    "position_size_usd": 100,
}

verbose = True


def calculate_position_size(balance: float, current_price: float, client: HyperliquidClient, symbol: str) -> float:
    if current_price is None or current_price == 0:
        raise ValueError("Invalid current price, cannot calculate position size")

    raw_amount = (params["position_size_usd"] * params["leverage"]) / current_price

    min_amount = 0.0001
    try:
        min_amount = float(client.markets[symbol]["limits"]["amount"].get("min", min_amount))
    except Exception:
        pass

    if raw_amount < min_amount:
        my_print(f"Adjusted order size from {raw_amount:.6f} to min {min_amount}", verbose)
        raw_amount = min_amount

    return raw_amount


def two_consecutive_candles_signal(df: pd.DataFrame) -> str | None:
    if len(df) < 3:
        return None
    prev, curr = df.iloc[-3], df.iloc[-2]
    if prev["close"] > prev["open"] and curr["close"] > curr["open"]:
        return "long"
    elif prev["close"] < prev["open"] and curr["close"] < curr["open"]:
        return "short"
    return None


# ==========================================
# MAIN LOOP
# ==========================================

if __name__ == "__main__":
    wallet_address = os.getenv("HYPERLIQUID_WALLET_ADDRESS")
    private_key = os.getenv("HYPERLIQUID_PRIVATE_KEY")

    if not wallet_address or not private_key:
        print("Wallet or private key missing!")
        exit(1)

    client = HyperliquidClient(wallet_address, private_key)
    symbol = params["symbol"]

    while True:
        try:
            balance_info = client.fetch_balance()
            balance = float(balance_info["total"].get("USDC", 0))
            my_print(f"Balance: {balance:.6f} USDC", verbose)

            client._load_markets()
            df = client.fetch_ohlcv(symbol, params["timeframe"], limit=10)
            signal = two_consecutive_candles_signal(df)

            if signal is None:
                my_print("No entry signal.", verbose)
                time.sleep(60)
                continue

            my_print(f"Signal: 2 consecutive {'green' if signal=='long' else 'red'} candles - Going {signal.upper()}", verbose)

            positions = client.fetch_positions([symbol])
            if positions:
                my_print("Position already open, skipping entry.", verbose)
                time.sleep(60)
                continue

            # Set leverage & margin
            try:
                client.set_leverage(symbol, params["leverage"])
                client.set_margin_mode(symbol, params["margin_mode"], params["leverage"])
            except Exception as e:
                my_print(f"Warning: Leverage/margin setup failed: {e}", verbose)

            try:
                current_price = client.get_current_price(symbol)
                if current_price is None or current_price == 0:
                    my_print("Invalid price, skipping iteration.", verbose)
                    time.sleep(60)
                    continue
            except Exception as e:
                my_print(f"Price fetch error, skipping iteration: {e}", verbose)
                time.sleep(60)
                continue

            amount = calculate_position_size(balance, current_price, client, symbol)
            side = "buy" if signal == "long" else "sell"

            # Place main market order
            order = client.place_market_order(symbol, side, amount)
            my_print(f"Market order placed: {order}", verbose)

            # Calculate TP/SL safely
            tp_price, sl_price = None, None
            try:
                tp_price = current_price*(1 + params["tp_pct"]/params["leverage"]) if signal=="long" else current_price*(1 - params["tp_pct"]/params["leverage"])
                sl_price = current_price*(1 - params["sl_pct"]/params["leverage"]) if signal=="long" else current_price*(1 + params["sl_pct"]/params["leverage"])
            except Exception as e:
                my_print(f"Error calculating TP/SL: {e}", verbose)

            # Place TP/SL orders if prices valid
            if tp_price is not None and sl_price is not None:
                try:
                    client.place_market_order(symbol, "sell" if signal=="long" else "buy", amount, reduce_only=True, stop_loss_price=sl_price)
                    client.place_market_order(symbol, "sell" if signal=="long" else "buy", amount, reduce_only=True, take_profit_price=tp_price)
                    my_print(f"TP/SL placed: TP={tp_price:.6f}, SL={sl_price:.6f}", verbose)
                except Exception as e:
                    my_print(f"Error placing TP/SL orders: {e}", verbose)

            time.sleep(60)

        except Exception as e:
            my_print(f"Unhandled error in main loop: {e}", verbose)
            time.sleep(60)
