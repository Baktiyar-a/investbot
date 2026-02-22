import os
import json
from flask import Flask, request
from telegram import Update
from bot import app, init_db

# Инициализируем Flask
server = Flask(__name__)

# Секретный путь для вебхука (рекомендуется использовать токен в пути)
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

@server.route('/', methods=['POST'])
async def webhook():
    if request.method == "POST":
        update = Update.de_json(request.get_json(force=True), app.bot)
        # Инициализируем БД при первом запросе (на Vercel это ок для serverless)
        init_db()
        await app.process_update(update)
        return "OK", 200
    return "Invalid Method", 405

@server.route('/health', methods=['GET'])
def health():
    return "OK", 200

# Для локального запуска если нужно
if __name__ == "__main__":
    server.run(port=5000)
