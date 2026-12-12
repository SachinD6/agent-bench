FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    aiosqlite==0.22.1 \
    alembic==1.20.1 \
    apprise==2.4.0 \
    asyncpg==0.32.0 \
    click==8.5.1 \
    cryptography==51.0.1 \
    dateparser==1.5.1 \
    docker==7.2.0 \
    jinja2==3.1.6 \
    jinja2-humanize-extension==0.4.1 \
    pytz==2026.6 \
    readchar==4.2.2 \
    redis==8.2.0 \
    sqlalchemy==2.1.10 \
    greenlet==3.5.6 \
    cyclopts==5.7.5 \
    amplitude-analytics==1.3.0 \
    anyio==4.16.0 \
    asgi-lifespan==2.1.0 \
    cachetools==8.0.5 \
    certifi==2026.11.20 \
    cloudpickle==3.1.3 \
    coolname==5.0.0 \
    exceptiongroup==1.3.2 \
    fastapi==0.165.2 \
    fsspec==2026.9.0 \
    graphviz==0.21 \
    griffe==2.4.1 \
    httpcore==1.0.9 \
    httpx==0.29.0 \
    humanize==4.17.0 \
    jsonpatch==1.48 \
    jsonschema==4.26.0 \
    opentelemetry-api==1.46.1 \
    opentelemetry-sdk==1.46.1 \
    opentelemetry-distro==0.67b1 \
    opentelemetry-exporter-otlp==1.46.1 \
    opentelemetry-instrumentation==0.67b1 \
    opentelemetry-instrumentation-logging==0.67b1 \
    opentelemetry-instrumentation-system-metrics==0.67b1 \
    opentelemetry-test-utils==0.67b1 \
    packaging==26.4 \
    pathspec==1.1.1 \
    pendulum==3.3.0 \
    prometheus-client==0.26.0 \
    pydantic==2.14.4 \
    pydantic_extra_types==2.11.1 \
    pydantic_settings==2.16.4 \
    python-dateutil==2.9.0.post0 \
    python-slugify==9.2.1 \
    pyyaml==6.0.4 \
    rfc3339-validator==0.1.4 \
    rich==15.0.0 \
    ruamel.yaml==0.19.1 \
    sniffio==1.3.1 \
    starlette==1.10.0 \
    toml==0.10.2 \
    typing_extensions==4.16.0 \
    uvicorn==0.56.0 \
    websockets==17.4 \
    whenever==0.11.0 \
    semver==3.2.1 \
    pluggy==1.7.0 \
    pydocket==0.34.0 \
    pytest-asyncio==1.5.0 \
    numpy==2.5.5 \
    respx==0.23.1 \
    pytest-env==1.10.1 \
    pytest-timeout==2.4.0 \
    pytest-xdist==3.9.0 \
    pytest==9.2.0

WORKDIR /app
COPY . /app

RUN git init -q \
    && git config user.email "agent-bench@localhost" \
    && git config user.name "agent-bench" \
    && git add -f -A \
    && git commit -qm "base snapshot"

RUN pip install --no-cache-dir --no-deps -e /app

CMD ["sleep", "infinity"]
