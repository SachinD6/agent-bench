FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONPATH=/app/src

WORKDIR /app
COPY . /app

RUN git init -q \
    && git config user.email "agent-bench@localhost" \
    && git config user.name "agent-bench" \
    && git add -f -A \
    && git commit -qm "base snapshot bb695aaecdef95832d167fc1d508921745aa824e"

RUN pip install --no-cache-dir pytest==9.2.0

CMD ["sleep", "infinity"]
