FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src src
RUN pip install --no-cache-dir '.[api,redis,telemetry]' && useradd --create-home gateway && mkdir /data && chown gateway /data
USER gateway
ENV GATEWAY_DB=/data/ledger.sqlite
EXPOSE 8000
CMD ["uvicorn","llm_gateway.api:app","--host","0.0.0.0","--port","8000"]
