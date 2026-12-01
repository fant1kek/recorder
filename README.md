# Video Capture & Upload Service

Проект состоит из трёх основных компонентов:

1. **Server (`server/`)** — веб-сервис на базе **Apache** (Reverse Proxy), **Node.js (Express)** и **FFmpeg** с базой данных **PostgreSQL 16**, развёрнутый в двух изолированных контейнерах через **Docker Compose**. Поддерживает автоматическую постобработку видео с эффектом плавного приближения.
2. **Client (`client/`)** — Python-рекордер на базе **Playwright** для записи сценариев из `input.csv` с поддержкой Camtasia-style zoom (`F5` / `window.__zoomAt`), загрузки готовых видео и sidecar-файлов на сервер, локальной постобработки (`apply_zoom.py`) и предпросмотра в браузере.
3. **Tests & CI (`tests/`, `.github/workflows/`)** — набор юнит-тестов на **pytest** для проверки математики приближения, парсинга sidecar-файлов и генерации команд FFmpeg с автоматическим прогоном в GitHub Actions.

---

## Структура проекта

```text
recorder/
├── .github/
│   └── workflows/
│       └── ci.yml          # GitHub Actions workflow для запуска pytest
├── server/                 # Веб-сервис и база данных (Docker Compose)
│   ├── Dockerfile          # Сборка образа Apache + Node.js + FFmpeg + Python 3
│   ├── docker-compose.yml  # Конфигурация сервисов web и db (PostgreSQL 16)
│   ├── apache-node.conf    # Настройка VirtualHost и Reverse Proxy для Apache
│   ├── apply_zoom.py       # Скрипт постобработки zoom через FFmpeg внутри контейнера
│   ├── .env.example        # Шаблон переменных окружения для БД
│   ├── web_service.js      # Код веб-сервера на Express + pg
│   └── package.json        # Зависимости Node.js
│
├── client/                 # Автоматизация записи, zoom CLI и клиент API (Python)
│   ├── video/              # Локально записанные видеофайлы и <video>.zoom.json
│   ├── capture_video.py    # Точка входа для запуска записи и загрузки
│   ├── video_client.py     # Клиентский модуль (UploadVideo, GetVideoURL)
│   ├── qscript.py          # Логика записи видео, захват F5 и window.__zoomAt
│   ├── apply_zoom.py       # CLI-утилита постобработки видео с эффектом zoom
│   ├── input.csv           # Входные данные компаний
│   └── requirements.txt    # Зависимости Python
│
├── tests/                  # Юнит-тесты
│   └── test_zoom.py        # Тесты расчёта кадров, clamping, sidecar и FFmpeg CLI
│
├── .gitignore              # Исключения для Git
└── README.md               # Документация проекта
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

Сервер станет доступен по адресу **http://127.0.0.1:8000** (внешние запросы принимает Apache на порту 8000, статику из `/media` отдаёт напрямую, а API-запросы проксирует в Node.js).

Для остановки контейнеров используйте:

```bash
docker compose down
```

### Шаг 2. Настройка и запуск клиента (Python)

1. В новом окне терминала перейдите в директорию `client/`, установите зависимости и браузер Chromium для Playwright:

```bash
cd client
pip install -r requirements.txt
python -m playwright install chromium
```

2. Запустите рекордер в нужном режиме:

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

---

## Эффект приближения (Camtasia-style Zoom)

### 1. Захват событий при записи (`qscript.py`)

- **Горячая клавиша `F5`:** первое нажатие запускает приближение (`in`) к текущей позиции курсора (зелёный кольцевой индикатор), второе нажатие — плавное отдаление (`out`, синий кольцевой индикатор).
- **Программный хук `window.__zoomAt(x, y)`:** позволяет сценарию автоматизации программно переключать режим приближения без нажатия клавиш.
- **Sidecar-файл:** если во время записи зафиксировано хотя бы одно событие зума, рядом с видео сохраняется файл `<video>.zoom.json` с таймкодами, координатами и параметрами анимации.

### 2. Локальная постобработка (`apply_zoom.py`)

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

## Тестирование

Для запуска юнит-тестов выполните из корневой директории проекта:

```bash
python -m pytest -v
```

---

## API Эндпоинты сервера

| Метод  | Путь                 | Описание                                                                                                                                                                     |
| :----- | :------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST` | `/upload`            | Принимает `multipart/form-data` (`company_name`, `file` и опциональный `sidecar`), сохраняет файлы в PostgreSQL и при наличии sidecar запускает постобработку zoom в FFmpeg. |
| `POST` | `/jobs/<id>/process` | Запускает постобработку zoom для существующей записи по её `id` и обновляет `processed_video_url` в базе данных.                                                             |
| `GET`  | `/get_video_url`     | Принимает query-параметр `?company_name=<name>`. Возвращает `video_url`, `processed_video_url` и `status` (или `404`, если компания не найдена).                             |
| `GET`  | `/media/<filename>`  | Раздаёт загруженные и обработанные видеофайлы напрямую через Apache для воспроизведения в браузере.                                                                          |
| `GET`  | `/videos`            | Возвращает список всех записей из базы данных PostgreSQL.                                                                                                                    |

---

## Программный интерфейс клиента (`video_client.py`)

Модуль предоставляет две функции для интеграции в сторонние скрипты:

- `UploadVideo(server_url: str, video_path: str, company_name: str) -> str` — загружает видеофайл (и связанный `<video>.zoom.json`, если он существует) на сервер и возвращает ссылку на обработанное или исходное видео.
- `GetVideoURL(server_url: str, company_name: str) -> str` — запрашивает актуальную ссылку на видео по названию компании.
