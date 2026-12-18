# Receipted (Transaction ROI): one container with the API, the background worker and the built web app.
# Start command: `troi serve` (migrates, starts API + worker, seeds synthetic demo data when TROI_DEMO_MODE=true).

FROM node:22-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist /app/apps/web/dist
RUN useradd --create-home --uid 10001 troi && mkdir -p /app/var && chown -R troi /app/var
USER troi
EXPOSE 8000
CMD ["troi", "serve"]
