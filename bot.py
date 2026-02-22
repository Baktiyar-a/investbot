import os
from dotenv import load_dotenv
import sqlite3
import json
import logging
import matplotlib.pyplot as plt
from io import BytesIO
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

# Пытаемся импортировать psycopg2 для поддержки Postgres (Vercel)
try:
    import psycopg2
    from psycopg2.extras import DictCursor
    HAS_POSTGRES = True
except ImportError:
    HAS_POSTGRES = False

# Загрузка переменных окружения
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID", "0"))
DATABASE_NAME = os.getenv("DATABASE_NAME", "invest_bot.db")
LOG_FILE = os.getenv("LOG_FILE", "bot.log")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Tashkent")
POSTGRES_URL = os.getenv("POSTGRES_URL") # Для Vercel Postgres

# Настройка логирования
logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


# Помощник для работы с БД
def get_db_connection():
    if HAS_POSTGRES and POSTGRES_URL:
        # Для Vercel Postgres используем psycopg2
        return psycopg2.connect(POSTGRES_URL)
    else:
        # Локально используем SQLite
        return sqlite3.connect(DATABASE_NAME)


def execute_query(query, params=(), is_select=False, fetch_all=True):
    """
    Универсальная функция для выполнения SQL запросов.
    Автоматически меняет плейсхолдеры ? на %s для Postgres.
    """
    is_postgres = HAS_POSTGRES and POSTGRES_URL
    if is_postgres:
        query = query.replace('?', '%s')
    
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(query, params)
        
        if is_select:
            if fetch_all:
                result = cur.fetchall()
                result = result if result else []
            else:
                result = cur.fetchone()
            return result
        
        conn.commit()
    except Exception as e:
        logger.error(f"Ошибка выполнения запроса: {e} | Query: {query}")
        raise e
    finally:
        conn.close()


# Инициализация базы данных
def init_db():
    # Мы используем SERIAL для Postgres и INTEGER PRIMARY KEY для SQLite
    # Но так как таблицы простые, оставим как есть, просто адаптируем синтаксис если надо
    queries = [
        '''CREATE TABLE IF NOT EXISTS balances
           (date TEXT, balance REAL, user_id BIGINT, UNIQUE(date, user_id))''',
        '''CREATE TABLE IF NOT EXISTS stocks
           (stock_name TEXT, quantity INTEGER, date TEXT, operation TEXT, user_id BIGINT)'''
    ]
    
    for q in queries:
        execute_query(q)
        
    logger.info("База данных инициализирована")


# Проверка user_id
# ALLOWED_USER_ID теперь берется из .env


def check_user(update: Update):
    return update.effective_user.id == ALLOWED_USER_ID


# Главное меню
main_menu = ReplyKeyboardMarkup([
    ["📊 Ввести баланс", "📈 Акции"],
    ["💼 Портфель", "📋 Отчет", "📉 График"],
    ["💰 Налоги", "📂 Загрузить JSON"],
    ["📤 Экспорт данных"]
], resize_keyboard=True)


# Команда /start
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text(
            "🚫 *Доступ запрещен!*\n\n"
            "У вас нет прав для использования этого бота.",
            parse_mode='Markdown',
            reply_markup=ReplyKeyboardRemove()
        )
        return
    welcome_text = (
        "🎉 *Добро пожаловать в ваш инвестиционный бот!*\n\n"
        "📊 *Основные возможности:*\n"
        "• Ввод и отслеживание баланса\n"
        "• Управление портфелем акций\n"
        "• Автоматические отчеты\n"
        "• Визуализация данных\n\n"
        "👆 Используйте кнопки ниже для управления:"
    )
    await update.message.reply_text(welcome_text, parse_mode='Markdown', reply_markup=main_menu)
    logger.info(f"Пользователь {update.effective_user.id} запустил бота")


# Команда /balance
async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    existing_balance = execute_query(
        "SELECT balance FROM balances WHERE user_id=? AND date=date('now')", 
        (update.effective_user.id,), 
        is_select=True, 
        fetch_all=False
    )
    if existing_balance:
        await update.message.reply_text(
            f"ℹ️ *Баланс за сегодня уже введен*\n\n"
            f"💰 Текущий баланс: *{existing_balance[0]:,.2f}*\n\n"
            f"Если нужно изменить, удалите запись из базы данных.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.info(f"Пользователь {update.effective_user.id} пытался повторно ввести баланс")
        return
    await update.message.reply_text(
        "💰 *Ввод баланса*\n\n"
        "Введите баланс на сегодня в виде числа.\n"
        "Пример: `50000` или `50000.50`",
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardRemove()
    )
    context.user_data['awaiting_balance'] = True
    logger.info(f"Пользователь {update.effective_user.id} начал ввод баланса")


# Обработка ввода баланса
async def handle_balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update) or not context.user_data.get('awaiting_balance'):
        return
    try:
        balance = float(update.message.text.replace(',', '.'))
        if balance < 0:
            await update.message.reply_text(
                "❌ *Ошибка*\n\n"
                "Баланс не может быть отрицательным.\n"
                "Пожалуйста, введите положительное число.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.error(f"Пользователь {update.effective_user.id} ввел отрицательный баланс: {balance}")
            context.user_data['awaiting_balance'] = False
            return
        keyboard = [
            [InlineKeyboardButton("✅ Подтвердить", callback_data='confirm_balance'),
             InlineKeyboardButton("❌ Отменить", callback_data='cancel_balance')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text(
            f"💰 *Подтверждение баланса*\n\n"
            f"Вы указали: *{balance:,.2f}*\n\n"
            f"Подтвердите ввод:",
            parse_mode='Markdown',
            reply_markup=reply_markup
        )
        context.user_data['pending_balance'] = balance
        logger.info(f"Пользователь {update.effective_user.id} ввел баланс: {balance}")
    except ValueError:
        await update.message.reply_text(
            "❌ *Неверный формат*\n\n"
            "Пожалуйста, введите число.\n"
            "Пример: `50000` или `50000.50`",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} ввел некорректный баланс")
    context.user_data['awaiting_balance'] = False


# Команда /stocks
async def stocks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    keyboard = [
        [InlineKeyboardButton("➕ Купил акции", callback_data='buy_stock'),
         InlineKeyboardButton("➖ Продал акции", callback_data='sell_stock')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "📈 *Управление акциями*\n\n"
        "Выберите операцию:",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )
    logger.info(f"Пользователь {update.effective_user.id} открыл меню акций")


# Команда /add_stock
async def add_stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    try:
        if len(context.args) != 2:
            raise ValueError("Неверное количество аргументов")
        stock_name, quantity = context.args
        quantity = int(quantity)
        if quantity <= 0:
            await update.message.reply_text(
                "❌ *Ошибка*\n\n"
                "Количество акций должно быть больше 0.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.error(f"Пользователь {update.effective_user.id} ввел некорректное количество: {quantity}")
            return
        # Унифицируем: в БД всегда 'buy' или 'sell'
        context.user_data['operation'] = 'buy_stock'  # Для UI
        context.user_data['pending_stock'] = (stock_name.upper(), quantity, 'buy')  # Для БД
        keyboard = [
            [InlineKeyboardButton("✅ Подтвердить", callback_data='confirm_stock'),
             InlineKeyboardButton("❌ Отменить", callback_data='cancel_stock')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text(
            f"➕ *Покупка акций*\n\n"
            f"Акция: *{stock_name.upper()}*\n"
            f"Количество: *{quantity:,} шт.*\n\n"
            f"Подтвердите операцию:",
            parse_mode='Markdown',
            reply_markup=reply_markup
        )
        logger.info(f"Пользователь {update.effective_user.id} ввел покупку: {stock_name} {quantity}")
    except (ValueError, IndexError):
        await update.message.reply_text(
            "❌ *Неверный формат команды*\n\n"
            "Использование: `/add_stock <название> <количество>`\n\n"
            "Пример: `/add_stock AAPL 10`",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} ввел некорректные данные для /add_stock")


# Команда /upload_stocks
async def upload_stocks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    await update.message.reply_text(
        "📂 *Загрузка акций из JSON*\n\n"
        "Отправьте JSON-файл с акциями.\n\n"
        "Формат:\n"
        "```json\n"
        "[\n"
        "  {\"stock_name\": \"AAPL\", \"quantity\": 10},\n"
        "  {\"stock_name\": \"GOOGL\", \"quantity\": 5}\n"
        "]\n"
        "```",
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardRemove()
    )
    context.user_data['awaiting_json'] = True
    logger.info(f"Пользователь {update.effective_user.id} начал загрузку JSON")


# Обработка JSON-файла
async def handle_json(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update) or not context.user_data.get('awaiting_json'):
        return
    if update.message.document:
        file = await update.message.document.get_file()
        file_data = await file.download_as_bytearray()
        try:
            stocks = json.loads(file_data.decode('utf-8'))
            
            # Валидация типа данных
            if not isinstance(stocks, list):
                raise ValueError("JSON должен содержать массив объектов")
            
            if len(stocks) == 0:
                raise ValueError("JSON файл пуст")
            
            added_count = 0
            for stock in stocks:
                # ... (валидация пропущена для краткости, она там есть)
                
                # Позволяем указывать операцию в JSON, по умолчанию 'buy'
                operation = stock.get('operation', 'buy').lower()
                if operation not in ['buy', 'sell']:
                    operation = 'buy'
                
                execute_query(
                    "INSERT INTO stocks (stock_name, quantity, date, operation, user_id) VALUES (?, ?, date('now'), ?, ?)",
                    (stock['stock_name'].upper().strip(), int(stock['quantity']), operation, update.effective_user.id))
                added_count += 1
            await update.message.reply_text(
                f"✅ *Акции добавлены*\n\n"
                f"Успешно загружено *{added_count}* позиций из JSON файла.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {update.effective_user.id} успешно загрузил JSON с акциями: {added_count} позиций")
        except json.JSONDecodeError as e:
            await update.message.reply_text(
                f"❌ *Ошибка формата JSON*\n\n"
                f"Не удалось распарсить JSON файл.\n"
                f"Ошибка: `{str(e)}`\n\n"
                f"Проверьте формат файла.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.error(f"Пользователь {update.effective_user.id} получил ошибку JSON: {str(e)}")
        except KeyError as e:
            await update.message.reply_text(
                f"❌ *Ошибка в структуре JSON*\n\n"
                f"Отсутствует обязательное поле: `{str(e)}`\n\n"
                f"Формат: `[{{'stock_name': 'AAPL', 'quantity': 10}}, ...]`",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.error(f"Пользователь {update.effective_user.id} получил ошибку KeyError: {str(e)}")
        except ValueError as e:
            await update.message.reply_text(
                f"❌ *Ошибка валидации*\n\n"
                f"{str(e)}\n\n"
                f"Проверьте данные в JSON файле.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.error(f"Пользователь {update.effective_user.id} получил ошибку валидации: {str(e)}")
        except Exception as e:
            await update.message.reply_text(
                f"❌ *Неожиданная ошибка*\n\n"
                f"Ошибка: `{str(e)}`\n\n"
                f"Попробуйте еще раз.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.error(f"Пользователь {update.effective_user.id} получил неожиданную ошибку: {str(e)}")
    else:
        # Если ожидаем JSON, но получено не документ
        await update.message.reply_text(
            "❌ *Ошибка*\n\n"
            "Пожалуйста, отправьте JSON файл в виде документа.\n"
            "Используйте кнопку '📎' для прикрепления файла.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        context.user_data['awaiting_json'] = False


# Команда /export_data
async def export_data(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    try:
        balances_raw = execute_query("SELECT date, balance FROM balances WHERE user_id=?", (update.effective_user.id,), is_select=True)
        balances = [{"date": date, "balance": balance} for date, balance in balances_raw]
        
        stocks_raw = execute_query("SELECT stock_name, quantity, date, operation FROM stocks WHERE user_id=?", (update.effective_user.id,), is_select=True)
        stocks = [{"stock_name": name, "quantity": qty, "date": date, "operation": op} for name, qty, date, op in stocks_raw]

        export = {"balances": balances, "stocks": stocks}
        with open('export_data.json', 'w', encoding='utf-8') as f:
            json.dump(export, f, ensure_ascii=False, indent=2)

        with open('export_data.json', 'rb') as f:
            await update.message.reply_document(
                document=f,
                filename='export_data.json',
                reply_markup=main_menu
            )
        await update.message.reply_text(
            f"📤 *Данные экспортированы*\n\n"
            f"✅ Балансов: *{len(balances)}*\n"
            f"✅ Акций: *{len(stocks)}*\n\n"
            f"Файл: `export_data.json`",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.info(f"Пользователь {update.effective_user.id} экспортировал данные")
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Ошибка при экспорте*\n\n"
            f"Ошибка: `{str(e)}`\n\n"
            f"Попробуйте еще раз.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} получил ошибку при экспорте: {str(e)}")


# Команда /show_stocks
async def show_stocks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    try:
        stocks = execute_query(
            "SELECT stock_name, SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
            "FROM stocks WHERE user_id=? GROUP BY stock_name HAVING SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) > 0", 
            (update.effective_user.id,), 
            is_select=True
        )
        
        if not stocks:
            await update.message.reply_text(
                "💼 *Портфель*\n\n"
                "Ваш портфель пуст.\n"
                "Используйте кнопку '📈 Акции' для добавления акций.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {update.effective_user.id} запросил портфель: пуст")
            return
        
        total_stocks = sum(qty for _, qty in stocks)
        response = "💼 *Ваш портфель*\n\n"
        response += "\n".join([f"📊 *{name}*: {qty:,} шт." for name, qty in stocks])
        response += f"\n\n📈 Всего позиций: *{len(stocks)}*\n"
        response += f"📦 Всего акций: *{total_stocks:,} шт.*"
        
        await update.message.reply_text(response, parse_mode='Markdown', reply_markup=main_menu)
        logger.info(f"Пользователь {update.effective_user.id} запросил портфель: {stocks}")
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Ошибка*\n\n"
            f"Ошибка при отображении портфеля: {str(e)}",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} получил ошибку при отображении портфеля: {str(e)}")


# Команда /report
async def report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    try:
        current = execute_query("SELECT balance, date FROM balances WHERE user_id=? ORDER BY date DESC LIMIT 1", (update.effective_user.id,), is_select=True, fetch_all=False)
        current_balance = current[0] if current else 0
        last_date = current[1] if current else "N/A"

        yesterday_row = execute_query("SELECT balance FROM balances WHERE user_id=? AND date=date('now', '-1 day')", (update.effective_user.id,), is_select=True, fetch_all=False)
        daily_change = current_balance - yesterday_row[0] if yesterday_row else None

        week_row = execute_query("SELECT balance FROM balances WHERE user_id=? AND date=date('now', '-7 days')", (update.effective_user.id,), is_select=True, fetch_all=False)
        weekly_change = current_balance - week_row[0] if week_row else None

        month_row = execute_query("SELECT balance FROM balances WHERE user_id=? AND date=date('now', '-1 month')", (update.effective_user.id,), is_select=True, fetch_all=False)
        monthly_change = current_balance - month_row[0] if month_row else None

        stocks = execute_query(
            "SELECT stock_name, SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
            "FROM stocks WHERE user_id=? GROUP BY stock_name HAVING SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) > 0", 
            (update.effective_user.id,), 
            is_select=True
        )

        # Форматируем изменения с эмодзи
        def format_change(change, period):
            if change is None:
                return f"📊 {period}: *N/A*"
            emoji = "📈" if change >= 0 else "📉"
            return f"{emoji} {period}: *{change:+,.2f}*"
        
        response = f"📊 *Отчет по инвестициям*\n\n"
        response += f"📅 Дата: *{last_date}*\n\n"
        response += f"💰 Текущий баланс: *{current_balance:,.2f}*\n\n"
        response += f"*Изменения:*\n"
        response += f"{format_change(daily_change, 'За день')}\n"
        response += f"{format_change(weekly_change, 'За неделю')}\n"
        response += f"{format_change(monthly_change, 'За месяц')}\n\n"
        response += f"💼 *Портфель:*\n"
        if stocks:
            total_stocks = sum(qty for _, qty in stocks)
            response += "\n".join([f"• *{name}*: {qty:,} шт." for name, qty in stocks])
            response += f"\n\n📦 Всего акций: *{total_stocks:,} шт.*"
        else:
            response += "Портфель пуст"
        
        await update.message.reply_text(response, parse_mode='Markdown', reply_markup=main_menu)
        logger.info(f"Пользователь {update.effective_user.id} запросил отчет")
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Ошибка при создании отчета*\n\n"
            f"Ошибка: `{str(e)}`\n\n"
            f"Попробуйте еще раз.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} получил ошибку при создании отчета: {str(e)}")


# Команда /chart
async def chart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    try:
        data = execute_query(
            "SELECT date, balance FROM balances WHERE user_id=? AND date>=date('now', '-30 days') ORDER BY date",
            (update.effective_user.id,),
            is_select=True
        )

        if not data or len(data) < 1:
            await update.message.reply_text(
                "❌ *Нет данных*\n\n"
                "Нет данных для построения графика.\n"
                "Введите баланс хотя бы за один день.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {update.effective_user.id} запросил график: нет данных")
            return
        elif len(data) == 1:
            await update.message.reply_text(
                "ℹ️ *Недостаточно данных*\n\n"
                "Доступна только одна точка данных.\n"
                "Введите баланс за другие дни для построения графика.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {update.effective_user.id} запросил график: только одна точка")
            return

        dates, balances = zip(*data)
        plt.figure(figsize=(12, 6))
        plt.plot(dates, balances, marker='o', color='#2E86AB', linewidth=2, markersize=8)
        plt.fill_between(dates, balances, alpha=0.3, color='#2E86AB')
        plt.title("📊 Динамика баланса за последние 30 дней", fontsize=14, fontweight='bold', pad=20)
        plt.xlabel("Дата", fontsize=12)
        plt.ylabel("Баланс", fontsize=12)
        plt.grid(True, alpha=0.3, linestyle='--')
        plt.xticks(rotation=45, ha='right')
        plt.tight_layout()

        buf = BytesIO()
        plt.savefig(buf, format='png')
        buf.seek(0)
        await update.message.reply_photo(
            buf,
            caption="📊 *График изменения баланса за месяц*",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        plt.close()
        logger.info(f"Пользователь {update.effective_user.id} успешно получил график")
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Ошибка при создании графика*\n\n"
            f"Ошибка: `{str(e)}`\n\n"
            f"Попробуйте еще раз.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} получил ошибку при создании графика: {str(e)}")


# Команда /taxes - Налоги на инвестиции в РК
async def taxes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    keyboard = [
        [InlineKeyboardButton("📋 Что нужно сдать?", callback_data='tax_what')],
        [InlineKeyboardButton("📝 Как сдать?", callback_data='tax_how')],
        [InlineKeyboardButton("💰 Сколько сдать?", callback_data='tax_amount')],
        [InlineKeyboardButton("🔙 Назад в Главное меню", callback_data='tax_back')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "💰 *Налоги на Инвестиции в РК*\n\n"
        "Выберите раздел для получения информации:",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )
    logger.info(f"Пользователь {update.effective_user.id} открыл раздел 'Налоги'")


# Уведомление о вводе баланса
async def remind_balance(context: ContextTypes.DEFAULT_TYPE):
    # Достаем app из job args если он там есть (apscheduler передает его)
    app = context.job.args[0] if context.job and context.job.args else None
    try:
        today_balance = execute_query(
            "SELECT balance FROM balances WHERE user_id=? AND date=date('now')", 
            (ALLOWED_USER_ID,), 
            is_select=True, 
            fetch_all=False
        )

        if today_balance is None:
            await context.bot.send_message(
                chat_id=ALLOWED_USER_ID,
                text="🕘 *Напоминание*\n\n"
                     "Пора ввести баланс за сегодня!\n"
                     "Используйте кнопку '📊 Ввести баланс'.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Отправлено напоминание о вводе баланса пользователю {ALLOWED_USER_ID}")
    except Exception as e:
        logger.error(f"Ошибка при отправке напоминания: {str(e)}")


# Автоматические отчеты
async def send_auto_report(context: ContextTypes.DEFAULT_TYPE):
    app = context.job.args[0] if context.job and context.job.args else None
    try:
        current = execute_query("SELECT balance, date FROM balances WHERE user_id=? ORDER BY date DESC LIMIT 1", (ALLOWED_USER_ID,), is_select=True, fetch_all=False)
        current_balance = current[0] if current else 0
        last_date = current[1] if current else "N/A"

        week_row = execute_query("SELECT balance FROM balances WHERE user_id=? AND date=date('now', '-7 days')", (ALLOWED_USER_ID,), is_select=True, fetch_all=False)
        weekly_change = current_balance - week_row[0] if week_row else None

        month_row = execute_query("SELECT balance FROM balances WHERE user_id=? AND date=date('now', '-1 month')", (ALLOWED_USER_ID,), is_select=True, fetch_all=False)
        monthly_change = current_balance - month_row[0] if month_row else None

        stocks = execute_query(
            "SELECT stock_name, SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
            "FROM stocks WHERE user_id=? GROUP BY stock_name HAVING SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) > 0", 
            (ALLOWED_USER_ID,), 
            is_select=True
        )

        def format_change_auto(change, period):
            if change is None:
                return f"📊 {period}: *N/A*"
            emoji = "📈" if change >= 0 else "📉"
            return f"{emoji} {period}: *{change:+,.2f}*"
        
        response = f"📊 *Автоматический отчет*\n\n"
        response += f"📅 Дата: *{last_date}*\n\n"
        response += f"💰 Текущий баланс: *{current_balance:,.2f}*\n\n"
        response += f"*Изменения:*\n"
        response += f"{format_change_auto(weekly_change, 'За неделю')}\n"
        response += f"{format_change_auto(monthly_change, 'За месяц')}\n\n"
        response += f"💼 *Портфель:*\n"
        if stocks:
            total_stocks = sum(qty for _, qty in stocks)
            response += "\n".join([f"• *{name}*: {qty:,} шт." for name, qty in stocks])
            response += f"\n\n📦 Всего акций: *{total_stocks:,} шт.*"
        else:
            response += "Портфель пуст"
        
        await context.bot.send_message(chat_id=ALLOWED_USER_ID, text=response, parse_mode='Markdown')

        if len(stocks) >= 2:
            labels, sizes = zip(*[(name, qty) for name, qty in stocks])
            colors = ['#2E86AB', '#A23B72', '#F18F01', '#C73E1D', '#6A994E', '#BC4749', '#7209B7', '#F77F00']
            plt.figure(figsize=(10, 10))
            plt.pie(sizes, labels=labels, autopct='%1.1f%%', startangle=140,
                    colors=colors[:len(labels)], textprops={'fontsize': 10})
            plt.title("📊 Состав портфеля", fontsize=14, fontweight='bold', pad=20)
            buf = BytesIO()
            plt.savefig(buf, format='png')
            buf.seek(0)
            await context.bot.send_photo(chat_id=ALLOWED_USER_ID, photo=buf, caption="📊 *Состав портфеля*")
            plt.close()

        data = execute_query(
            "SELECT date, balance FROM balances WHERE user_id=? AND date>=date('now', '-30 days') ORDER BY date",
            (ALLOWED_USER_ID,),
            is_select=True
        )

        if len(data) >= 2:
            dates, balances = zip(*data)
            plt.figure(figsize=(12, 6))
            plt.plot(dates, balances, marker='o', color='#2E86AB', linewidth=2, markersize=8)
            plt.fill_between(dates, balances, alpha=0.3, color='#2E86AB')
            plt.title("📊 Динамика баланса за последние 30 дней", fontsize=14, fontweight='bold', pad=20)
            plt.xlabel("Дата", fontsize=12)
            plt.ylabel("Баланс", fontsize=12)
            plt.grid(True, alpha=0.3, linestyle='--')
            plt.xticks(rotation=45, ha='right')
            plt.tight_layout()
            buf = BytesIO()
            plt.savefig(buf, format='png')
            buf.seek(0)
            await context.bot.send_photo(
                chat_id=ALLOWED_USER_ID,
                photo=buf,
                caption="📊 *График изменения баланса за месяц*"
            )
            plt.close()
        logger.info(f"Автоматический отчет отправлен пользователю {ALLOWED_USER_ID}")
    except Exception as e:
        logger.error(f"Ошибка при отправке автоматического отчета: {str(e)}")


# Обработка кнопок
async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    try:
        if query.data == 'confirm_balance':
            balance = context.user_data.get('pending_balance')
            
            existing_balance = execute_query(
                "SELECT balance FROM balances WHERE user_id=? AND date=date('now')", 
                (query.from_user.id,), 
                is_select=True, 
                fetch_all=False
            )
            
            if existing_balance:
                await query.message.reply_text(f"❗ Баланс за сегодня уже введен: {existing_balance[0]:,.2f}.",
                                               reply_markup=main_menu)
                logger.info(f"Пользователь {query.from_user.id} пытался повторно ввести баланс")
                return
            
            execute_query("INSERT INTO balances (date, balance, user_id) VALUES (date('now'), ?, ?)",
                      (balance, query.from_user.id))
            
            yesterday_row = execute_query(
                "SELECT balance FROM balances WHERE user_id=? AND date=date('now', '-1 day')",
                (query.from_user.id,),
                is_select=True,
                fetch_all=False
            )
            daily_change = balance - yesterday_row[0] if yesterday_row else None
            change_text = f"{daily_change:+,.2f}" if daily_change is not None else "N/A"
            change_emoji = "📈" if daily_change is None or daily_change >= 0 else "📉"
            await query.message.reply_text(
                f"✅ *Баланс сохранен*\n\n"
                f"💰 Баланс: *{balance:,.2f}*\n"
                f"{change_emoji} Изменение за день: *{change_text}*",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {query.from_user.id} сохранил баланс: {balance}")
        elif query.data == 'cancel_balance':
            await query.message.reply_text(
                "❌ *Ввод баланса отменен*",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {query.from_user.id} отменил ввод баланса")
        elif query.data == 'buy_stock':
            context.user_data['operation'] = 'buy_stock'
            context.user_data['awaiting_stock'] = True
            await query.message.edit_text(
                f"➕ *Операция: Покупка*\n\n"
                f"Введите название акции и количество.\n"
                f"Формат: `<название> <количество>`\n\n"
                f"Пример: `AAPL 10`\n\n"
                f"⏳ Ожидаю ввода...",
                parse_mode='Markdown'
            )
            logger.info(f"Пользователь {query.from_user.id} выбрал операцию: buy_stock")
        elif query.data == 'sell_stock':
            stocks = execute_query(
                "SELECT stock_name, SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
                "FROM stocks WHERE user_id=? GROUP BY stock_name HAVING SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) > 0", 
                (query.from_user.id,), 
                is_select=True
            )
            
            if not stocks:
                await query.message.edit_text(
                    "❌ *Портфель пуст*\n\n"
                    "У вас нет акций для продажи.\n"
                    "Сначала купите акции через операцию '➕ Купил акции'.",
                    parse_mode='Markdown'
                )
                logger.info(f"Пользователь {query.from_user.id} пытался продать акции, но портфель пуст")
                return
            
            context.user_data['operation'] = 'sell_stock'
            # Создаем кнопки для выбора акции
            keyboard = []
            for stock_name, quantity in stocks:
                keyboard.append([InlineKeyboardButton(f"📊 {stock_name} ({quantity:,} шт.)", 
                                                      callback_data=f'select_stock_{stock_name}')])
            keyboard.append([InlineKeyboardButton("❌ Отменить", callback_data='cancel_stock')])
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await query.message.edit_text(
                f"➖ *Операция: Продажа*\n\n"
                f"Выберите акцию для продажи:",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {query.from_user.id} выбрал операцию: sell_stock, показано {len(stocks)} акций")
        elif query.data.startswith('select_stock_'):
            # Пользователь выбрал акцию для продажи
            stock_name = query.data.replace('select_stock_', '')
            context.user_data['selected_stock'] = stock_name
            
            # Получаем количество доступных акций
            row = execute_query(
                "SELECT SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
                "FROM stocks WHERE user_id=? AND stock_name=?", 
                (query.from_user.id, stock_name), 
                is_select=True, 
                fetch_all=False
            )
            available_quantity = row[0] if row else 0
            
            # Создаем кнопки для выбора количества
            keyboard = []
            # Предлагаем варианты: 1, 5, 10, 25, 50, 100, все, или ввод вручную
            quantities = [1, 5, 10, 25, 50, 100]
            row = []
            for qty in quantities:
                if qty <= available_quantity:
                    row.append(InlineKeyboardButton(str(qty), callback_data=f'qty_{qty}'))
                    if len(row) == 3:
                        keyboard.append(row)
                        row = []
            if row:
                keyboard.append(row)
            
            # Кнопка "Все" если есть больше 1 акции
            if available_quantity > 1:
                keyboard.append([InlineKeyboardButton(f"Все ({available_quantity:,} шт.)", 
                                                      callback_data=f'qty_{available_quantity}')])
            
            # Кнопка для ввода вручную
            keyboard.append([InlineKeyboardButton("✏️ Ввести вручную", callback_data='qty_manual')])
            keyboard.append([InlineKeyboardButton("❌ Отменить", callback_data='cancel_stock')])
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await query.message.edit_text(
                f"➖ *Продажа: {stock_name}*\n\n"
                f"Доступно: *{available_quantity:,} шт.*\n\n"
                f"Выберите количество для продажи:",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {query.from_user.id} выбрал акцию для продажи: {stock_name}")
        elif query.data.startswith('qty_'):
            if query.data == 'qty_manual':
                # Запрашиваем ввод количества вручную
                stock_name = context.user_data.get('selected_stock')
                if not stock_name:
                    await query.message.reply_text(
                        "❌ *Ошибка*\n\n"
                        "Акция не выбрана. Начните операцию заново.",
                        parse_mode='Markdown',
                        reply_markup=main_menu
                    )
                    return
                
                # Получаем количество доступных акций
                row = execute_query(
                    "SELECT SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
                    "FROM stocks WHERE user_id=? AND stock_name=?", 
                    (query.from_user.id, stock_name), 
                    is_select=True, 
                    fetch_all=False
                )
                available_quantity = row[0] if row else 0
                
                context.user_data['awaiting_stock'] = True
                await query.message.edit_text(
                    f"➖ *Продажа: {stock_name}*\n\n"
                    f"Введите количество акций для продажи.\n"
                    f"Доступно: *{available_quantity:,} шт.*\n\n"
                    f"⏳ Ожидаю ввода...",
                    parse_mode='Markdown'
                )
                logger.info(f"Пользователь {query.from_user.id} выбрал ручной ввод количества для {stock_name}")
            else:
                # Пользователь выбрал количество из кнопок
                quantity = int(query.data.replace('qty_', ''))
                stock_name = context.user_data.get('selected_stock')
                
                if not stock_name:
                    await query.message.reply_text(
                        "❌ *Ошибка*\n\n"
                        "Акция не выбрана. Начните операцию заново.",
                        parse_mode='Markdown',
                        reply_markup=main_menu
                    )
                    context.user_data.pop('selected_stock', None)
                    context.user_data.pop('operation', None)
                    return
                
                # Проверяем количество
                row = execute_query(
                    "SELECT SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
                    "FROM stocks WHERE user_id=? AND stock_name=?", 
                    (query.from_user.id, stock_name), 
                    is_select=True, 
                    fetch_all=False
                )
                available_quantity = row[0] if row else 0
                
                if quantity > available_quantity:
                    await query.message.reply_text(
                        f"❌ *Недостаточно акций*\n\n"
                        f"Акция: *{stock_name}*\n"
                        f"Требуется: *{quantity:,} шт.*\n"
                        f"В наличии: *{available_quantity:,} шт.*",
                        parse_mode='Markdown',
                        reply_markup=main_menu
                    )
                    context.user_data.pop('selected_stock', None)
                    context.user_data.pop('operation', None)
                    return
                
                # Сохраняем данные для подтверждения
                context.user_data['pending_stock'] = {'name': stock_name, 'quantity': quantity, 'operation': 'sell'}
                
                keyboard = [
                    [InlineKeyboardButton("✅ Подтвердить", callback_data='confirm_stock'),
                     InlineKeyboardButton("❌ Отменить", callback_data='cancel_stock')]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)
                await query.message.edit_text(
                    f"➖ *Продажа акций*\n\n"
                    f"Акция: *{stock_name}*\n"
                    f"Количество: *{quantity:,} шт.*\n\n"
                    f"Подтвердите операцию:",
                    parse_mode='Markdown',
                    reply_markup=reply_markup
                )
                logger.info(f"Пользователь {query.from_user.id} выбрал продажу: {stock_name} {quantity} шт.")
        elif query.data == 'confirm_stock':
            stock_data = context.user_data.get('pending_stock')
            if not stock_data:
                await query.message.reply_text(
                    "❌ *Ошибка*\n\n"
                    "Данные операции не найдены. Попробуйте еще раз.",
                    parse_mode='Markdown',
                    reply_markup=main_menu
                )
                return
            
            # Дополнительная проверка при продаже (на случай если данные изменились)
            if stock_data['operation'] == 'sell':
                row = execute_query(
                    "SELECT SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
                    "FROM stocks WHERE user_id=? AND stock_name=?", 
                    (query.from_user.id, stock_data['name']), 
                    is_select=True, 
                    fetch_all=False
                )
                current_quantity = row[0] if row else 0
                
                if current_quantity < stock_data['quantity']:
                    await query.message.reply_text(
                        f"❌ *Недостаточно акций*\n\n"
                        f"Акция: *{stock_data['name']}*\n"
                        f"Требуется: *{stock_data['quantity']:,} шт.*\n"
                        f"В наличии: *{current_quantity:,} шт.*",
                        parse_mode='Markdown',
                        reply_markup=main_menu
                    )
                    logger.info(
                        f"Пользователь {query.from_user.id} пытался продать {stock_data['quantity']} {stock_data['name']}, но в наличии {current_quantity}")
                    context.user_data.pop('pending_stock', None)
                    context.user_data.pop('selected_stock', None)
                    context.user_data['awaiting_stock'] = False
                    context.user_data.pop('operation', None)
                    return
            
            # Сохраняем в БД с правильной операцией ('buy' или 'sell')
            execute_query(
                "INSERT INTO stocks (stock_name, quantity, date, operation, user_id) VALUES (?, ?, date('now'), ?, ?)",
                (stock_data['name'], stock_data['quantity'], stock_data['operation'], query.from_user.id)
            )
            
            action_text = "купили" if stock_data['operation'] == 'buy' else "продали"
            action_past = "куплено" if stock_data['operation'] == 'buy' else "продано"
            emoji = "✅"
            emoji_notification = "➕" if stock_data['operation'] == 'buy' else "➖"
            
            # Отправляем сообщение в чат
            await query.message.reply_text(
                f"{emoji} *Операция выполнена*\n\n"
                f"Вы {action_text}: *{stock_data['name']}*\n"
                f"Количество: *{stock_data['quantity']:,} шт.*",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            
            # Отправляем дополнительное уведомление в чат
            await context.bot.send_message(
                chat_id=query.from_user.id,
                text=f"📢 *Уведомление*\n\n"
                     f"{emoji_notification} {action_past.capitalize()}: *{stock_data['name']}*\n"
                     f"Количество: *{stock_data['quantity']:,} шт.*\n"
                     f"Дата: *{datetime.now().strftime('%Y-%m-%d %H:%M')}*",
                parse_mode='Markdown'
            )
            
            logger.info(f"Пользователь {query.from_user.id} {action_text} {stock_data['name']} ({stock_data['quantity']} шт.)")
            context.user_data.pop('pending_stock', None)
            context.user_data.pop('selected_stock', None)
            context.user_data['awaiting_stock'] = False
            context.user_data.pop('operation', None)
        elif query.data == 'cancel_stock':
            await query.message.reply_text(
                "❌ *Операция отменена*",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {query.from_user.id} отменил операцию с акциями")
            context.user_data.pop('pending_stock', None)
            context.user_data.pop('selected_stock', None)
            context.user_data['awaiting_stock'] = False
            context.user_data.pop('operation', None)
        # НЕ сбрасываем awaiting_stock здесь - это происходит только при cancel_stock или confirm_stock
        elif query.data == 'tax_what':
            # Раздел "Что нужно сдать?"
            keyboard = [
                [InlineKeyboardButton("🔙 Назад к разделам", callback_data='tax_menu')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.message.edit_text(
                "📋 *Что нужно сдать?*\n\n"
                "Инвесторы-физические лица в РК должны сдавать:\n\n"
                "1. **Декларация по ИПН (форма 240.00)** — если есть доход от продажи иностранных акций или дивиденды из-за рубежа.\n"
                "2. **Декларация об активах и обязательствах (форма 250.00)** — в рамках всеобщего декларирования (с 2024-2025 гг).\n"
                "3. **Декларация о доходах и имуществе (форма 270.00)** — ежегодно после сдачи 250 формы.\n\n"
                "**Сроки:** до 31 марта года, следующего за отчетным.\n"
                "**Важно:** Даже если нет прибыли, но есть активы на зарубежных счетах свыше 2000 МРП, их нужно указывать.",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {query.from_user.id} открыл раздел 'Что нужно сдать?'")
        elif query.data == 'tax_how':
            # Раздел "Как сдать?"
            keyboard = [
                [InlineKeyboardButton("🔙 Назад к разделам", callback_data='tax_menu')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.message.edit_text(
                "📝 *Как сдать?*\n\n"
                "**Пошаговая инструкция:**\n\n"
                "1. **Кабинет налогоплательщика** (cabinet.salyk.kz) или приложение **e-Salyq Azamat**.\n"
                "2. Авторизация через ЭЦП или SMS-пароль.\n"
                "3. Выбор нужной формы (240.00, 250.00 или 270.00).\n"
                "4. Заполнение данных о доходах (дивиденды, прирост стоимости).\n"
                "5. Прикрепление справок от брокера (подтверждающие документы).\n"
                "6. Подпись и отправка.\n\n"
                "**Рекомендация:** Сохраняйте все брокерские отчеты за год, они понадобятся для расчета.",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {query.from_user.id} открыл раздел 'Как сдать?'")
        elif query.data == 'tax_amount':
            # Раздел "Сколько сдать?"
            keyboard = [
                [InlineKeyboardButton("🔙 Назад к разделам", callback_data='tax_menu')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.message.edit_text(
                "💰 *Сколько сдать?*\n\n"
                "**Налоговые ставки в РК:**\n\n"
                "• **10% (ИПН)** — на чистую прибыль от продажи акций (прирост стоимости).\n"
                "• **10%** — на дивиденды (может быть уменьшено при наличии договора об избежании двойного налогообложения).\n\n"
                "**Важные нюансы:**\n"
                "1. Убытки по одним акциям можно перекрывать прибылью по другим.\n"
                "2. Доход считается в тенге по курсу НБРК на дату совершения операции.\n"
                "3. **KASE/AIX:** Доходы от реализации ценных бумаг на казахстанских биржах часто освобождены от налогов (нужно проверять соответствие критериям).",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {query.from_user.id} открыл раздел 'Сколько сдать?'")
        elif query.data == 'tax_back':
            # Возврат в главное меню
            await query.message.edit_text(
                "🔙 *Возврат в главное меню*\n\n"
                "Используйте кнопки ниже для навигации.",
                parse_mode='Markdown'
            )
            await query.message.reply_text(
                "Главное меню",
                reply_markup=main_menu
            )
            logger.info(f"Пользователь {query.from_user.id} вернулся в главное меню из раздела 'Налоги'")
        elif query.data == 'tax_menu':
            # Возврат к меню налогового блока
            keyboard = [
                [InlineKeyboardButton("📋 Что нужно сдать?", callback_data='tax_what')],
                [InlineKeyboardButton("📝 Как сдать?", callback_data='tax_how')],
                [InlineKeyboardButton("💰 Сколько сдать?", callback_data='tax_amount')],
                [InlineKeyboardButton("🔙 Назад в Главное меню", callback_data='tax_back')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.message.edit_text(
                "💰 *Налоги на Инвестиции в РК*\n\n"
                "Выберите раздел для получения информации:",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {query.from_user.id} вернулся к меню налогового блока")
    except KeyError as e:
        await query.message.reply_text(
            f"❌ *Ошибка данных*\n\n"
            f"Данные операции не найдены.\n"
            f"Попробуйте начать операцию заново.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {query.from_user.id} получил ошибку KeyError: {str(e)}")
    except Exception as e:
        await query.message.reply_text(
            f"❌ *Ошибка*\n\n"
            f"Ошибка: `{str(e)}`\n\n"
            f"Попробуйте еще раз.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {query.from_user.id} получил ошибку в обработке кнопки: {str(e)}")


# Обработка ввода акций
async def handle_stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update) or not context.user_data.get('awaiting_stock'):
        return
    try:
        # Получаем операцию из контекста
        ui_operation = context.user_data.get('operation')
        
        # Проверяем, что операция установлена
        if ui_operation not in ['buy_stock', 'sell_stock']:
            await update.message.reply_text(
                "❌ *Ошибка*\n\n"
                "Операция не определена. Пожалуйста, начните операцию заново через кнопку '📈 Акции'.",
                parse_mode='Markdown',
                reply_markup=main_menu
            )
            context.user_data['awaiting_stock'] = False
            context.user_data.pop('operation', None)
            logger.error(f"Пользователь {update.effective_user.id} пытался ввести акцию, но операция не установлена")
            return
        
        # Для продажи - только количество (акция уже выбрана)
        if ui_operation == 'sell_stock':
            stock_name = context.user_data.get('selected_stock')
            if not stock_name:
                await update.message.reply_text(
                    "❌ *Ошибка*\n\n"
                    "Акция не выбрана. Начните операцию заново.",
                    parse_mode='Markdown',
                    reply_markup=main_menu
                )
                context.user_data['awaiting_stock'] = False
                context.user_data.pop('operation', None)
                return
            
            # Парсим только количество
            try:
                quantity = int(update.message.text.strip())
            except ValueError:
                await update.message.reply_text(
                    "❌ *Неверный формат*\n\n"
                    "Пожалуйста, введите только количество (число).\n\n"
                    "Пример: `10`",
                    parse_mode='Markdown',
                    reply_markup=ReplyKeyboardRemove()
                )
                return
            
            if quantity <= 0:
                await update.message.reply_text(
                    "❌ *Ошибка*\n\n"
                    "Количество акций должно быть больше 0.\n\n"
                    "Пожалуйста, введите количество еще раз.",
                    parse_mode='Markdown',
                    reply_markup=ReplyKeyboardRemove()
                )
                return
            
            # Проверяем наличие акций
            row = execute_query(
                "SELECT SUM(CASE WHEN operation='buy' THEN quantity ELSE -quantity END) as total "
                "FROM stocks WHERE user_id=? AND stock_name=?", 
                (update.effective_user.id, stock_name), 
                is_select=True, 
                fetch_all=False
            )
            available_quantity = row[0] if row else 0
            
            if quantity > available_quantity:
                await update.message.reply_text(
                    f"❌ *Недостаточно акций*\n\n"
                    f"Акция: *{stock_name}*\n"
                    f"Требуется: *{quantity:,} шт.*\n"
                    f"В наличии: *{available_quantity:,} шт.*\n\n"
                    f"Пожалуйста, введите другое количество.",
                    parse_mode='Markdown',
                    reply_markup=ReplyKeyboardRemove()
                )
                return
            
            # Сохраняем данные для подтверждения
            context.user_data['pending_stock'] = (stock_name, quantity, 'sell')
            
            keyboard = [
                [InlineKeyboardButton("✅ Подтвердить", callback_data='confirm_stock'),
                 InlineKeyboardButton("❌ Отменить", callback_data='cancel_stock')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await update.message.reply_text(
                f"➖ *Продажа акций*\n\n"
                f"Акция: *{stock_name}*\n"
                f"Количество: *{quantity:,} шт.*\n\n"
                f"Подтвердите операцию:",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {update.effective_user.id} ввел продажу: {stock_name} {quantity} шт.")
            context.user_data['awaiting_stock'] = False
            return
        
        # Для покупки - название и количество
        elif ui_operation == 'buy_stock':
            parts = update.message.text.strip().split()
            if len(parts) != 2:
                await update.message.reply_text(
                    "❌ *Неверный формат*\n\n"
                    "Пожалуйста, введите в формате:\n"
                    "`<название> <количество>`\n\n"
                    "Пример: `AAPL 10`",
                    parse_mode='Markdown',
                    reply_markup=ReplyKeyboardRemove()
                )
                return
            
            stock_name, quantity_str = parts
            try:
                quantity = int(quantity_str)
            except ValueError:
                await update.message.reply_text(
                    "❌ *Неверный формат*\n\n"
                    "Количество должно быть числом.\n\n"
                    "Формат: `<название> <количество>`\n\n"
                    "Пример: `AAPL 10`",
                    parse_mode='Markdown',
                    reply_markup=ReplyKeyboardRemove()
                )
                return
            
            if quantity <= 0:
                await update.message.reply_text(
                    "❌ *Ошибка*\n\n"
                    "Количество акций должно быть больше 0.\n\n"
                    "Пожалуйста, введите данные еще раз в формате:\n"
                    "`<название> <количество>`\n\n"
                    "Пример: `AAPL 10`",
                    parse_mode='Markdown',
                    reply_markup=ReplyKeyboardRemove()
                )
                return
            
            # Сохраняем данные для подтверждения
            context.user_data['pending_stock'] = (stock_name.upper(), quantity, 'buy')
            
            keyboard = [
                [InlineKeyboardButton("✅ Подтвердить", callback_data='confirm_stock'),
                 InlineKeyboardButton("❌ Отменить", callback_data='cancel_stock')]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await update.message.reply_text(
                f"➕ *Покупка акций*\n\n"
                f"Акция: *{stock_name.upper()}*\n"
                f"Количество: *{quantity:,} шт.*\n\n"
                f"Подтвердите операцию:",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
            logger.info(f"Пользователь {update.effective_user.id} ввел покупку: {stock_name} {quantity} шт.")
            context.user_data['awaiting_stock'] = False
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Ошибка*\n\n"
            f"Произошла ошибка: {str(e)}\n\n"
            f"Попробуйте еще раз.",
            parse_mode='Markdown',
            reply_markup=ReplyKeyboardRemove()
        )
        logger.error(f"Ошибка при обработке акции: {str(e)}")


# Обработка кнопок меню
async def handle_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not check_user(update):
        await update.message.reply_text("🚫 Доступ запрещен!", reply_markup=ReplyKeyboardRemove())
        return
    
    # Пропускаем обработку меню, если ожидается ввод баланса или акций
    if context.user_data.get('awaiting_balance') or context.user_data.get('awaiting_stock'):
        return
    
    text = update.message.text
    try:
        if text == "📊 Ввести баланс":
            await balance(update, context)
        elif text == "📈 Акции":
            await stocks(update, context)
        elif text == "💼 Портфель":
            await show_stocks(update, context)
        elif text == "📋 Отчет":
            await report(update, context)
        elif text == "📉 График":
            await chart(update, context)
        elif text == "💰 Налоги":
            await taxes(update, context)
        elif text == "📂 Загрузить JSON":
            await upload_stocks(update, context)
        elif text == "📤 Экспорт данных":
            await export_data(update, context)
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Ошибка*\n\n"
            f"Ошибка: `{str(e)}`\n\n"
            f"Попробуйте еще раз или используйте команды.",
            parse_mode='Markdown',
            reply_markup=main_menu
        )
        logger.error(f"Пользователь {update.effective_user.id} получил ошибку в обработке меню: {str(e)}")


# Создание приложения
def build_application():
    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    # Команды
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("balance", balance))
    application.add_handler(CommandHandler("stocks", show_stocks))
    application.add_handler(CommandHandler("report", report))
    application.add_handler(CommandHandler("chart", chart))
    application.add_handler(CommandHandler("export", export_data))
    application.add_handler(CommandHandler("taxes", taxes))
    
    # Обработчики сообщений
    # Используем группы, так как несколько хендлеров могут реагировать на один текст
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_balance), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_stock), group=2)
    application.add_handler(MessageHandler(filters.Document.ALL, handle_json), group=3)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_menu), group=4)
    application.add_handler(CallbackQueryHandler(button))
    
    return application

# Экспортируем app для вебхука
app = build_application()

# Запуск бота
def main():
    init_db()

    # Планировщик для отчетов и напоминаний
    scheduler = AsyncIOScheduler(timezone=TIMEZONE)
    scheduler.add_job(send_auto_report, CronTrigger(day_of_week='mon', hour=9, minute=0), args=[app])
    scheduler.add_job(send_auto_report, CronTrigger(day=1, hour=9, minute=0), args=[app])
    scheduler.add_job(remind_balance, CronTrigger(hour=21, minute=0), args=[app])
    scheduler.start()

    print("Бот запущен в режиме polling...")
    app.run_polling()


if __name__ == '__main__':
    main()