FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    PIP_DEFAULT_TIMEOUT=60 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 cellgroup \
    && useradd -u 10001 -g cellgroup -m -s /usr/sbin/nologin celluser

WORKDIR /app
COPY pyproject.toml /app/pyproject.toml
COPY smart_cell /app/smart_cell
COPY tests /app/tests

RUN pip install --no-cache-dir . \
    && mkdir -p /workspace/state /workspace/sandbox_env \
    && chown -R celluser:cellgroup /workspace

USER celluser:cellgroup
WORKDIR /workspace
EXPOSE 37429

ENTRYPOINT ["python3", "-m", "smart_cell.cli"]
CMD ["demo", "--state-dir", "/workspace/state", "--env-dir", "/workspace/sandbox_env"]
