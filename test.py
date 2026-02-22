import os
import sys

# Шаг 1: Проверка наличия модуля (ключевой тест)
try:
    import google.generativeai as genai

    print("✅ УСПЕХ: Модуль 'google.generativeai' найден и импортирован.")
except ImportError as e:
    print(f"❌ ОШИБКА: Модуль не найден. Подробности: {e}")
    # Выводим пути, чтобы понять, где Python искал модуль
    print("\n--- Диагностика (sys.path) ---")
    print(f"Путь к исполняемому файлу Python: {sys.executable}")
    print("Пути поиска модулей:")
    for path in sys.path:
        print(f"  - {path}")
    sys.exit(1)  # Выходим, если импорт не удался

# Шаг 2: Проверка инициализации (нужен API Key)
try:
    # Важно: Замените 'YOUR_API_KEY' на ваш реальный ключ или установите его как переменную среды
    # Для теста можно использовать заглушку, но для успешной инициализации нужен настоящий ключ.
    api_key = os.getenv("GEMINI_API_KEY", "YOUR_API_KEY_HERE_FOR_INITIALIZATION_TEST")

    # Инициализация (даже с заглушкой проверяет, что код инициализации доступен)
    genai.configure(api_key=api_key)
    print("\n✅ УСПЕХ: Библиотека успешно инициализирована (configure вызвана).")

    # Дополнительная проверка: Попытка получить список моделей (требует рабочего ключа)
    if api_key != "YOUR_API_KEY_HERE_FOR_INITIALIZATION_TEST":
        models = genai.list_models()
        print(f"✅ УСПЕХ: Получен список моделей. Найдено моделей: {len(list(models))}")

except Exception as e:
    print(f"\n⚠️ ПРЕДУПРЕЖДЕНИЕ: Проблема с инициализацией или API ключом: {e}")

print("\n--- Проверка завершена. ---")