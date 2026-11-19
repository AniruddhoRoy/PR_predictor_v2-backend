FROM python:3.14.5-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8001

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py *.sql ./
COPY routes ./routes
COPY admin_web ./admin_web
EXPOSE 8001
CMD ["python", "run.py"]
