# The service of homework 4: the API (agro/api), the agent of homework 3, its MCP server and the search of homework 2.
# Only requirements-service.txt: no torch, no OCR, no spaCy (about 1.5 GB). The models (.models) and the index, the
# databases and the caches (.cache) are not in the image: compose.yaml mounts them from the project folder.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AGRO_MODELS_DIR=/app/.models \
    HOME=/tmp

WORKDIR /app
COPY requirements-service.txt .
RUN pip install -r requirements-service.txt

# the user of the files mounted from the host (the first user of Ubuntu: 1000)
RUN useradd --uid 1000 --no-create-home app && mkdir -p /app/.cache /app/.models && chown app /app/.cache /app/.models
COPY --chown=app . .
USER app

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20m --retries=3 \
    CMD python -c "import json,sys,urllib.request as u; sys.exit(0 if json.load(u.urlopen('http://127.0.0.1:8000/api/health'))['status'] == 'ok' else 1)"
CMD ["uvicorn", "agro.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
