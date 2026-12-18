"""Compare rendered Blender stills with encrypted image references."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
import zipfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageChops, ImageStat


def open_archive(blob, cipher):
    data = cipher.decrypt(blob[:12], blob[12:], b"input-v1")
    return tarfile.open(fileobj=io.BytesIO(data), mode="r|xz")


def seal(data, cipher, context):
    nonce = os.urandom(12)
    return nonce + cipher.encrypt(nonce, data, context)


def extract(archive, directory, first, last):
    wanted = {f"{i:02}.{ext}" for i in range(first, last) for ext in ("blend", "jpg")}
    for member in archive:
        if member.name not in wanted:
            continue
        if not member.isfile() or not 0 < member.size <= 64 * 1024**2:
            raise ValueError("Invalid fixture")
        (directory / member.name).write_bytes(archive.extractfile(member).read())
        wanted.remove(member.name)
    if wanted:
        raise ValueError("Missing fixtures")


def render(blender, directory, index):
    scene = directory / f"{index:02}.blend"
    output = directory / f"result-{index:02}.jpg"
    code = ("import bpy; s=bpy.context.scene; s.render.engine='CYCLES'; "
            "s.cycles.device='CPU'; s.render.image_settings.file_format='JPEG'; "
            "s.render.filepath=" + repr(str(output)) + "; "
            "bpy.ops.render.render(write_still=True)")
    start = time.monotonic()
    proc = subprocess.run([blender, "--background", "--factory-startup", "--disable-autoexec",
                           str(scene), "--python-exit-code", "1", "--python-expr", code],
                          cwd=directory, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=300)
    if proc.returncode or not output.is_file():
        raise RuntimeError("Blender render failed")
    return output, round(time.monotonic() - start, 3)


def compare(reference, candidate):
    with Image.open(reference) as a, Image.open(candidate) as b:
        if a.size != b.size or a.mode != "RGB" or b.mode != "RGB":
            raise ValueError("Image formats do not match")
        diff = ImageChops.difference(a, b)
        return dict(size=a.size, identical=diff.getbbox() is None,
                    mae=sum(ImageStat.Stat(diff).mean)/3,
                    max_error=max(d[1] for d in diff.getextrema()),
                    sha256=hashlib.sha256(candidate.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("fixture", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--count", type=int, required=True)
    args = parser.parse_args()
    if args.first < 0 or not 1 <= args.count <= 32:
        raise ValueError("Invalid range")
    cipher = AESGCM(base64.b64decode(os.environ.pop("FIXTURE_KEY"), validate=True))
    end = args.first + args.count
    metrics = {}
    result = io.BytesIO()
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        with open_archive(args.fixture.read_bytes(), cipher) as archive:
            extract(archive, directory, args.first, end)
        with zipfile.ZipFile(result, "w") as bundle:
            for index in range(args.first, end):
                output, seconds = render(args.blender.resolve(), directory, index)
                stats = compare(directory / f"{index:02}.jpg", output)
                metrics[index] = dict(stats, seconds=seconds)
                bundle.writestr(f"{index:02}.jpg", output.read_bytes())
                print(f"Compared frame {index} in {seconds} s", flush=True)
            bundle.writestr("metrics.json", json.dumps(metrics, indent=2))
    context = f"result-v1:{args.first}:{args.count}".encode()
    args.destination.write_bytes(seal(result.getvalue(), cipher, context))


if __name__ == "__main__":
    main()
