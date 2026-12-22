FROM node:24-bookworm-slim AS frontend
WORKDIR /src
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 FRONTEND_DIST=/app/frontend/dist
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-postgres.txt \
    && useradd -m -u 10001 mission \
    && mkdir -p /data && chown mission:mission /data
COPY backend/ backend/
COPY --from=frontend /src/dist frontend/dist/
USER mission
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"
CMD ["uvicorn","backend.main:app","--host","0.0.0.0","--port","8000","--workers","1"]
