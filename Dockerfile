FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml constraints.txt README.md ./
COPY src ./src
RUN pip install --no-cache-dir -c constraints.txt ".[postgres]" \
    && useradd --create-home portaria && mkdir /app/data && chown portaria /app/data
USER portaria
EXPOSE 8000
# Dentro do contêiner precisa ouvir em 0.0.0.0; o compose publica só em 127.0.0.1.
CMD ["uvicorn", "portaria.web:criar_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
