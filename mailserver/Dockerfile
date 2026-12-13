FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 tcpdump \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY common/ common/
COPY mailserver/ mailserver/
ENV PYTHONUNBUFFERED=1
EXPOSE 2525/tcp
CMD ["python", "-m", "mailserver.server"]
