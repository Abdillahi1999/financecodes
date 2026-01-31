import os
from dotenv import load_dotenv
from datetime import datetime, timezone
from firstfile import HyperliquidClient  # Replace with your actual filename

load_dotenv()

# ==========================================
# CONFIGURATION
# ==========================================
VERBOSE = True
SYMBOLS_TO_CHECK = []  # Leave empty to check all positions

# ==========================================
# COLOR SETUP (ANSI ESCAPE CODES)
# ==========================================
def color_text(text, color_code):
    return f"\033[{color_code}m{text}\033[0m"

GREEN = "92"
RED = "91"
YELLOW = "93"
BLUE = "94"
CYAN = "96"
RESET = "0"

# ==========================================
# FORMATTING FUNCTIONS
# ==========================================
def format_usdc(value):
    return f"{float(value):,.2f} USDC"

# ==========================================
# MAIN FUNCTION
# ==========================================
def main():
    try:
        # 1. Initialize Client
        wallet_address = os.getenv("HYPERLIQUID_WALLET_ADDRESS")
        private_key = os.getenv("HYPERLIQUID_PRIVATE_KEY")

        if not wallet_address or not private_key:
            print(color_text("❌ Wallet address or private key not set in .env file", RED))
            return

        client = HyperliquidClient(wallet_address, private_key)

        # 2. Fetch Balance
        balance_info = client.fetch_balance()
        usdc_balance = balance_info["total"].get("USDC", 0.0)
        print(color_text("💰 Balance:", GREEN))
        print(f"   Total USDC: {color_text(format_usdc(usdc_balance), CYAN)}")

        # 3. Fetch Positions
        positions = client.fetch_positions(SYMBOLS_TO_CHECK)
        if positions:
            print(color_text("\n📈 Open Positions:", GREEN))
            for pos in positions:
                pnl = float(pos["unrealizedPnl"])
                pnl_color = GREEN if pnl > 0 else RED if pnl < 0 else YELLOW
                print(f"   Symbol: {color_text(pos['symbol'], BLUE)}")
                print(f"   Side: {pos['side']}")
                print(f"   Size: {pos['contracts']}")
                print(f"   Entry Price: {pos['entryPrice']}")
                print(f"   Unrealized PnL: {color_text(f'{pnl:.4f}', pnl_color)}")
                print("-" * 40)
        else:
            print(color_text("\n📈 No open positions.", YELLOW))

        # 4. Fetch Open Orders
        print(color_text("\n📋 Open Orders:", BLUE))
        open_orders = client.exchange.fetch_open_orders()
        if open_orders:
            for order in open_orders:
                print(f"   Order ID: {order['id']}")
                print(f"   Symbol: {color_text(order['symbol'], BLUE)}")
                print(f"   Side: {order['side']}")
                print(f"   Type: {order['type']}")
                print(f"   Price: {order['price']}")
                print(f"   Amount: {order['amount']}")
                print(f"   Status: {color_text(order['status'], YELLOW)}")
                print("-" * 40)
        else:
            print(color_text("   No open orders.", YELLOW))

        # 5. Timestamp
        print(f"\n⏱️  Last Updated: {color_text(str(datetime.now(timezone.utc)), CYAN)}")

    except Exception as e:
        print(color_text(f"❌ Error occurred: {e}", RED))

# ==========================================
# ENTRY POINT
# ==========================================
if __name__ == "__main__":
    main()
