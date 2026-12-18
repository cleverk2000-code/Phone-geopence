FROM python:3.13-alpine

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY server.py snapshot.py snapshot.js /app/
CMD ["python3", "/app/server.py"]
