FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    apache2 \
    ffmpeg \
    python3 \
    curl \
    && a2enmod proxy proxy_http \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY package*.json ./
RUN npm install --omit=dev

COPY web_service.js apply_zoom.py schema.sql ./
COPY apache-node.conf /etc/apache2/sites-available/000-default.conf

RUN mkdir -p /app/uploads && chown -R www-data:www-data /app/uploads

ENV DEEPSEEK_API_KEY=""
ENV DEEPSEEK_MODEL="deepseek-chat"

EXPOSE 80

CMD ["sh", "-c", "node /app/web_service.js & exec apache2ctl -D FOREGROUND"]
