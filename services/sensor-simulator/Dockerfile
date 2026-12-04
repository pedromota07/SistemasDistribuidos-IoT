FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY services/sensor-simulator/app ./app
COPY services/sensor-ingestor/ingestion/__init__.py services/sensor-ingestor/ingestion/contract.py services/sensor-ingestor/ingestion/influx.py ./ingestion/
USER 10001:10001
CMD ["python", "-m", "app.main"]
