ARG PONTO_NODE_BASE=node:24-slim
ARG PONTO_PYTHON_BASE=python:3.12-slim
ARG PONTO_RUNTIME_BASE=runtime_default
FROM ${PONTO_NODE_BASE} AS frontend
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM ${PONTO_PYTHON_BASE} AS runtime_default
WORKDIR /srv/ponto-web
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PONTO_WEB_DATABASE=/data/ponto-web.sqlite3
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 ponto && useradd --no-create-home --uid 10001 --gid 10001 ponto \
    && mkdir /data && chown 10001:10001 /data && chmod 0700 /data
FROM ${PONTO_RUNTIME_BASE} AS runtime
COPY --chown=10001:10001 app /srv/ponto-web/app
COPY --from=frontend --chown=10001:10001 /src/app/static /srv/ponto-web/app/static
COPY scripts/deploy/health.py /usr/local/bin/ponto-health
USER 10001:10001
EXPOSE 8000
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
