import os
import asyncio
import json
import time
import requests
import websocket
import threading
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ======================= KONFIGURASI KHUSUS 0.03 SOL =======================
TELE_TOKEN = os.environ['TELE_TOKEN']
PRIVATE_KEY = os.environ['SOLANA_PRIVATE_KEY']

PUMPFUN_WS_URL = "wss://api.nolimitnodes.com/pump-fun?api_key=YOUR_NOLIMIT_API_KEY"  # <-- GANTI DENGAN API KEY KAMU
DEXSCREENER_API = "https://api.dexscreener.com/latest/dex"

# Modal & Batas Transaksi
MAX_BUY_SOL = 0.005        # HANYA 0.005 SOL per beli
MIN_BALANCE_SOL = 0.015    # Stop total jika saldo <= 0.015 SOL
TAKE_PROFIT_PERCENT = 30
STOP_LOSS_PERCENT = 15
MAX_ACTIVE_TRADES = 3      # Pegang maksimal 3 koin

# Filter Keamanan Ekstra Ketat
MIN_LIQUIDITY_USD = 50000
MIN_VOLUME_USD = 10000
MAX_TOKEN_AGE_HOURS = 2

# Global State
active_trades = {}
user_chat_id = None
auto_trade_enabled = True

print(f"🐹 Bot Mini Modal 0.03 SOL siap!")

# ======================= ANALISIS TOKEN =======================
def fetch_token_data(token_address: str):
    try:
        resp = requests.get(f"{DEXSCREENER_API}/tokens/{token_address}", timeout=10)
        if resp.status_code != 200:
            return None
        data = resp.json()
        pairs = data.get('pairs', [])
        if not pairs:
            return None
        pair = pairs[0]

        liquidity = float(pair.get('liquidity', {}).get('usd', 0))
        volume_24h = float(pair.get('volume', {}).get('h24', 0))
        market_cap = float(pair.get('marketCap', 0))
        pair_created_at = int(pair.get('pairCreatedAt', 0)) / 1000
        token_age_hours = (time.time() - pair_created_at) / 3600 if pair_created_at else 999

        # Filter ketat
        if liquidity < MIN_LIQUIDITY_USD:
            print(f"❌ Likuiditas rendah (${liquidity:.2f})")
            return None
        if volume_24h < MIN_VOLUME_USD:
            print(f"❌ Volume 24j rendah (${volume_24h:.2f})")
            return None
        if token_age_hours > MAX_TOKEN_AGE_HOURS:
            print(f"❌ Token terlalu lama ({token_age_hours:.1f} jam)")
            return None

        return {
            'name': pair.get('baseToken', {}).get('name', 'Unknown'),
            'symbol': pair.get('baseToken', {}).get('symbol', 'Unknown'),
            'liquidity': liquidity,
            'volume_24h': volume_24h,
            'market_cap': market_cap,
            'price': float(pair.get('priceUsd', 0)),
            'token_age_hours': token_age_hours
        }
    except Exception as e:
        print(f"Error fetch: {e}")
        return None

# ======================= EKSEKUSI TRADE =======================
def buy_token(token_mint: str, amount_sol: float):
    try:
        print(f"🛒 Beli {token_mint} senilai {amount_sol} SOL...")
        payload = {
            "action": "buy",
            "mint": token_mint,
            "amount": amount_sol,
            "denominatedInSol": "true",
            "slippage": 10,
            "priorityFee": 0.002,
            "pool": "pump"
        }
        resp = requests.post("https://pumpapi.fun/api/trade", json=payload,
                             headers={"Content-Type": "application/json"}, timeout=15)
        if resp.ok:
            data = resp.json()
            print(f"✅ Sukses beli!")
            active_trades[token_mint] = {
                'buy_price_sol': amount_sol,
                'buy_time': time.time(),
                'name': 'Unknown'
            }
            return data
        else:
            print(f"❌ Gagal beli: {resp.status_code} - {resp.text}")
            return None
    except Exception as e:
        print(f"Error buy: {e}")
        return None

def sell_token(token_mint: str, percentage: float = 100):
    try:
        print(f"💰 Jual {percentage}% {token_mint}...")
        payload = {
            "action": "sell",
            "mint": token_mint,
            "amount": percentage,
            "denominatedInSol": "false",
            "slippage": 15,
            "priorityFee": 0.003,
            "pool": "pump"
        }
        resp = requests.post("https://pumpapi.fun/api/trade", json=payload,
                             headers={"Content-Type": "application/json"}, timeout=15)
        if resp.ok:
            data = resp.json()
            print(f"✅ Sukses jual!")
            if token_mint in active_trades:
                del active_trades[token_mint]
            return data
        else:
            print(f"❌ Gagal jual: {resp.status_code} - {resp.text}")
            return None
    except Exception as e:
        print(f"Error sell: {e}")
        return None

# ======================= MONITOR HARGA & AUTO-JUAL =======================
async def price_monitor_job(context: ContextTypes.DEFAULT_TYPE):
    global active_trades, auto_trade_enabled
    # Cek saldo, berhenti total jika di bawah batas aman
    try:
        balance_resp = requests.post("https://api.mainnet-beta.solana.com",
            json={"jsonrpc":"2.0","id":1,"method":"getBalance","params":[str(wallet.pubkey())]})
        if balance_resp.ok:
            lamports = balance_resp.json().get('result', {}).get('value', 0)
            sol_balance = lamports / 1_000_000_000
            if sol_balance <= MIN_BALANCE_SOL:
                auto_trade_enabled = False
                if user_chat_id:
                    await context.bot.send_message(chat_id=user_chat_id,
                        text=f"🛑 MODAL MINIMUM TERCAPAI ({sol_balance:.3f} SOL). AUTO-TRADE DIMATIKAN.")
                return
    except:
        pass

    if not active_trades:
        return

    for token_mint in list(active_trades.keys()):
        try:
            trade = active_trades[token_mint]
            resp = requests.get(f"{DEXSCREENER_API}/tokens/{token_mint}", timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                pairs = data.get('pairs', [])
                if pairs:
                    current_price_usd = float(pairs[0].get('priceUsd', 0))
                    if current_price_usd <= 0:
                        continue
                    buy_price_usd_est = trade['buy_price_sol'] * 150
                    if buy_price_usd_est <= 0:
                        continue
                    price_change = ((current_price_usd - buy_price_usd_est) / buy_price_usd_est) * 100

                    if price_change >= TAKE_PROFIT_PERCENT:
                        print(f"🎯 Take Profit {price_change:.1f}% untuk {token_mint}")
                        sell_token(token_mint)
                        if user_chat_id:
                            await context.bot.send_message(chat_id=user_chat_id,
                                text=f"🎯 TAKE PROFIT {price_change:.1f}%\nToken: {trade['name']}\nSaldo +{0.005*(price_change/100):.3f} SOL")
                    elif price_change <= -STOP_LOSS_PERCENT:
                        print(f"🛑 Stop Loss {price_change:.1f}% untuk {token_mint}")
                        sell_token(token_mint)
                        if user_chat_id:
                            await context.bot.send_message(chat_id=user_chat_id,
                                text=f"🛑 STOP LOSS {price_change:.1f}%\nToken: {trade['name']}")
        except Exception as e:
            print(f"Error monitoring {token_mint}: {e}")

# ======================= WEBSOCKET PUMP.FUN =======================
def on_message(ws, message):
    global auto_trade_enabled, user_chat_id
    try:
        data = json.loads(message)
        if data.get("method") == "createEventNotification":
            coin = data["result"]
            mint = coin["mint"]
            name = coin.get("name", "Unknown")
            symbol = coin.get("symbol", "???")

            print(f"\n🚀 Token Baru: {name} (${symbol}) | {mint}")

            if auto_trade_enabled and len(active_trades) < MAX_ACTIVE_TRADES:
                time.sleep(5)
                token_data = fetch_token_data(mint)
                if token_data:
                    print(f"✅ Lolos filter: Likuiditas ${token_data['liquidity']:.2f}")
                    buy_result = buy_token(mint, MAX_BUY_SOL)
                    if buy_result and user_chat_id:
                        asyncio.run(send_telegram_notif(user_chat_id,
                            f"🤖 AUTO-BUY\n{name} (${symbol})\nLikuiditas: ${token_data['liquidity']:.2f}\nVolume 24j: ${token_data['volume_24h']:.2f}\nMint: {mint}"))
                else:
                    print(f"❌ Token tidak memenuhi filter")
    except Exception as e:
        print(f"Error WS: {e}")

def on_error(ws, error):
    print(f"❌ WS Error: {error}")

def on_close(ws, close_status_code, close_msg):
    print("🔌 WebSocket putus... reconnect 10 detik")
    time.sleep(10)
    start_websocket()

def on_open(ws):
    print("🔗 Terhubung ke Pump.fun WS!")
    ws.send(json.dumps({
        "method": "pumpFunCreateEventSubscribe",
        "params": {"eventType": "coin", "referenceId": "mini-bot"}
    }))

def start_websocket():
    ws = websocket.WebSocketApp(PUMPFUN_WS_URL,
                                on_message=on_message,
                                on_error=on_error,
                                on_close=on_close,
                                on_open=on_open)
    wst = threading.Thread(target=ws.run_forever)
    wst.daemon = True
    wst.start()

# ======================= NOTIFIKASI TELEGRAM =======================
async def send_telegram_notif(chat_id, text):
    from telegram import Bot
    bot = Bot(token=TELE_TOKEN)
    await bot.send_message(chat_id=chat_id, text=text)

# ======================= HANDLER TELEGRAM =======================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global user_chat_id
    user_chat_id = update.message.chat_id
    await update.message.reply_text(
        "🐹 **PumpFun Mini Bot - Modal 0.03 SOL**\n\n"
        "Auto-trade AKTIF dengan pengaman ketat.\n"
        "Maks beli: 0.005 SOL per koin.\n\n"
        "/status - Cek kondisi bot\n"
        "/positions - Lihat posisi aktif\n"
        "/autotrade off - Matikan auto-trade",
        parse_mode="Markdown"
    )

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global auto_trade_enabled, user_chat_id
    user_chat_id = update.message.chat_id
    status_text = f"Auto-Trade: {'✅ ON' if auto_trade_enabled else '❌ OFF'}\n"
    status_text += f"Posisi Aktif: {len(active_trades)}/{MAX_ACTIVE_TRADES}\n"
    status_text += f"Target Cuan: {TAKE_PROFIT_PERCENT}% | Rugi Max: {STOP_LOSS_PERCENT}%\n"
    status_text += f"Proteksi Modal: Berhenti jika saldo <= {MIN_BALANCE_SOL} SOL"
    await update.message.reply_text(status_text)

async def positions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not active_trades:
        await update.message.reply_text("Tidak ada posisi aktif.")
        return
    text = "📊 **Posisi Mini:**\n"
    for mint, trade in active_trades.items():
        text += f"• {trade['name']}\n  Mint: {mint[:10]}...\n  Beli: {trade['buy_price_sol']} SOL\n\n"
    await update.message.reply_text(text, parse_mode="Markdown")

async def toggle_autotrade(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global auto_trade_enabled
    if context.args and context.args[0].lower() == 'off':
        auto_trade_enabled = False
        await update.message.reply_text("❌ Auto-trade dimatikan.")
    else:
        auto_trade_enabled = True
        await update.message.reply_text("✅ Auto-trade diaktifkan.")

# ======================= MAIN =======================
def main():
    if not TELE_TOKEN or not PRIVATE_KEY:
        raise ValueError("Set TELE_TOKEN dan SOLANA_PRIVATE_KEY dulu.")

    # Wallet
    global wallet
    from solders.keypair import Keypair
    wallet = Keypair.from_base58_string(PRIVATE_KEY)

    print("🚀 Mulai WebSocket Pump.fun...")
    start_websocket()

    application = Application.builder().token(TELE_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("positions", positions))
    application.add_handler(CommandHandler("autotrade", toggle_autotrade))

    job_queue = application.job_queue
    if job_queue:
        job_queue.run_repeating(price_monitor_job, interval=30, first=10)

    print("🤖 Bot Telegram berjalan...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
