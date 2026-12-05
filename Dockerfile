# Imagem única do gêmeo digital (API + painel) e do mundo simulado
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
WORKDIR /app

COPY pyproject.toml README.md ./
COPY simulator ./simulator
COPY twin ./twin
COPY models ./models
RUN pip install --no-cache-dir ".[broker]"

COPY dashboard ./dashboard
COPY scripts ./scripts
COPY docs ./docs

EXPOSE 8000
CMD ["python", "-m", "twin", "--host", "0.0.0.0", "--port", "8000"]
