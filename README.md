# DocLens

Локальная сверка счетов с заказами. В демо можно загрузить заказ XLSX, проверить его перед записью и отправить счета на разбор. Внутреннюю арифметику и сравнение с заказом выполняет сервер. Данные разных профилей разделены.

## Запуск из корня

Нужны Python 3.11+ для CLI и Docker Desktop с Compose и Linux x86-64. Первичная сборка загружает зависимости.

```sh
python scripts/dev.py doctor
python scripts/dev.py prepare --profile demo
python scripts/dev.py up --profile demo
python scripts/dev.py smoke --profile demo
python scripts/dev.py down --profile demo
```

Откройте [входящие](http://127.0.0.1:8171/inbox) после up. Команда down останавливает сервисы, используйте её по завершении работы. В режиме demo работайте только с учебными файлами. Одноразовый код для локальной рабочей базы выдаёт `python scripts/dev.py login --profile local`.

Проверка процесса — [live](http://127.0.0.1:8171/api/v1/health/live). Порт demo 8171, local 8170. Для test укажите уникальный `--run-id` из 12 строчных шестнадцатеричных цифр во всех командах одного запуска. Порт назначает Docker. Каждый профиль использует отдельные сеть, БД, тома и пароль в var. Команда down сохраняет данные.

## Тесты

```sh
python -m unittest discover -s tests -v
cd backend
uv sync --frozen --group cpu-ocr
cd ..
python scripts/verify.py fast
python scripts/verify.py integration
cd frontend
npm ci
npm test
npm run build
```

API использует Python 3.12. При разработке интерфейса нужны Node 22.24.0 и npm 11.20.0. Команда `npm run dev` в frontend проксирует запросы к локальному демо. Для повторной генерации [контракта](docs/api/README.md) запустите `scripts/openapi.py` в окружении backend. Для тестов импортёра и демо из чистого клона заранее создайте искусственные входные файлы в `var/examples` командой `uv run --project backend --no-sync python scripts/build_examples.py`. Подготовка модели потребуется отдельно для тестирования распознавания сканов.
