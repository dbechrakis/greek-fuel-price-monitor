# The forecast API in a small, non-root image. It serves the daily snapshot (a release asset) and holds no other state:
# no database driver, no model library and no secret are in the image.
#   docker build -t fuel-api .
#   docker run --rm -p 8000:8000 --read-only --tmpfs /tmp fuel-api      # then http://127.0.0.1:8000/docs
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONPATH=/app/src
WORKDIR /app

COPY requirements-api.txt .
RUN pip install --no-cache-dir -r requirements-api.txt \
 && useradd --system --uid 10001 --no-create-home api

COPY src/fuelmon/__init__.py src/fuelmon/api.py src/fuelmon/

USER api
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"
# No access log: it would record client addresses.
CMD ["uvicorn", "fuelmon.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
