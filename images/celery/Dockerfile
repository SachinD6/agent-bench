FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    billiard==4.3.2 \
    kombu==5.7.0 \
    vine==5.1.0 \
    click==8.5.1 \
    click-didyoumean==0.3.1 \
    click-repl==0.4.1 \
    click-plugins==1.1.1.2 \
    python-dateutil==4.0.0 \
    tzlocal==5.4.5 \
    tzdata==2026.6 \
    pyyaml==6.0.4 \
    msgpack==1.2.4 \
    pydantic==2.14.4 \
    redis==8.2.0 \
    freezegun==1.5.5 \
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
