FROM python:3.12-slim-bookworm

ARG VERSION=dev
LABEL org.opencontainers.image.title="WhistleBridge" \
      org.opencontainers.image.description="Local-first worker-rights, ESG, and listing complaint router" \
      org.opencontainers.image.source="https://github.com/wublinux/whistlebridge" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WHISTLEBRIDGE_HOST=0.0.0.0 \
    WHISTLEBRIDGE_PORT=8787 \
    WHISTLEBRIDGE_DATA_DIR=/data

WORKDIR /app
COPY . /app

RUN groupadd --gid 10001 whistlebridge \
    && useradd --uid 10001 --gid whistlebridge --no-create-home --shell /usr/sbin/nologin whistlebridge \
    && mkdir -p /data \
    && chown -R whistlebridge:whistlebridge /data /app

USER 10001:10001
VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=2)" || exit 1

CMD ["python", "web/app.py"]
