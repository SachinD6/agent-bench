FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    openai==3.68.0 \
    pydantic==2.14.4 \
    griffelib==2.4.1 \
    typing-extensions==4.16.0 \
    requests==2.34.2 \
    websockets==17.4 \
    mcp==2.3.0 \
    certifi==2026.11.20 \
    httpx2==2.18.1 \
    pyjwt==2.15.1 \
    python-multipart==0.0.34 \
    starlette==1.10.0 \
    urllib3==2.8.0 \
    pytest-asyncio==1.5.0 \
    pytest-mock==3.17.0 \
    aiosqlite==0.22.1 \
    fakeredis==2.41.0 \
    cryptography==50.0.2 \
    inline-snapshot==0.37.1 \
    sqlalchemy==2.1.10 \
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
