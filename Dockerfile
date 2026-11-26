FROM node:24-slim AS webui
WORKDIR /build
RUN npm install --global pnpm@12.4.1
COPY webui/package.json webui/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY webui/ ./
RUN pnpm build

FROM python:3.14-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 APEIRIA_DEPLOYMENT=container
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.13.6
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY apeiria/ ./apeiria/
COPY bot.py ./
RUN uv sync --locked --no-dev
COPY --from=webui /build/dist/ ./webui/dist/
EXPOSE 8080
ENTRYPOINT ["/app/.venv/bin/apeiria"]
CMD ["run"]
