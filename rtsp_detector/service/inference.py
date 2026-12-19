"""Loaded in the inference process only, so the HTTP service owns no CUDA context."""
import io

import av
import cv2
import torch
from ultralytics import YOLO

model = None


def detect(data, device, model_path, imgsz, confidence, max_det=40):
    global model
    if model is None:
        torch.set_num_threads(1)
        cv2.setNumThreads(1)
        if device.startswith("cuda"):
            torch.backends.cudnn.benchmark = True
        model = YOLO(model_path, task="detect")
    with av.open(io.BytesIO(data), format="mp4") as clip:
        clip.streams.video[0].thread_count = 1
        last = None
        for frame in clip.decode(video=0):
            last = frame
        if last is None or last.pts is None:
            raise ValueError("No timestamped frame")
        pts = float(last.pts * last.time_base)
        image = last.to_ndarray(format="bgr24")
    result = model.predict(image, imgsz=imgsz, conf=confidence, max_det=max_det, batch=1,
                           device=device, half=device.startswith("cuda"), verbose=False)[0]
    boxes = [{"xyxy": xyxy, "label": result.names[int(cls)], "confidence": round(conf, 4)}
             for xyxy, cls, conf in zip(result.boxes.xyxyn.tolist(), result.boxes.cls.tolist(),
                                        result.boxes.conf.tolist())]
    return {"pts": pts, "boxes": boxes}
