# DocLens · 2026-12-27 · codex/doclens

На базе c7aafb7 завершены DL-01–11. [Отчёт DL-11](quality/tasks/DL-11.md). Все проверки и история контрактов хранятся в docs/quality/tasks.

В backend uv run --frozen pytest -q tests/integration/test_jobs.py tests/integration/test_database.py — 10/10, из них 6 тестов очереди. Модули и контракты 152/152, Ruff и mypy прошли. Smoke с тремя контейнерами на 8171 подтвердил database, migrations, volume, worker. OCR выключен. Проверка повторного POST из T22 не создала версию или задание.

Обработка пока возвращает NO_HANDLER. Проверка полного T22 со сверкой предстоит после подключения извлечения. Нет автоматического подтверждения или оплаты.

## DL-12 · Геометрия страниц и слова текстового слоя

Привязать слова к координатам растра исходного PDF.

Следующая команда — `python tools/plan.py show DL-12`.
