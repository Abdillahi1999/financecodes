import asyncio
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import time
import json
import logging
from typing import Dict, List, Optional, Tuple
import lighter
from lighter.api_client import ApiClient
from lighter.api import AccountApi, OrderApi, CandlestickApi, TransactionApi
from lighter.models import *

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class LighterTradingBot:
    def __init__(self, api_key: str = None):
        """
        Initialize the Lighter.xyz trading bot
        
        Args:
            api_key: Your Lighter.xyz API key (optional for public endpoints)
        """
        # Initialize API client
        self.client = ApiClient()
        if api_key:
            self.client.configuration.api_key['ApiKeyAuth'] = api_key
            
        # Initialize APIs
        self.account_api = AccountApi(self.client)
        self.order_api = OrderApi(self.client)
        self.candlestick_api = CandlestickApi(self.client)
        self.tx_api = TransactionApi(self.client)
        
        # Trading parameters
        self.position_size = 50  # USD
        self.stop_loss_pct = -0.05  # -5%
        self.take_profit_pct = 0.03  # 3%
        
        # Track active positions and orders
        self.positions = {}
        self.active_orders = {}
        
        # Account info (to be loaded)
        self.account = None
        
    async def initialize(self, account_index: str = "1"):
        """Initialize bot with account information"""
        try:
            self.account = await self.account_api.get_account(by="index", value=account_index)
            logger.info(f"Initialized with account: {self.account}")
        except Exception as e:
            logger.error(f"Failed to initialize account: {e}")
            raise
    
    async def get_low_volume_markets(self, volume_threshold: float = 100000, oi_threshold: float = 50000) -> List[Dict]:
        """
        Get list of low volume and low OI markets
        
        Args:
            volume_threshold: Maximum 24h volume in USD
            oi_threshold: Maximum open interest in USD
        """
        try:
            # Get order books with market data
            order_books = await self.order_api.order_books()
            
            low_volume_markets = []
            
            for market in order_books.order_books:
                # Check if this is a low volume/OI market
                market_stats = market.stats
                
                volume_24h = float(market_stats.volume_24h) if market_stats.volume_24h else 0
                open_interest = float(market_stats.open_interest) if hasattr(market_stats, 'open_interest') else 0
                
                if volume_24h < volume_threshold and open_interest < oi_threshold:
                    low_volume_markets.append({
                        'symbol': market.order_book_id,
                        'volume_24h': volume_24h,
                        'open_interest': open_interest,
                        'last_price': float(market.ticker.last_price) if market.ticker else 0
                    })
            
            logger.info(f"Found {len(low_volume_markets)} low volume/OI markets")
            return low_volume_markets
            
        except Exception as e:
            logger.error(f"Failed to get low volume markets: {e}")
            return []
    
    async def get_5min_candles(self, symbol: str, limit: int = 3) -> pd.DataFrame:
        """
        Get recent 5-minute candles for a symbol
        
        Args:
            symbol: Trading pair symbol (order_book_id)
            limit: Number of candles to fetch
        """
        try:
            # Calculate time range for candles
            end_time = int(datetime.now().timestamp() * 1000)
            start_time = end_time - (limit * 5 * 60 * 1000)  # 5 minutes per candle
            
            # Get candlesticks
            candles = await self.candlestick_api.candlesticks(
                order_book_id=symbol,
                start_time=str(start_time),
                end_time=str(end_time),
                interval="5m",
                limit=limit
            )
            
            if not candles.candlesticks:
                return pd.DataFrame()
            
            # Convert to DataFrame
            data = []
            for candle in candles.candlesticks:
                data.append({
                    'timestamp': pd.to_datetime(int(candle.time), unit='ms'),
                    'open': float(candle.open),
                    'high': float(candle.high),
                    'low': float(candle.low),
                    'close': float(candle.close),
                    'volume': float(candle.volume),
                    'is_green': float(candle.close) > float(candle.open)
                })
            
            df = pd.DataFrame(data)
            df = df.sort_values('timestamp')
            
            return df
            
        except Exception as e:
            logger.error(f"Failed to get candles for {symbol}: {e}")
            return pd.DataFrame()
    
    def check_signal(self, df: pd.DataFrame) -> str:
        """
        Check if we have a buy or sell signal based on candle patterns
        
        Returns:
            'BUY', 'SELL', or 'HOLD'
        """
        if len(df) < 2:
            return "HOLD"
        
        # Get last 2 candles
        last_two = df.tail(2)
        
        # Check for 2 green candles in a row (BUY signal)
        if all(last_two['is_green']):
            return "BUY"
        
        # Check for 2 red candles in a row (SELL signal)
        elif not any(last_two['is_green']):
            return "SELL"
        
        return "HOLD"
    
    async def get_next_nonce(self) -> int:
        """Get next nonce for transactions"""
        try:
            nonce_response = await self.tx_api.next_nonce(
                by="index",
                value=self.account.index
            )
            return nonce_response.next_nonce
        except Exception as e:
            logger.error(f"Failed to get nonce: {e}")
            return None
    
    async def place_order(self, symbol: str, side: str, size_usd: float) -> Optional[Dict]:
        """
        Place a market order
        
        Args:
            symbol: Trading pair symbol (order_book_id)
            side: 'BUY' or 'SELL'
            size_usd: Position size in USD
        """
        try:
            # Get current market price
            order_book = await self.order_api.order_book_details(
                order_book_id=symbol,
                depth=1
            )
            
            if not order_book.order_book_details:
                logger.error(f"No order book data for {symbol}")
                return None
            
            # Get best price based on side
            if side == "BUY":
                if not order_book.order_book_details[0].asks:
                    logger.error(f"No asks available for {symbol}")
                    return None
                current_price = float(order_book.order_book_details[0].asks[0].price)
            else:  # SELL
                if not order_book.order_book_details[0].bids:
                    logger.error(f"No bids available for {symbol}")
                    return None
                current_price = float(order_book.order_book_details[0].bids[0].price)
            
            # Calculate quantity based on position size
            quantity = size_usd / current_price
            
            # Get next nonce
            nonce = await self.get_next_nonce()
            if nonce is None:
                return None
            
            # Create order transaction
            # Note: The actual order creation will depend on the specific Lighter.xyz transaction format
            # This is a placeholder - you'll need to implement the actual transaction signing
            order_data = {
                "symbol": symbol,
                "side": side,
                "type": "MARKET",
                "quantity": quantity,
                "price": current_price,
                "nonce": nonce
            }
            
            logger.info(f"Placing {side} order for {symbol}: {quantity} @ {current_price}")
            
            # For now, we'll simulate the order placement
            # In production, you'd need to sign and send the transaction
            
            # Calculate stop loss and take profit levels
            if side == "BUY":
                stop_loss = current_price * (1 + self.stop_loss_pct)
                take_profit = current_price * (1 + self.take_profit_pct)
            else:  # SELL
                stop_loss = current_price * (1 - self.stop_loss_pct)
                take_profit = current_price * (1 - self.take_profit_pct)
            
            # Store position info
            self.positions[symbol] = {
                "side": side,
                "entry_price": current_price,
                "quantity": quantity,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "entry_time": datetime.now()
            }
            
            return order_data
            
        except Exception as e:
            logger.error(f"Failed to place order: {e}")
            return None
    
    async def check_exit_conditions(self, symbol: str) -> bool:
        """
        Check if position should be closed based on stop loss or take profit
        
        Returns:
            True if position was closed, False otherwise
        """
        if symbol not in self.positions:
            return False
        
        position = self.positions[symbol]
        
        try:
            # Get current price
            order_book = await self.order_api.order_book_details(
                order_book_id=symbol,
                depth=1
            )
            
            if not order_book.order_book_details:
                return False
            
            # Get mid price
            best_bid = float(order_book.order_book_details[0].bids[0].price) if order_book.order_book_details[0].bids else 0
            best_ask = float(order_book.order_book_details[0].asks[0].price) if order_book.order_book_details[0].asks else 0
            current_price = (best_bid + best_ask) / 2 if best_bid and best_ask else best_bid or best_ask
            
            # Calculate PnL percentage
            if position["side"] == "BUY":
                pnl_pct = (current_price - position["entry_price"]) / position["entry_price"]
            else:  # SELL
                pnl_pct = (position["entry_price"] - current_price) / position["entry_price"]
            
            # Check stop loss
            if pnl_pct <= self.stop_loss_pct:
                logger.info(f"Stop loss triggered for {symbol} at {pnl_pct:.2%}")
                await self.close_position(symbol)
                return True
            
            # Check take profit
            elif pnl_pct >= self.take_profit_pct:
                logger.info(f"Take profit triggered for {symbol} at {pnl_pct:.2%}")
                await self.close_position(symbol)
                return True
                
        except Exception as e:
            logger.error(f"Failed to check exit conditions: {e}")
            
        return False
    
    async def close_position(self, symbol: str):
        """Close an open position"""
        if symbol not in self.positions:
            return
        
        position = self.positions[symbol]
        
        # Place closing order
        close_side = "SELL" if position["side"] == "BUY" else "BUY"
        await self.place_order(symbol, close_side, self.position_size)
        
        # Remove from positions
        del self.positions[symbol]
        logger.info(f"Closed position for {symbol}")
    
    async def run(self):
        """Main bot loop"""
        logger.info("Starting Lighter.xyz trading bot...")
        
        # Initialize account
        await self.initialize()
        
        while True:
            try:
                # Get low volume/OI markets
                markets = await self.get_low_volume_markets()
                
                if not markets:
                    logger.warning("No low volume/OI markets found")
                    await asyncio.sleep(300)  # Wait 5 minutes
                    continue
                
                # Check each market for signals
                for market in markets:
                    symbol = market['symbol']
                    
                    # Skip if we already have a position
                    if symbol in self.positions:
                        # Check exit conditions
                        await self.check_exit_conditions(symbol)
                        continue
                    
                    # Get candles and check for entry signal
                    df = await self.get_5min_candles(symbol)
                    if df.empty:
                        continue
                        
                    signal = self.check_signal(df)
                    
                    if signal in ["BUY", "SELL"]:
                        logger.info(f"{signal} signal detected for {symbol}")
                        await self.place_order(symbol, signal, self.position_size)
                    
                    # Small delay to avoid rate limiting
                    await asyncio.sleep(0.5)
                
                # Check exit conditions for all positions
                for symbol in list(self.positions.keys()):
                    await self.check_exit_conditions(symbol)
                
                # Wait before next iteration (5 minutes)
                logger.info(f"Waiting for next check... Active positions: {len(self.positions)}")
                await asyncio.sleep(300)
                
            except KeyboardInterrupt:
                logger.info("Shutting down bot...")
                break
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                await asyncio.sleep(60)  # Wait 1 minute on error

async def main():
    # Replace with your actual API key if needed
    # For public endpoints, you might not need an API key
    API_KEY = "your_api_key_here"  # Optional for public endpoints
    
    bot = LighterTradingBot(api_key=API_KEY)
    await bot.run()

if __name__ == "__main__":
    asyncio.run(main())