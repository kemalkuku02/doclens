# DocLens

Локальная сверка счетов с заказами. Сейчас доступна проверка среды и запуск API. Интерфейс и сверка ещё в разработке.

## Запуск из корня

Нужны Python 3.11+ для CLI и Docker Desktop с Compose и Linux x86-64. Первичная сборка загружает зависимости.

```sh
python scripts/dev.py doctor
python scripts/dev.py prepare --profile demo
python scripts/dev.py up --profile demo
python scripts/dev.py smoke --profile demo
python scripts/dev.py down --profile demo
```

Проверка процесса — [live](http://127.0.0.1:8171/api/v1/health/live). Порт demo 8171, local 8170. Для test укажите уникальный `--run-id` из 12 строчных шестнадцатеричных цифр во всех командах одного запуска. Порт назначает Docker. Каждый профиль использует отдельные сеть, БД, тома и пароль в var. Команда down сохраняет данные.

## Тесты

```sh
python -m unittest discover -s tests -v
cd backend
uv sync --frozen
uv run --frozen pytest -q
```

API использует Python 3.12. Статус OCR в doctor не блокирует проверку процесса.
