# syntax=docker/dockerfile:1

# ---- build: resolve as dependências com o uv a partir do uv.lock ----
FROM python:3.14-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# ---- runtime: python slim, usuário não-root ----
FROM python:3.14-slim AS runtime
# upgrade: aplica as correções de segurança do Debian já publicadas (Trivy).
# pip removido: o runtime não instala pacotes, e o pip traz dependências vendorizadas.
RUN apt-get update \
    && apt-get upgrade --yes \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes pip \
    && rm -rf /usr/local/bin/pip* \
    && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin api \
    && mkdir -p /app/certs
# Certificados do RDS, para o sslmode=verify-full. As pastas já existem: se o ADD as
# criasse, herdariam o 644 e o usuário não-root não conseguiria entrar nelas.
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /app/certs/global-bundle.pem
COPY --from=builder /app/.venv /app/.venv
WORKDIR /app
COPY alembic.ini ./
COPY alembic ./alembic
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
# newrelic-admin liga o agente e troca de processo (exec): o Python segue como PID 1.
# Consumidor e migração usam a mesma imagem com outro comando (k8s/).
CMD ["newrelic-admin", "run-program", "python", "-m", "video_api.main"]
