# DocLens · 2026-12-27 · codex/doclens

На базе 26e578c завершены DL-01–18. [Отчёт DL-18](quality/tasks/DL-18.md). Все проверки и история контрактов хранятся в docs/quality/tasks.

npx vitest run src/features/review/Review.test.tsx — 7/7. npm test — 16/16 в 6 файлах, check:format, TypeScript и build прошли. python scripts/verify.py fast — 2 + 182. uv run --frozen pytest -q tests/integration/test_field_actions.py tests/integration/test_reports.py — 5/5 на PostgreSQL. Docker prepare, up, smoke прошли. В Chrome через Skyvern проверены 1440, 1024, 390 px, рост на 5000.00, снимок до привязки, поворот при 120% и Esc с возвратом к правке.

Проверено на синтетических файлах и моделях ответа API. Тест 1000 строк проверяет ограничение числа узлов DOM и стабильное выделение. Удобство для закупщиков ещё не измерялось.

## DL-19 · Первый проход от загрузки до выгрузки

Проверить первое демо от загрузки заказа до отчёта, повторяемость и изоляцию учебных данных.

Следующая команда — `python tools/plan.py show DL-19`.
