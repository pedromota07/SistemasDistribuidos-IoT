FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY camera_app ./camera_app
COPY tests ./tests
USER 10001:10001
CMD ["python", "-m", "camera_app.main"]
