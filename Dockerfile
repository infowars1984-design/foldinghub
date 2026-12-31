FROM python:3.12-slim
WORKDIR /app
COPY server/requirements.txt server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
COPY server server
COPY data data
COPY tools tools
WORKDIR /app/server
ENV DB=/data/jobs.db RESULTS=/data/results
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
