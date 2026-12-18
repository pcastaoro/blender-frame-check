"""Regression test for perspective overlays, caption compositing and audio passthrough."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import zipfile

import cv2
import numpy as np
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from check import seal


def image(bundle, name, mode=cv2.IMREAD_COLOR):
    im = cv2.imdecode(np.frombuffer(bundle.read(name), np.uint8), mode)
    if im is None:
        raise ValueError("Invalid image")
    return im


def composite(bundle, spec, i, frame):
    w, h = spec["size"]
    canvas = image(bundle, f"base/{i}.jpg")
    if canvas.shape != (h, w, 3):
        raise ValueError("Wrong base size")
    if "quad" in frame:
        layer = image(bundle, f"inset/{i}.jpg")
        rows, cols = layer.shape[:2]
        corners = np.float32([[0, 0], [cols-1, 0], [cols-1, rows-1], [0, rows-1]])
        transform = cv2.getPerspectiveTransform(corners, np.float32(frame["quad"]))
        cv2.warpPerspective(layer, transform, (w, h), dst=canvas,
                            flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_TRANSPARENT)
    sub = image(bundle, f"titles/{frame['title']}.png", cv2.IMREAD_UNCHANGED)
    height, width, channels = sub.shape
    x, y = spec["center"]
    left, top = x - width//2, y - height//2
    if channels != 4 or min(left, top) < 0 or left+width > w or top+height > h:
        raise ValueError("Caption out of bounds")
    roi = canvas[top:top+height, left:left+width]
    alpha = sub[:, :, 3:].astype("float32") / 255
    roi[:] = np.round(roi*(1-alpha) + sub[:, :, :3]*alpha).astype(np.uint8)
    return canvas


def encode(bundle, spec, audio, output):
    w, h = spec["size"]
    cmd = ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{w}x{h}", "-r", str(spec["fps"]), "-i", "-", "-i", str(audio),
           "-map", "0:v:0", "-map", "1:a:0", "-vf",
           "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-maxrate", "22M",
           "-bufsize", "33M", "-threads", "8", "-color_primaries", "bt709",
           "-color_trc", "bt709", "-colorspace", "bt709", "-c:a", "copy",
           "-movflags", "+faststart", str(output)]
    for key, value in spec.get("tags", {}).items():
        if key not in ("title", "artist") or not isinstance(value, str):
            raise ValueError("Invalid metadata")
        cmd[-1:-1] = ["-metadata", f"{key}={value}"]
    different = []
    with sp.Popen(cmd, stdin=sp.PIPE, stderr=sp.DEVNULL) as proc:
        for i, frame in enumerate(spec["frames"]):
            raw = composite(bundle, spec, i, frame).tobytes()
            if hashlib.sha256(raw).hexdigest() != frame["sha256"]:
                different.append(i)
            proc.stdin.write(raw)
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Encoder failed")
    return different


def validate(spec, output):
    streams = json.loads(sp.check_output(["ffprobe", "-v", "error", "-show_streams",
                                         "-of", "json", output]))["streams"]
    video, audio = streams
    if (video["codec_name"] != "h264" or video["pix_fmt"] != "yuv420p"
            or video["color_space"] != "bt709"
            or [video["width"], video["height"]] != spec["size"]
            or video["avg_frame_rate"] != f"{spec['fps']}/1"
            or int(video["nb_frames"]) != len(spec["frames"])
            or abs(float(video["duration"]) - float(audio["duration"])) > 1/spec["fps"]):
        raise ValueError("Stream mismatch")
    digest = sp.check_output(["ffmpeg", "-v", "error", "-i", output, "-map", "0:a",
                              "-c", "copy", "-f", "hash", "-"]).decode().strip()
    if digest != "SHA256=" + spec["audio"]:
        raise ValueError("Audio mismatch")
    sp.run(["ffmpeg", "-v", "error", "-xerror", "-i", output, "-f", "null", "-"], check=True)
    return streams


def remux(output, reference, cipher, different):
    # Remux from the actual encoded track time bases, without re-encoding.
    normalized = output.with_name("normalized.mp4")
    sp.run(["ffmpeg", "-v", "error", "-i", output, "-map", "0", "-c", "copy",
            "-movflags", "+faststart", normalized], check=True)
    output = normalized
    blob = reference.read_bytes()
    expected = cipher.decrypt(blob[:12], blob[12:], b"digest-v1").decode("ascii")
    if different or hashlib.sha256(output.read_bytes()).hexdigest() != expected:
        raise ValueError("Reference mismatch")
    print("All raw frames and the complete container match the reference.")
    return output


def verify_container(source, destination, reference):
    """Test packet-preserving remux independently from encoder variability."""
    cipher = AESGCM(base64.b64decode(os.environ.pop("FIXTURE_KEY"), validate=True))
    data = source.read_bytes()
    clear = cipher.decrypt(data[:12], data[12:], b"timeline-result-v1")
    result = io.BytesIO()
    with tempfile.TemporaryDirectory() as work:
        source_mp4 = Path(work) / "encoded.mp4"
        with zipfile.ZipFile(io.BytesIO(clear)) as bundle:
            source_mp4.write_bytes(bundle.read("result.mp4"))
            metrics = json.loads(bundle.read("metrics.json"))
        if hashlib.sha256(source_mp4.read_bytes()).hexdigest() != metrics["sha256"]:
            raise ValueError("Invalid input report")
        output = remux(source_mp4, reference, cipher, metrics["different"])
        sp.run(["ffmpeg", "-v", "error", "-xerror", "-i", output, "-f", "null", "-"], check=True)
        metrics["sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
        with zipfile.ZipFile(result, "w") as archive:
            archive.write(output, "result.mp4")
            archive.writestr("metrics.json", json.dumps(metrics, indent=2))
    destination.write_bytes(seal(result.getvalue(), cipher, b"timeline-result-v1"))


def main(source, destination, tags=None, reference=None):
    cv2.setNumThreads(2)
    cipher = AESGCM(base64.b64decode(os.environ.pop("FIXTURE_KEY"), validate=True))
    data = source.read_bytes()
    clear = cipher.decrypt(data[:12], data[12:], b"timeline-v1")
    del data
    result = io.BytesIO()
    with tempfile.TemporaryDirectory() as work:
        audio, output = (Path(work) / name for name in ("track.m4a", "result.mp4"))
        with zipfile.ZipFile(io.BytesIO(clear)) as bundle:
            spec = json.loads(bundle.read("timeline.json"))
            if tags:
                blob = tags.read_bytes()
                spec["tags"] = json.loads(cipher.decrypt(blob[:12], blob[12:], b"tags-v1"))
            audio.write_bytes(bundle.read("audio.m4a"))
            different = encode(bundle, spec, audio, output)
        if reference:
            output = remux(output, reference, cipher, different)
        streams = validate(spec, output)
        metrics = dict(streams=streams, different=different, opencv=cv2.__version__,
                       sha256=hashlib.sha256(output.read_bytes()).hexdigest())
        with zipfile.ZipFile(result, "w") as archive:
            archive.write(output, "result.mp4")
            archive.writestr("metrics.json", json.dumps(metrics, indent=2))
    destination.write_bytes(seal(result.getvalue(), cipher, b"timeline-result-v1"))
    print("Stream checks passed. Frames with pixel differences:", len(different))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--remux"]:
        verify_container(*map(Path, sys.argv[2:]))
    else:
        main(*map(Path, sys.argv[1:]))
