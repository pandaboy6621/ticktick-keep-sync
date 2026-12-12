FROM python:3.12-slim
RUN pip install --no-cache-dir gkeepapi requests
WORKDIR /app
COPY *.py /app/
ENV PYTHONUNBUFFERED=1
CMD ["python", "sync.py", "--loop"]
