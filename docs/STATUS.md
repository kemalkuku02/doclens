# DocLens · 2026-12-28 · codex/doclens

На базе 7b88f74 завершены DL-01–23. [Отчёт DL-23](quality/tasks/DL-23.md). Все проверки и история контрактов хранятся в docs/quality/tasks.

T05–T07 и T30–T31, одновременные запросы из трёх сессий, отказ аудита с полным откатом, все основания, устаревший заказ и обратимость. На PostgreSQL tests/integration — 64/64. После дополнения истории XLSX повторно test_decisions.py и test_reports.py — 12/12, test_export.py — 10/10. python scripts/verify.py fast — 5 + 189. Ruff, mypy, Prettier, ESLint, TypeScript, npm test — 25/25, build. Docker prepare, up, smoke на прежней базе. Playwright text-review.spec.ts -g Согласование — 1/1. Снимки в var/evidence/browser/decision.png и decision-history.png.

Деловые решения проверены для сверки с заказом. В режиме с приёмкой согласование останется заблокированным до реализации складского журнала. Платежи и отправка писем отсутствуют.

## DL-24 · Очередь просмотра и пакетные сбои

Проверить очередь просмотра и восстановление после ошибок отдельных файлов в пакете.

Следующая команда — `python tools/plan.py show DL-24`.
