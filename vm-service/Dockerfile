FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY nexora ./nexora
COPY apps/dashboard ./apps/dashboard
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini
COPY scripts ./scripts
RUN pip install --no-cache-dir .
EXPOSE 8000
USER 10001:10001
CMD ["uvicorn","nexora.api:app","--host","0.0.0.0","--port","8000"]
