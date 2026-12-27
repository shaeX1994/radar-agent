FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RADAR_MOCK_MODE=true

COPY pyproject.toml README.md ./
COPY configs ./configs
COPY skills ./skills
COPY src ./src
COPY evals ./evals

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir .

ENTRYPOINT ["radar-agent"]
CMD ["run", "--kind", "url", "--mock", "--thread-id", "docker-demo", "--scenario", "hallucination_then_fix"]
