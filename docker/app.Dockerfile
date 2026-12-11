FROM --platform=linux/amd64 node:20.19.5-bookworm-slim AS ui
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN corepack enable && corepack prepare pnpm@9.15.9 --activate && pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM --platform=linux/amd64 python:3.12.9-slim-bookworm AS app
ARG GIT_COMMIT=unknown
ARG BUILD_DATE=unknown
ENV MUSEUM_BUILD_COMMIT=${GIT_COMMIT} MUSEUM_BUILD_DATE=${BUILD_DATE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=/state/models MUSEUM_DATA_DIR=/state SERVE_FRONTEND=true DOCKER_CONTAINER=true
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libgl1 libglib2.0-0 ca-certificates curl && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch && pip install --no-cache-dir -r requirements.txt
COPY backend/ ./backend/
COPY ingest/ ./ingest/
COPY db/ ./db/
COPY --from=ui /src/frontend/dist ./frontend/dist
COPY docker/build-content/ /opt/museum/content/
COPY docker/build-content/BUILD_MANIFEST.json /app/BUILD_MANIFEST.json
COPY docker/verify-content.py /usr/local/bin/verify-content.py
COPY docker/app-entrypoint.sh /usr/local/bin/museum-entrypoint
RUN chmod 755 /usr/local/bin/museum-entrypoint && useradd --uid 10001 --create-home museum && mkdir -p /state && chown -R museum:museum /state /opt/museum/content
USER museum
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/museum-entrypoint"]
