FROM python:3.12-slim
WORKDIR /app
COPY common/ common/
COPY nameserver/ nameserver/
ENV PYTHONUNBUFFERED=1
EXPOSE 53/udp
CMD ["python", "-m", "nameserver.server"]
