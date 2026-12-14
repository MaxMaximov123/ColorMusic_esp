FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
ARG TORCH_VARIANT=cpu
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/${TORCH_VARIANT} torch==2.7.1 torchvision==0.22.1 \
    && pip install --no-cache-dir ultralytics==8.3.203 av==15.1.0
RUN if [ "$TORCH_VARIANT" != cpu ]; then pip install --no-cache-dir nvidia-ml-py==12.575.51; fi
WORKDIR /models
COPY worker.py inference.py /app/
CMD ["python", "-u", "/app/worker.py"]
