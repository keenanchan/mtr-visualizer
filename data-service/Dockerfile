FROM python:3.11-slim

WORKDIR /app

# postgresql-client provides pg_isready for the startup wait loop.
# All Python deps ship manylinux wheels, so no compiler toolchain is needed.
COPY requirements.txt .
RUN apt-get update && \
    apt-get install -y --no-install-recommends postgresql-client && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir -r requirements.txt

COPY extract_from_raw.sh .

RUN useradd --create-home app
USER app

ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["bash", "extract_from_raw.sh"]
