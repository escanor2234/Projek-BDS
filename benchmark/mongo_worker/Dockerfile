FROM python:3.12-slim
RUN pip install --no-cache-dir pymongo==4.13.2 dnspython==2.7.0
WORKDIR /app
COPY worker.py .
USER 65534:65534
ENTRYPOINT ["python", "-B", "-u", "/app/worker.py"]
