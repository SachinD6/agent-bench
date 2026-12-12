FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    starlette==1.10.0 \
    anyio==4.16.0 \
    pydantic==2.14.4 \
    typing-extensions==4.16.0 \
    typing-inspection==0.4.5 \
    annotated-doc==0.0.7 \
    opentelemetry-api==1.45.0 \
    opentelemetry-sdk==1.45.0 \
    typer==0.29.3 \
    strawberry-graphql==0.345.3 \
    a2wsgi==1.10.11 \
    httpx==0.29.0 \
    httpx2==2.18.1 \
    jinja2==3.1.6 \
    python-multipart==0.0.34 \
    email-validator==2.4.0 \
    pydantic-settings==2.16.4 \
    pydantic-extra-types==2.11.1 \
    itsdangerous==2.2.0 \
    pyyaml==6.0.4 \
    dirty-equals==0.11 \
    inline-snapshot==0.37.1 \
    sqlmodel==0.0.50 \
    flask==3.1.3 \
    pwdlib==0.4.2 \
    argon2-cffi==25.1.0 \
    pyjwt==2.15.1 \
    trio==0.35.0 \
    pytest-timeout==2.4.0 \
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
