FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install the package with its test dependencies
COPY pyproject.toml ./
COPY bot ./bot
RUN pip install --no-cache-dir ".[dev,ctrader]"

COPY config ./config
COPY tests ./tests

# Run as a non-root user
RUN useradd --create-home botuser \
    && mkdir -p /app/data \
    && chown -R botuser:botuser /app
USER botuser

CMD ["python", "-m", "bot.main"]
