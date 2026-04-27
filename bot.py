import os
import json
import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from solders.keypair import Keypair
from solana.rpc.api import Client

# ========== AMBIL DATA RAHASIA ==========
TELE_TOKEN = os.environ['TELE_TOKEN']
PRIVATE_KEY = os.environ['SOLANA_PRIVATE_KEY']
RPC_URL = "https://api.mainnet-beta.solana.com"
PUMPFUN_API = "https://pumpapi.fun/api"  # API tidak resmi Pump.fun
DEXSCREENER_API = "https://api.dexscreener.com/latest/dex"

# Setup dompet dan koneksi Solana
wallet = Keypair.from_base58_string(PRIVATE_KEY)
sol_client = Client(RPC_URL)

# ========== FUNGSI CEK TOKEN ==========
def fetch_token_data(token_address):
    """Ambil data dari DexScreener & Axiom trending."""
    # Cek DexScreener
    resp = requests.get(f"{DEXSCREENER_API}/tokens/{token_address}")
    if resp.status_code != 200:
        return None
    data = resp.json()
    pairs = data.get('pairs', [])
    if not pairs:
        return None
    pair = pairs[0]
    
    # Cek apakah token ada di trending Axiom (bisa dilewati)
    try:
        trend = requests.get("https://axiom.trade/api/trending-tokens")
        axiom_trending = [t['token_address'] for t in trend.json()[:50]]
    except:
        axiom_trending = []
    
    return {
        'liquidity': pair.get('liquidity', {}).get('usd', 0),
        'volume_24h': pair.get('volume', {}).get('h24', 0),
        'volume_1h': pair.get('volume', {}).get('h1', 0),
        'fdv': pair.get('fdv', 0),
        'priceChange1h': pair.get('priceChange', {}).get('h1', 0),
        'name': pair.get('baseToken', {}).get('name', 'Token'),
        'is_trending': token_address in axiom_trending
    }

def analyze_token(token_address):
    """Logika pengambilan keputusan berdasarkan FAKTA."""
    data = fetch_token_data(token_address)
    if not data:
        return "GAGAL mengambil data token. Pastikan alamat benar."
    
    # SYARAT BELI (bisa kamu sesuaikan)
    if data['liquidity'] < 50000:
        return "TIDAK BELI → Likuiditas di bawah $50.000"
    if data['volume_1h'] < data['volume_24h'] / 12:  # asumsi volume harus di atas rata2 2 jam
        return "TIDAK BELI → Volume 1 jam belum naik signifikan"
    if data['fdv'] > 10_000_000 and data['liquidity'] < 100_000:
        return "TIDAK BELI → Terlalu berisiko (potensi honeypot)"
    
    # Jika semua syarat terpenuhi
    return "BELI"

def execute_buy(token_address, amount_sol=0.05):
    """Beli token di Pump.fun via API pihak ketiga."""
    payload = {
        "action": "buy",
        "mint": token_address,
        "amount": amount_sol,
        "denominatedInSol": "true",
        "slippage": 10,
        "priorityFee": 0.002,
        "pool": "pump"
    }
    resp = requests.post(f"{PUMPFUN_API}/trade", json=payload,
                         headers={"Content-Type": "application/json"})
    return resp.json()

# ========== PERINTAH TELEGRAM ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 **PumpFun AI Scout** siap!\n\n"
        "/scan <alamat_token> → Analisis token\n"
        "/buy <alamat_token> → Beli otomatis jika layak",
        parse_mode="Markdown"
    )

async def scan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Ketik /scan <alamat_token>")
        return
    token = context.args[0]
    hasil = analyze_token(token)
    await update.message.reply_text(f"📊 Hasil analisis: *{hasil}*", parse_mode="Markdown")

async def buy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Ketik /buy <alamat_token>")
        return
    token = context.args[0]
    hasil = analyze_token(token)
    if "BELI" in hasil:
        await update.message.reply_text(f"✅ Token layak! Membeli 0.05 SOL...")
        transaksi = execute_buy(token)
        await update.message.reply_text(
            f"🧾 Hasil: ```\n{json.dumps(transaksi, indent=2)[:400]}\n```",
            parse_mode="MarkdownV2"
        )
    else:
        await update.message.reply_text(f"❌ Tidak jadi beli. Alasan: {hasil}")

# ========== MAIN ==========
def main():
    app = Application.builder().token(TELE_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("scan", scan_cmd))
    app.add_handler(CommandHandler("buy", buy_cmd))
    print("Bot jalan...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
