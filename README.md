# Video Capture, Zoom & Company Impressum Enrichment Service

Проект состоит из трёх основных компонентов:

1.  **Server (`server/`)** — веб-сервис на базе **Apache** (Reverse Proxy), **Node.js (Express)** и **FFmpeg** с базой данных **PostgreSQL 16**, развёрнутый в двух изолированных контейнерах через **Docker Compose**. Поддерживает приём и постобработку видео с эффектом плавного приближения, а также идемпотентный импорт и чтение данных компаний из CSV.

2.  **Client (`client/`)** — набор Python-инструментов:
    рекордер на базе **Playwright** (`capture_video.py`, `qscript.py`) с поддержкой Camtasia-style zoom (`F5` / `window.__zoomAt`) и постобработкой (`apply_zoom.py`);
    скрипт обогащения компаний (`enrich_companies.py`, `impressum.py`), который находит страницы **Impressum / Imprint** на сайтах компаний, обрезает лишний шум для экономии токенов и извлекает юридические реквизиты через **DeepSeek API** в PostgreSQL;
    автономный ИИ-агент на базе **Browser-Use** и **DeepSeek** (`magento_cart_agent.py`), который добавляет товар в корзину интернет-магазинов **Magento**, проверяет `localStorage` и сохраняет скриншот формы чекаута.

3.  **Tests & CI (`tests/`, `.github/workflows/`)** — набор юнит-тестов на **pytest** для проверки математики приближения, парсинга sidecar-файлов, оптимизации токенов Impressum, классификации статусов и логики работы Magento-агента с автоматическим прогоном в GitHub Actions.

---

## Структура проекта

```text
recorder/
├── .github/
│   └── workflows/
│       └── ci.yml              # GitHub Actions workflow для запуска pytest
├── server/                     # Веб-сервис и база данных (Docker Compose)
│   ├── Dockerfile              # Сборка образа Apache + Node.js + FFmpeg + Python 3
│   ├── docker-compose.yml      # Конфигурация сервисов web и db (PostgreSQL 16)
│   ├── apache-node.conf        # Настройка VirtualHost и Reverse Proxy для Apache
│   ├── schema.sql              # Идемпотентная SQL-схема таблиц videos и companies
│   ├── apply_zoom.py           # Скрипт постобработки zoom через FFmpeg внутри контейнера
│   ├── .env.example            # Шаблон переменных окружения для БД и DeepSeek API
│   ├── web_service.js          # Код веб-сервера на Express + pg + csv-parse
│   └── package.json            # Зависимости Node.js
│
├── client/                     # Автоматизация записи, zoom CLI, обогащение компаний (Python)
│   ├── video/                  # Локально записанные видеофайлы и <video>.zoom.json
│   ├── capture_video.py        # Точка входа для запуска записи и загрузки видео
│   ├── video_client.py         # Клиентский модуль (UploadVideo, GetVideoURL)
│   ├── qscript.py              # Логика записи видео, захват F5 и window.__zoomAt
│   ├── apply_zoom.py           # CLI-утилита постобработки видео с эффектом zoom
│   ├── impressum.py            # Поиск ссылок Impressum, оптимизация токенов и клиент DeepSeek
│   ├── enrich_companies.py     # Скрипт обогащения данных компаний из PostgreSQL через DeepSeek
│   ├── magento_cart_agent.py   # ИИ-агент добавления товара в корзину Magento и скриншота чекаута
│   ├── input.csv               # Входные данные компаний для записи видео
│   ├── companies.csv           # Пример CSV-файла компаний для импорта и парсинга Impressum
│   ├── .env.example            # Шаблон переменных окружения клиента (БД и DEEPSEEK_API_KEY)
│   ├── urls.txt                # Список тестовых доменов для агента
│   └── requirements.txt        # Зависимости Python
│
├── tests/                      # Юнит-тесты
│   ├── test_zoom.py            # Тесты расчёта кадров, clamping, sidecar и FFmpeg CLI
│   ├── test_impressum.py       # Тесты нормализации URL, оптимизации токенов и статусов
│   └── test_magento_agent.py   # Тесты нормализации URL, фильтрации вкладок по хосту и прокси/LLM
│
├── .gitignore                  # Исключения для Git
└── README.md                   # Документация проекта
```

---

## Требования

- **Docker** и **Docker Compose** (Docker Desktop для Windows/macOS или Docker Engine для Linux).
- **Python** версии **3.10+**.
- **FFmpeg** (устанавливается автоматически внутри Docker-образа; для локального запуска `apply_zoom.py` должен быть в `PATH` или передан через `--ffmpeg <path>`).

---

## Установка и запуск

### Шаг 1. Запуск серверной части (Docker Compose)

1. Перейдите в директорию `server/` и создайте файл `.env` из шаблона:

```bash
cd server
cp .env.example .env
```

_(Для Windows CMD используйте `copy .env.example .env`)._

2. Соберите и запустите контейнеры в фоновом режиме:

```bash
docker compose up --build -d
```

Сервер станет доступен по адресу **http://127.0.0.1:8000** (внешние запросы принимает Apache на порту 8000, статику из `/media` отдаёт напрямую, а API-запросы проксирует в Node.js; PostgreSQL проброшен на порт `5433` хоста для прямого подключения скрипта обогащения).

Для остановки контейнеров используйте:

```bash
docker compose down
```

### Шаг 2. Настройка клиента (Python)

1. В новом окне терминала перейдите в директорию `client/`, установите зависимости и браузер Chromium для Playwright:

```bash
cd client
pip install -r requirements.txt
python -m playwright install chromium
```

2. Создайте файл `client/.env` из шаблона `client/.env.example` и укажите параметры подключения к БД и ваш ключ `DEEPSEEK_API_KEY`:

```bash
cp .env.example .env
```

---

## Запись видео и эффект приближения (Camtasia-style Zoom)

### 1. Запуск рекордера (`capture_video.py`)

- **Запись, загрузка на сервер, автоматический рендер zoom и предпросмотр (5 секунд на каждое видео):**

```bash
python capture_video.py --server http://127.0.0.1:8000 --view-seconds 5
```

- **Запись, загрузка и ручной режим предпросмотра (окно браузера ждёт нажатия Enter):**

```bash
python capture_video.py --server http://127.0.0.1:8000 --view-seconds 0
```

- **Автономный режим (только локальная запись и генерация `.zoom.json` без отправки на сервер):**

```bash
python capture_video.py
```

### 2. Захват событий при записи (`qscript.py`)

- **Горячая клавиша `F5`:** первое нажатие запускает приближение (`in`) к текущей позиции курсора (зелёный кольцевой индикатор), второе нажатие — плавное отдаление (`out`, синий кольцевой индикатор). Состояние сохраняется на стороне Python и корректно работает сквозь переходы между страницами.
- **Программный хук `window.__zoomAt(x, y)`:** позволяет сценарию автоматизации программно переключать режим приближения без нажатия клавиш.
- **Sidecar-файл:** если во время записи зафиксировано хотя бы одно событие зума, рядом с видео сохраняется файл `<video>.zoom.json` с таймкодами, координатами и параметрами анимации.

### 3. Локальная постобработка (`apply_zoom.py`)

Скрипт применяет фильтр `zoompan` с плавной кривой ускорения (`smootherstep`), удержанием кадра и защитой от выхода за границы экрана (`clamp`):

- **Обработка видео:**

```bash
python client/apply_zoom.py --video "client/video/TechSolutions GmbH.webm"
```

- **Предпросмотр команды FFmpeg без кодирования (`--dry-run`):**

```bash
python client/apply_zoom.py --video "client/video/TechSolutions GmbH.webm" --dry-run
```

- **Указание нестандартного пути к FFmpeg:**

```bash
python client/apply_zoom.py --video "client/video/TechSolutions GmbH.webm" --ffmpeg /path/to/ffmpeg
```

---

## Импорт компаний и извлечение Impressum через DeepSeek

### 1. Импорт CSV-файла в PostgreSQL

Откройте в браузере **`http://127.0.0.1:8000/upload_companies`**, выберите CSV-файл формата UTF-8 с разделителем `;` (например, `client/companies.csv`) и нажмите **Upload CSV**.

- Принимаются только файлы с расширением `.csv`.
- Повторный импорт того же файла идемпотентен (`ON CONFLICT (company_name) DO UPDATE`): обновляются только колонки из CSV, а статус и уже извлечённые данные обогащения не затираются.

### 2. Запуск скрипта обогащения (`enrich_companies.py`)

Перейдите в папку `client/` и запустите обработку компаний:

**Обработать все компании, которые ещё не в статусе OK** (status IS NULL OR status <> 0)

```bash
python enrich_companies.py
```

**Обработать только конкретную компанию**

```bash
python enrich_companies.py --company "nutrimmun GmbH"
```

**Ограничить количество обрабатываемых записей**

```bash
python enrich_companies.py --limit 5
```

**Обработать записи с конкретным кодом статуса (например, 4 = ERROR)**

```bash
python enrich_companies.py --status 4
```

### 3. Стратегия оптимизации токенов (`impressum.py`)

Чтобы не отправлять в LLM навигацию, cookie-баннеры и длинный футер, перед вызовом DeepSeek применяется **сэндвич-обрезка (head + tail cut)** с бюджетом `MAX_TEXT_CHARS = 8000` (~2000 токенов):

1. Из HTML удаляются технические и навигационные теги (`script`, `style`, `noscript`, `svg`, `nav`, `header`, `footer`, `form`) и типовые строки-баннеры (`Cookie`, `Datenschutz`, `AGB`, `©`).
2. **Верхний якорь (Head):** находится первое упоминание заголовка юридического раздела (`Impressum`, `Angaben gemäß § 5 TMG / DDG`, `Anbieter`, `Diensteanbieter`) — всё, что выше, отрезается.
3. **Нижний якорь (Tail):** находятся все юридические маркеры (телефон `+49`/`0049`, немецкий НДС `DE` + 9 цифр, e-mail, торговый реестр `HRB`/`HRA`/`Amtsgericht`, ответственное лицо `Geschäftsführer`/`Verantwortlich`), и текст обрезается через `400` символов после последнего совпадения.
4. До и после обрезки в лог выводятся счётчики символов и оценочных токенов (`chars // 4`).

### 4. Коды статусов в таблице `companies`

| Код    | Имя                       | Описание                                                                                            |
| :----- | :------------------------ | :-------------------------------------------------------------------------------------------------- |
| `NULL` | `(pending)`               | Компания импортирована из CSV, ещё не обрабатывалась.                                               |
| `0`    | `OK`                      | Страница Impressum распарсена, адрес заполнен полностью (`street`, `house_no`, `postcode`, `city`). |
| `1`    | `NO_IMPRESSUM_LINK_FOUND` | На главной странице сайта не найдена ссылка на Impressum / Imprint.                                 |
| `2`    | `PARSING_FAILED`          | Страница обработана, но DeepSeek не обнаружил ни одного поля.                                       |
| `3`    | `ADDRESS_INCOMPLETE`      | Данные извлечены, но не все 4 обязательных поля адреса заполнены.                                   |
| `4`    | `ERROR`                   | Сетевая ошибка, HTTP 4xx/5xx или сбой при обращении к DeepSeek API.                                 |
| `5`    | `NO_WEBSITE`              | В колонке `web` не указан адрес сайта.                                                              |

---

## ИИ-агент для корзины и чекаута Magento (`magento_cart_agent.py`)

Автономный браузерный агент на базе **Playwright** (CDP persistent context) и **Browser-Use 1.0.6** (`deepseek:deepseek-chat`), который открывает незнакомый интернет-магазин, закрывает cookie-баннеры (включая Shadow DOM), добавляет товар в корзину, проверяет `localStorage['mage-cache-storage']` через кастомный инструмент `verify_magento_cart` и сохраняет скриншот формы адреса доставки без её заполнения.

### Запуск агента

Перейдите в директорию `client/` (убедитесь, что в `client/.env` задан `DEEPSEEK_API_KEY`) и запустите скрипт:

- **Базовый запуск по списку доменов из `urls.txt`:** `python magento_cart_agent.py --urls urls.txt`
- **Запуск с использованием установленного Microsoft Edge или Google Chrome:** `python magento_cart_agent.py --urls urls.txt --channel msedge`
- **Остановка после первого успешного магазина Magento с увеличенным лимитом шагов:** `python magento_cart_agent.py --urls urls.txt --stop-on-success --max-steps 35`

### Артефакты работы

- **Скриншоты чекаута:** `client/checkout_screenshots/<NN>_<domain>.png` (создаются только при подтверждённой корзине Magento).
- **JSON-отчёт:** `client/magento_results.json` (фиксирует каждый URL, определённую CMS, блокировки Cloudflare, состояние корзины и путь к скриншоту).

---

## Тестирование

Для запуска всех юнит-тестов (zoom + Impressum + magento_agent) выполните из корневой директории проекта:

```bash
python -m pytest -v
```

---

## API Эндпоинты сервера

| Метод  | Путь                        | Описание                                                                                                                                                                     |
| :----- | :-------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST` | `/upload`                   | Принимает `multipart/form-data` (`company_name`, `file` и опциональный `sidecar`), сохраняет файлы в PostgreSQL и при наличии sidecar запускает постобработку zoom в FFmpeg. |
| `POST` | `/jobs/<id>/process`        | Запускает постобработку zoom для существующей записи по её `id` и обновляет `processed_video_url` в базе данных.                                                             |
| `GET`  | `/get_video_url`            | Принимает query-параметр `?company_name=<name>`. Возвращает `video_url`, `processed_video_url` и `status` (или `404`, если компания не найдена).                             |
| `GET`  | `/media/<filename>`         | Раздаёт загруженные и обработанные видеофайлы напрямую через Apache для воспроизведения в браузере.                                                                          |
| `GET`  | `/videos`                   | Возвращает список всех видеозаписей из базы данных PostgreSQL.                                                                                                               |
| `GET`  | `/upload_companies`         | Отображает HTML-форму для загрузки CSV-файла с данными компаний.                                                                                                             |
| `POST` | `/upload_companies`         | Принимает `.csv` файл (`multipart/form-data`), выполняет идемпотентный `upsert` в таблицу `companies` и возвращает `{"imported", "updated", "total_rows"}`.                  |
| `GET`  | `/companies`                | Возвращает JSON-массив всех компаний из PostgreSQL (поддерживает фильтрацию `?status=N`).                                                                                    |
| `GET`  | `/companies/<company_name>` | Возвращает полную JSON-запись по конкретной компании, включая извлечённые реквизиты и `raw_json` (или `404`).                                                                |

---

## Программный интерфейс клиента (`video_client.py`)

Модуль предоставляет две функции для интеграции в сторонние скрипты:

- `UploadVideo(server_url: str, video_path: str, company_name: str) -> str` — загружает видеофайл (и связанный `<video>.zoom.json`, если он существует) на сервер и возвращает ссылку на обработанное или исходное видео.
- `GetVideoURL(server_url: str, company_name: str) -> str` — запрашивает актуальную ссылку на видео по названию компании.
