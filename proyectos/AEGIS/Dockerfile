FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home aegis
COPY app.py domain.py storage.py gateway.py history.py ui.py laboratory.py authentication.py mcp_adapter.py bootstrap.py ./
COPY web ./web
COPY migrations ./migrations
RUN mkdir var && chown aegis:aegis var
USER aegis
EXPOSE 4322
CMD ["uvicorn", "app:create_app", "--factory", "--host", "0.0.0.0", "--port", "4322"]
