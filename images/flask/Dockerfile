FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    blinker==1.9.0 \
    click==8.1.8 \
    itsdangerous==2.2.0 \
    jinja2==3.1.6 \
    markupsafe==3.0.3 \
    werkzeug==3.1.3 \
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
