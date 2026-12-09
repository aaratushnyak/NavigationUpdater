FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir .

COPY backend ./backend
COPY frontend ./frontend

ENV DOWNLOAD_DIR=/downloads \
    HOST=0.0.0.0 \
    PORT=8080

RUN mkdir -p /downloads
VOLUME ["/downloads"]
EXPOSE 8080

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8080"]
