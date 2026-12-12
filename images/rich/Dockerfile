FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    markdown-it-py==4.3.0 \
    pygments==2.21.0 \
    typing-extensions==4.16.0 \
    attrs==26.1.0 \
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
