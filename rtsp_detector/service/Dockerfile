FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.7.1 torchvision==0.22.1 \
    && pip install --no-cache-dir ultralytics==8.3.203 av==15.1.0
WORKDIR /models
COPY worker.py /app/worker.py
CMD ["python", "-u", "/app/worker.py"]
