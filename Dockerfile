# T9 container image. Build and run through compose.yaml (`docker compose up -d`);
# see QUICKSTART-Docker.md.

# ---- Frontend build ---------------------------------------------------------
FROM node:22-slim AS frontend
WORKDIR /src/web/frontend
COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/frontend/ ./
# The Library imports tag_vocab.json from the repo root at build time.
COPY tag_vocab.json /src/tag_vocab.json
RUN npm run build

# ---- Runtime ----------------------------------------------------------------
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    T9_DOCKER=1 \
    CODEX_HOME=/data/codex \
    CLAUDE_CONFIG_DIR=/data/claude \
    DISABLE_AUTOUPDATER=1 \
    AGY_HOME=/data/agy \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt web/requirements_web.txt ./
RUN pip install -r requirements.txt -r requirements_web.txt && rm requirements_web.txt

COPY . .
COPY --from=frontend /src/web/frontend/dist web/frontend/dist

# All runtime state lives in /data. The app writes these paths relative to the
# repo root, so each one is a symlink into the volume (created dangling here;
# the entrypoint creates the targets).
RUN useradd --uid 1000 --create-home t9 \
 && for f in database.db settings.json .env ip_cache.db translate.log \
             covers illustrations epub_cache output logs sitemaps; do \
        rm -rf "/app/$f"; ln -s "/data/$f" "/app/$f"; \
    done \
 && for f in cedict.db cedict_ts.u8; do \
        rm -rf "/app/web/$f"; ln -s "/data/$f" "/app/web/$f"; \
    done

# Only login/privilege wrappers ship here. Admin installs binaries into /data.
COPY docker/claude-wrapper.sh /usr/local/bin/claude
COPY docker/codex-wrapper.sh /usr/local/bin/codex
COPY docker/agy-wrapper.sh /usr/local/bin/agy
COPY docker/entrypoint.sh /usr/local/bin/t9-entrypoint
RUN chmod 755 /usr/local/bin/claude /usr/local/bin/t9-entrypoint /usr/local/bin/codex /usr/local/bin/agy

VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=8).status == 200 else 1)"

ENTRYPOINT ["t9-entrypoint"]
CMD ["admin"]
