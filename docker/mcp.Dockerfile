FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN python -m pip install --no-cache-dir mcp==1.21.2 pydantic==2.12.4 pydantic-settings==2.11.0
WORKDIR /srv
COPY app/repositories/db.py app/repositories/db.py
COPY app/integrations/mcp_server.py app/integrations/mcp_server.py
USER 65532:65532
ENTRYPOINT ["python","-m","app.integrations.mcp_server","/catalog.sqlite3"]
