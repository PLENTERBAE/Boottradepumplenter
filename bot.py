import os, time, json, requests, asyncio, threading, websocket
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ======================= KONFIGURASI UTAMA =======================
TELE_TOKEN = "8736375550:AAG1aggvawlUcOxyWaZVb2eDs7eSyEXLsW0"
PRIVATE_KEY = "5KUyHXMKCRqBZ9WXL47qBqMmLGPgidgDLk9xW5daMGdtU1gtc8zG7ajvjegAXbaSi6CXw1S4GW2NvWfiZibKntVn"

# ======================= STRATEGI MODAL KECIL =======================
MIN_DEV_BUY_SOL = 3              # Developer harus beli minimal 3 SOL
MAX_BUY_SOL = 0.005              # Jatah beli per koin (0.005 SOL)
TAKE_PROFIT_PERCENT = 30         # Jual kalau naik 30%
STOP_LOSS_PERCENT = 15           # Jual kalau turun 15%
MAX_ACTIVE_TRADES = 2            # Maksimal pegang 2 koin sekaligus
DARURAT_SELL_MINUTES = 10        # Jual paksa kalau harga tidak muncul setelah 10 menit
SLIPPAGE_BUY = 20                # Toleransi selisih harga saat beli
SLIPPAGE_SELL = 20               # Toleransi selisih harga saat jual
PRIORITY_FEE = 0.005             # Tip prioritas agar transaksi cepat
LAPORAN_INTERVAL = 10            # Kirim laporan ringkasan setiap 10 siklus (5 menit)

active_trades = {}
user_chat_id = None
auto_trade_enabled = True
application = None
scan_count = 0                   # Penghitung siklus untuk laporan berkala

DEXSCREENER_API = "https://api.dexscreener.com/latest/dex"
PUMPFUN_TRADE_API = "https://pumpapi.fun/api/trade"
PUMPPORTAL_WS_URL = "wss://pumpportal.fun/api/data"

print("🦅 AXIOM SNIPER FINAL - Modal Kecil 0.03 SOL")

# ======================= TELINGA SUPER (WEBSOCKET PUMPPORTAL) =======================
def on_message(ws, message):
    global auto_trade_enabled, active_trades, user_chat_id, application
    try:
        data = json.loads(message)
        if "txType" not in data or data["txType"] != "create":
            return

        token_address = data.get("mint")
        if not token_address:
            return

        name = data.get("name", "Unknown")
        symbol = data.get("symbol", "??")
        initial_buy_sol = float(data.get("initialBuy", 0))

        # Filter: developer harus serius
        if initial_buy_sol < MIN_DEV_BUY_SOL:
            return

        if token_address in active_trades:
            return

        # Notifikasi koin baru
        if user_chat_id and application:
            asyncio.run(application.bot.send_message(
                chat_id=user_chat_id,
                text=f"⚡ **Koin Baru Terdeteksi!**\n{name} (${symbol})\nDeveloper Beli: {initial_buy_sol:.2f} SOL\n`{token_address}`",
                parse_mode="Markdown"
            ))

        if not auto_trade_enabled:
            if user_chat_id and application:
                asyncio.run(application.bot.send_message(
                    chat_id=user_chat_id,
                    text="⏸️ Auto-trade OFF, tidak membeli."
                ))
            return

        if len(active_trades) >= MAX_ACTIVE_TRADES:
            if user_chat_id and application:
                asyncio.run(application.bot.send_message(
                    chat_id=user_chat_id,
                    text=f"📦 Posisi penuh ({MAX_ACTIVE_TRADES}/{MAX_ACTIVE_TRADES}), tidak membeli."
                ))
            return

        # EKSEKUSI BELI
        if user_chat_id and application:
            asyncio.run(application.bot.send_message(
                chat_id=user_chat_id,
                text=f"🛒 Membeli {name}...",
                parse_mode="Markdown"
            ))

        buy_result = buy_token(token_address, MAX_BUY_SOL)
        if buy_result:
            active_trades[token_address] = {
                'buy_price_sol': MAX_BUY_SOL,
                'buy_time': time.time(),
                'name': name,
                'symbol': symbol
            }
            if user_chat_id and application:
                asyncio.run(application.bot.send_message(
                    chat_id=user_chat_id,
                    text=f"✅ **AUTO-BUY BERHASIL**\n{name} (${symbol})\nJumlah: {MAX_BUY_SOL} SOL\n`{token_address}`",
                    parse_mode="Markdown"
                ))
        else:
            if user_chat_id and application:
                asyncio.run(application.bot.send_message(
                    chat_id=user_chat_id,
                    text=f"❌ Gagal membeli {name}. Cek saldo SOL."
                ))

    except Exception as e:
        print(f"WebSocket error: {e}")

def on_error(ws, error):
    print(f"❌ WS Error: {error}")

def on_close(ws, status, msg):
    print("🔁 WS putus, reconnect 3 detik...")
    time.sleep(3)
    start_websocket()

def on_open(ws):
    print("🔗 Terhubung ke PumpPortal!")
    ws.send(json.dumps({"method": "subscribeNewToken"}))
    print("   📡 Mendengarkan token baru...")

def start_websocket():
    ws = websocket.WebSocketApp(PUMPPORTAL_WS_URL, on_message=on_message,
                                on_error=on_error, on_close=on_close, on_open=on_open)
    t = threading.Thread(target=ws.run_forever, daemon=True)
    t.start()

# ======================= EKSEKUSI TRADE =======================
def buy_token(mint, sol_amount):
    payload = {
        "action": "buy", "mint": mint, "amount": sol_amount,
        "denominatedInSol": "true", "slippage": SLIPPAGE_BUY,
        "priorityFee": PRIORITY_FEE, "pool": "pump"
    }
    try:
        resp = requests.post(PUMPFUN_TRADE_API, json=payload, timeout=20)
        if resp.ok: return resp.json()
    except: pass
    return None

def sell_token(mint, pct=100):
    payload = {
        "action": "sell", "mint": mint, "amount": pct,
        "denominatedInSol": "false", "slippage": SLIPPAGE_SELL,
        "priorityFee": PRIORITY_FEE, "pool": "pump"
    }
    try:
        resp = requests.post(PUMPFUN_TRADE_API, json=payload, timeout=20)
        if resp.ok:
            if mint in active_trades: del active_trades[mint]
            return resp.json()
    except: pass
    return None

# ======================= MONITOR POSISI (TP/SL + DARURAT) =======================
async def monitor_positions(context):
    global active_trades, user_chat_id
    for mint in list(active_trades.keys()):
        trade = active_trades[mint]
        age_seconds = time.time() - trade['buy_time']
        try:
            resp = requests.get(f"{DEXSCREENER_API}/tokens/{mint}", timeout=10)
            if resp.status_code != 200 or not resp.json().get('pairs'):
                # HARGA TIDAK TERSEDIA → cek darurat
                if age_seconds > DARURAT_SELL_MINUTES * 60:
                    sell_token(mint)
                    if user_chat_id:
                        await context.bot.send_message(
                            chat_id=user_chat_id,
                            text=f"⏰ **AUTO-SELL DARURAT**\nToken: {trade['name']}\nAlasan: Harga tidak muncul setelah {DARURAT_SELL_MINUTES} menit."
                        )
                continue

            pairs = resp.json().get('pairs', [])
            if not pairs: continue
            price = float(pairs[0].get('priceUsd', 0))
            if price <= 0: continue

            buy_price_est = trade['buy_price_sol'] * 150
            change = ((price - buy_price_est) / buy_price_est) * 100

            if change >= TAKE_PROFIT_PERCENT:
                sell_token(mint)
                if user_chat_id:
                    await context.bot.send_message(chat_id=user_chat_id,
                        text=f"🎯 **TAKE PROFIT** {change:.1f}%\nToken: {trade['name']}\nKeuntungan: +{MAX_BUY_SOL * (TAKE_PROFIT_PERCENT/100):.4f} SOL")
            elif change <= -STOP_LOSS_PERCENT:
                sell_token(mint)
                if user_chat_id:
                    await context.bot.send_message(chat_id=user_chat_id,
                        text=f"🛑 **STOP LOSS** {change:.1f}%\nToken: {trade['name']}")
        except: pass

# ======================= LAPORAN BERKALA =======================
async def laporan_berkala(context):
    global active_trades, user_chat_id, scan_count, auto_trade_enabled
    scan_count += 1
    if scan_count % LAPORAN_INTERVAL == 0 and user_chat_id:
        posisi = len(active_trades)
        status_text = f"📊 **Laporan Berkala**\nAuto-Trade: {'✅ ON' if auto_trade_enabled else '❌ OFF'}\nPosisi Aktif: {posisi}/{MAX_ACTIVE_TRADES}\n"
        if active_trades:
            for m, t in active_trades.items():
                umur = int((time.time() - t['buy_time']) / 60)
                status_text += f"• {t['name']}: {umur} menit\n"
        else:
            status_text += "Belum ada posisi.\n"
        status_text += f"Target: +{TAKE_PROFIT_PERCENT}% / SL: -{STOP_LOSS_PERCENT}%"
        await context.bot.send_message(chat_id=user_chat_id, text=status_text, parse_mode="Markdown")

# ======================= HANDLER TELEGRAM =======================
async def start(update, context):
    global user_chat_id
    user_chat_id = update.message.chat_id
    await update.message.reply_text(
        "🦅 **AXIOM SNIPER FINAL**\n\n"
        "Mendeteksi koin baru langsung dari Pump.fun.\n"
        f"Filter: Developer beli ≥ {MIN_DEV_BUY_SOL} SOL\n"
        f"Beli: {MAX_BUY_SOL} SOL per koin\n"
        f"TP: +{TAKE_PROFIT_PERCENT}% | SL: -{STOP_LOSS_PERCENT}%\n\n"
        "/status - Cek status\n"
        "/positions - Posisi aktif\n"
        "/autotrade off - Matikan auto-trade",
        parse_mode="Markdown"
    )

async def status(update, context):
    posisi = len(active_trades)
    modal_terpakai = posisi * (MAX_BUY_SOL + PRIORITY_FEE)
    text = f"Auto-Trade: {'✅ ON' if auto_trade_enabled else '❌ OFF'}\n"
    text += f"Posisi: {posisi}/{MAX_ACTIVE_TRADES}\n"
    text += f"Modal Terpakai: {modal_terpakai:.3f} SOL\n"
    text += f"TP: +{TAKE_PROFIT_PERCENT}% | SL: -{STOP_LOSS_PERCENT}%\n"
    text += f"Darurat Sell: {DARURAT_SELL_MINUTES} menit\n"
    text += f"Filter Dev Buy: ≥ {MIN_DEV_BUY_SOL} SOL"
    await update.message.reply_text(text)

async def positions(update, context):
    if not active_trades:
        await update.message.reply_text("📭 Tidak ada posisi aktif.")
        return
    msg = "📊 **Posisi Aktif:**\n"
    for m, t in active_trades.items():
        umur = int((time.time() - t['buy_time']) / 60)
        msg += f"• {t['name']} (${t.get('symbol', '?'))}\n  Umur: {umur} menit\n  Beli: {t['buy_price_sol']} SOL\n  `{m}`\n\n"
    await update.message.reply_text(msg, parse_mode="Markdown")

async def toggle_autotrade(update, context):
    global auto_trade_enabled
    if context.args and context.args[0].lower() == 'off':
        auto_trade_enabled = False
        await update.message.reply_text("❌ Auto-trade DIMATIKAN.")
    else:
        auto_trade_enabled = True
        await update.message.reply_text("✅ Auto-trade DIAKTIFKAN.")

# ======================= MAIN =======================
def main():
    global application
    application = Application.builder().token(TELE_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("positions", positions))
    application.add_handler(CommandHandler("autotrade", toggle_autotrade))

    job_queue = application.job_queue
    if job_queue:
        job_queue.run_repeating(monitor_positions, interval=30, first=15)
        job_queue.run_repeating(laporan_berkala, interval=30, first=30)

    print("🚀 Menyalakan PumpPortal WebSocket...")
    start_websocket()

    print("🤖 AXIOM SNIPER FINAL SIAP!")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
