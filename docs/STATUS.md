# DocLens · 2026-12-26 · codex/doclens

На базе 8efe1e4 завершены DL-01–05. [Отчёт DL-05](quality/tasks/DL-05.md). Все проверки и история контрактов хранятся в docs/quality/tasks.

Целевые тесты с подготовленной .venv — 4/4. python scripts/verify.py fast — doctor 2/2 и pytest 50/50, Ruff и mypy прошли. python scripts/verify.py integration — 4/4, без пропусков. Подтверждены повтор миграции, откат, FK, истечение heartbeat и HTTP 503. prepare, up, smoke и down --profile demo прошли.

Воркера пока нет, ready без него возвращает 503. В integration heartbeat записывается через реальный адаптер. Проверена локальная сборка на Docker Desktop. Выполнение удалённого CI отслеживается после push.

## DL-06 · Точная арифметика и нормализация

Проверить копейки, нормализацию и границы количеств в DL-06.

Следующая команда — `python tools/plan.py show DL-06`.
