import os
import sqlite3
from dotenv import load_dotenv

# Загружаем окружение
load_dotenv()

DATABASE_NAME = os.getenv("DATABASE_NAME", "invest_bot.db")

def get_db_connection():
    return sqlite3.connect(DATABASE_NAME)

def test_db():
    try:
        conn = get_db_connection()
        print(f"SUCCESS: Connection to DB: {DATABASE_NAME}")
        c = conn.cursor()
        
        # Проверяем наличие таблиц
        c.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in c.fetchall()]
        print(f"INFO: Tables in DB: {', '.join(tables)}")
        
        if 'balances' in tables and 'stocks' in tables:
            print("SUCCESS: All tables found.")
        else:
            print("ERROR: Missing tables!")
            
        conn.close()
    except Exception as e:
        print(f"ERROR: DB verification failed: {e}")

if __name__ == "__main__":
    test_db()
