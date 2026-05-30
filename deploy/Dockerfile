FROM python:3.12-slim

WORKDIR /app

# Install deps from pyproject.toml before copying the rest of the source
# so Docker can cache the layer when only source files change.
COPY pyproject.toml .
RUN pip install --no-cache-dir .

COPY . .

ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "-m", "jobs.daily_sync"]
