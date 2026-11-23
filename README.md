## Video Capture & Upload Service

Проект состоит из двух независимых компонентов: 

1. **Server (server/)** — веб-сервис на базе **Apache** (Reverse Proxy) и **Node.js (Express)** с базой данных **PostgreSQL 16**, развёрнутый в двух изолированных контейнерах через **Docker Compose**.
2. **Client (client/)** — Python-рекордер на базе **Playwright** для записи сценариев из input.csv, загрузки готовых видео на сервер и их автоматического предпросмотра в браузере.

## Структура проекта

```
recorder/
├── server/                 # Веб-сервис и база данных (Docker Compose)
│   ├── Dockerfile          # Сборка образа Apache + Node.js
│   ├── docker-compose.yml  # Конфигурация сервисов web (Apache+Node) и db (PostgreSQL)
│   ├── apache-node.conf    # Настройка VirtualHost и Reverse Proxy для Apache
│   ├── .env.example        # Шаблон переменных окружения для БД
│   ├── web_service.js      # Код веб-сервера на Express + pg
│   └── package.json        # Зависимости Node.js
│
├── client/                 # Автоматизация записи и клиент API (Python)
│   ├── video/              # Локально записанные видеофайлы
│   ├── capture_video.py    # Точка входа для запуска записи и загрузки
│   ├── video_client.py     # Клиентский модуль (UploadVideo, GetVideoURL)
│   ├── qscript.py          # Логика записи видео в браузере
│   ├── input.csv           # Входные данные компаний
│   └── requirements.txt    # Зависимости Python
│
├── .gitignore              # Исключения для Git
└── README.md               # Документация проекта
```

## Требования

- **Docker** и **Docker Compose** (Docker Desktop для Windows/macOS или Docker Engine для Linux).
- **Python** версии **3.10+**.

## Установка и запуск

#### Шаг 1. Запуск серверной части (Docker Compose)

1. Перейдите в директорию server/ и создайте файл .env из шаблона: 

```bash
cd server
cp .env.example .env
```

_(Для Windows CMD используйте copy .env.example .env)._

2. Соберите и запустите контейнеры в фоновом режиме: 

```bash
docker compose up --build -d
```

Сервер станет доступен по адресу **http://127.0.0.1:8000** (внешние запросы принимает Apache на порту 8000, статику из /media отдаёт напрямую, а API-запросы проксирует в Node.js). 

Для остановки контейнеров используйте: 

```bash
docker compose down
```

#### Шаг 2. Настройка и запуск клиента (Python)

1. В новом окне терминала перейдите в директорию client/, установите зависимости и браузер Chromium для Playwright: 

```bash
cd client
pip install -r requirements.txt
python -m playwright install chromium
```

2. Запустите рекордер в нужном режиме:

- **Запись, загрузка на сервер и предпросмотр (5 секунд на каждое видео):** 

```bash
python capture_video.py --server http://127.0.0.1:8000 --view-seconds 5
```

- **Запись, загрузка и ручной режим предпросмотра (окно браузера ждёт нажатия Enter):** 

```bash
python capture_video.py --server http://127.0.0.1:8000 --view-seconds 0
```

- **Автономный режим (только локальная запись без отправки на сервер):** 

```bash
python capture_video.py
```

## API Эндпоинты сервера

| Метод  | Путь                | Описание                                                                                                                                                  |
| :----- | :------------------ | :-------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `POST` | `/upload`           | Принимает multipart/form-data (company_name, file), сохраняет видео и обновляет запись в PostgreSQL (upsert). Возвращает JSON с company_name и video_url. |
| `GET`  | `/get_video_url`    | Принимает query-параметр `?company_name=<name>`. Возвращает `video_url` или `404`, если компания не найдена.                                              |
| `GET`  | `/media/<filename>` | Раздаёт загруженные видеофайлы напрямую через Apache для воспроизведения в браузере.                                                                      |
| `GET`  | `/videos`           | Возвращает список всех записей из базы данных PostgreSQL.                                                                                                 |

## Программный интерфейс клиента (video_client.py)

Модуль предоставляет две функции для интеграции в сторонние скрипты: 

- UploadVideo(server_url: str, video_path: str, company_name: str) -> str — загружает файл на сервер и возвращает прямую ссылку на видео.
- GetVideoURL(server_url: str, company_name: str) -> str — запрашивает ссылку на видео по названию компании.
