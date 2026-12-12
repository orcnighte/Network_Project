FROM python:3.12-slim
WORKDIR /app
COPY common/ common/
COPY client/ client/
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "client.cli"]
