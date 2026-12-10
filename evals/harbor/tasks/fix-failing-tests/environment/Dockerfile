FROM python:3.12-slim
RUN pip install --no-cache-dir pytest==8.3.3
WORKDIR /app
COPY pricing.py test_pricing.py /app/
