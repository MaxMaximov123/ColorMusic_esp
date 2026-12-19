"""Local, single-flight camera inference; yield the RTX to other compute jobs."""
import json
import multiprocessing
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class GPU:
    def __init__(self):
        import pynvml as nv
        nv.nvmlInit()
        self.nv = nv
        # Compose exposes exactly one GPU, independently of its host index.
        self.handle = nv.nvmlDeviceGetHandleByIndex(0)

    def pids(self):
        return {p.pid for p in self.nv.nvmlDeviceGetComputeRunningProcesses(self.handle)}

    def free_for(self, owner):
        return (not self.pids().difference({owner})
                and self.nv.nvmlDeviceGetMemoryInfo(self.handle).free >= 1024**3)


def infer(data, device, model, size, confidence, max_det, owner, guard_gpu):
    from inference import detect
    if guard_gpu and owner is None:
        # Check again after cold imports. NVML reports host PIDs even when
        # Python runs inside a PID namespace. Identify our single new context.
        import torch
        gpu = GPU()
        if not gpu.free_for(None):
            return None, None
        # A device allocation also forces a context on lazy CUDA runtimes.
        torch.empty(1, device=device)
        pids = gpu.pids()
        if len(pids) != 1:
            return None, None
        owner = pids.pop()
    return owner, detect(data, device, model, size, confidence, max_det)


class DetectorServer(HTTPServer):
    def __init__(self, address):
        self.device = os.getenv("YOLO_DEVICE", "cpu")
        self.model = os.getenv("YOLO_MODEL", "yolo11n.pt")
        self.size = int(os.getenv("YOLO_IMGSZ", "320"))
        self.confidence = float(os.getenv("YOLO_CONF", "0.35"))
        self.max_det = int(os.getenv("YOLO_MAX_DET", "40"))
        if not 0 <= self.confidence <= 1:
            raise ValueError("YOLO_CONF must be between 0 and 1")
        if not 1 <= self.max_det <= 1000:
            raise ValueError("YOLO_MAX_DET must be between 1 and 1000")
        if self.size not in range(160, 1281, 32):
            raise ValueError("YOLO_IMGSZ must be 160..1280 in steps of 32")
        if self.device not in ("cpu", "cuda:0"):
            raise ValueError("Expected cpu or cuda:0")
        yield_if_busy = os.getenv("YOLO_YIELD_IF_BUSY", "true").strip().lower()
        if yield_if_busy not in ("true", "false"):
            raise ValueError("YOLO_YIELD_IF_BUSY must be true or false")
        self.gpu = GPU() if self.device == "cuda:0" and yield_if_busy == "true" else None
        self.pool = self.owner = None
        self.last_request = 0
        super().__init__(address, Handler)

    def release(self):
        if self.pool is not None:
            self.pool.terminate()
            self.pool.join()
            self.pool = self.owner = None
            print("Released inference process", flush=True)

    def service_actions(self):
        if self.pool is not None:
            try:
                if time.monotonic() - self.last_request > 15 or (self.gpu and not self.gpu.free_for(self.owner)):
                    self.release()
            except Exception:
                self.release()  # No reliable GPU telemetry: yield the card.

    def sample(self, data):
        try:
            if self.gpu and not self.gpu.free_for(self.owner):
                self.release()
                return None
            if self.pool is None:
                self.pool = multiprocessing.get_context("spawn").Pool(1)
            args = (data, self.device, self.model, self.size, self.confidence, self.max_det,
                    self.owner, self.gpu is not None)
            job = self.pool.apply_async(infer, args)
            deadline = time.monotonic() + 180
            while not job.ready():
                job.wait(0.5)
                if self.gpu:
                    pids = self.gpu.pids()
                    # During the very first call we don't know the child's
                    # host PID until it has initialized CUDA and replied.
                    conflict = bool(pids - {self.owner}) if self.owner is not None else len(pids) > 1
                    if conflict:
                        self.release()
                        return None
                if time.monotonic() > deadline:
                    raise TimeoutError("Inference timed out")
            self.owner, result = job.get()
            if result is None:
                self.release()
            self.last_request = time.monotonic()
            return result
        except Exception:
            self.release()
            raise

    def server_close(self):
        self.release()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/detect":
            return self.send_error(404)
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 16 * 1024 * 1024:
            return self.send_error(413)
        try:
            result = self.server.sample(self.rfile.read(size))
        except Exception as exc:
            self.log_error("Inference failed: %s", exc)
            return self.send_error(422)
        if result is None:
            self.send_response(204)
            self.end_headers()
            return
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        if code not in (200, 204):
            super().log_request(code, size)


if __name__ == "__main__":
    os.nice(10)
    with DetectorServer(("0.0.0.0", 8080)) as server:
        policy = ("yield" if server.gpu else "shared") if server.device == "cuda:0" else "n/a"
        print(f"YOLO ready (on demand): {server.model}, {server.size}px, {server.device}, conf={server.confidence}, max_det={server.max_det}, gpu_policy={policy}", flush=True)
        server.serve_forever()
