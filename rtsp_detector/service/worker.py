"""Local inference on a self-contained fMP4 GOP supplied by the relay."""
import io
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

import av
import torch
from ultralytics import YOLO


def detect(model, data):
    with av.open(io.BytesIO(data), format="mp4") as clip:
        last = None
        for frame in clip.decode(video=0):
            last = frame
        if last is None or last.pts is None:
            raise ValueError("No timestamped frame")
        pts = float(last.pts * last.time_base)
        image = last.to_ndarray(format="bgr24")
    result = model.predict(image, imgsz=416, conf=0.35, max_det=40,
                           device="cpu", verbose=False)[0]
    boxes = [{"xyxy": xyxy, "label": result.names[int(cls)]}
             for xyxy, cls in zip(result.boxes.xyxyn.tolist(), result.boxes.cls.tolist())]
    return {"pts": pts, "boxes": boxes}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/detect":
            return self.send_error(404)
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 5 * 1024 * 1024:
            return self.send_error(413)
        try:
            body = json.dumps(detect(self.server.model, self.rfile.read(size))).encode()
        except Exception as exc:
            self.log_error("Inference failed: %s", exc)
            return self.send_error(422)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        if code != 200:
            super().log_request(code, size)


if __name__ == "__main__":
    torch.set_num_threads(1)
    with HTTPServer(("0.0.0.0", 8080), Handler) as server:
        server.model = YOLO("yolo11n.pt")
        print("YOLO ready")
        server.serve_forever()
