# Multi-stage, non-root image for the Executive Service.
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN python -m venv /venv && /venv/bin/pip install --upgrade pip && /venv/bin/pip install .

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH="/venv/bin:$PATH" APP_ENV=production
RUN useradd --system --uid 10001 --home /app app
COPY --from=build /venv /venv
USER app
WORKDIR /app
EXPOSE 8010
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8010/healthz').status==200 else 1)"
CMD ["uvicorn", "executive_service.main:app", "--host", "0.0.0.0", "--port", "8010", "--workers", "2", "--timeout-graceful-shutdown", "120", "--no-access-log"]
