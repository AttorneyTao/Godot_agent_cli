"""Frame selection, recording and local video verification. FFmpeg is optional."""

import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import playback
from .core import Failure, require


def tool(name, args, o):
    exe = shutil.which(name)
    if not exe:
        raise Failure("Missing " + name, 3)
    try:
        proc = subprocess.run(
            [exe, *map(str, args)], capture_output=True, text=True, timeout=o.timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise Failure(name + " timed out", 4) from exc
    if o.log:
        with open(o.log, "a", encoding="utf8") as f:
            f.write(proc.stderr)
    if proc.returncode:
        raise Failure(name + " failed", 4, reason=proc.stderr[-800:])
    return proc


def png(path, force):
    require(str(path).lower().endswith(".png"), "Expected PNG")
    return Path(playback.output(path, force))


def template(o, path):
    return ["-v", "error", "-nostdin", "-y", "-i", str(path)]


def video_sheet(o, path, out, indices, columns, width, threshold=None, count=None, cap=None):
    if indices:
        select = "+".join(f"eq(n\\,{i})" for i in indices)
    else:
        select = f"lte(n\\,{count - 1})*(eq(n\\,0)+gt(scene\\,{threshold}))"
    with tempfile.TemporaryDirectory() as d:
        files = Path(d) / "%04d.png"
        vf = f"select={select},showinfo,scale={width // columns}:-1"
        args = template(o, path)
        args[1] = "info"
        proc = tool(
            "ffmpeg",
            [*args, "-vf", vf, "-fps_mode", "vfr", "-frames:v", cap or len(indices), files],
            o,
        )
        n = len(list(Path(d).glob("*.png")))
        if n == 0 or (indices and len(indices) != n):
            raise Failure("Video lacks requested frame(s)", 4, found=n)
        tool(
            "ffmpeg",
            [
                "-v",
                "error",
                "-y",
                "-i",
                files,
                "-vf",
                f"tile={columns}x{math.ceil(n / columns)}",
                "-frames:v",
                1,
                out,
            ],
            o,
        )
        if indices:
            return {"selected": indices}
        return {
            "selected_seconds": [
                float(x) for x in re.findall(r"pts_time:([0-9.e+-]+)", proc.stderr)[:n]
            ]
        }


def sheet(engine, o):
    out = png(o.output, o.force)
    require(0 <= o.threshold <= 1 and 1 <= o.columns <= o.width <= 8192, "Invalid sheet parameters")
    indices = playback.frames(o.frames) if o.cmd == "capture sheet" else []
    n = indices[-1] + 1 if indices else playback.count(int(o.frames))
    require((len(indices) or o.max_images) <= 256, "At most 256 images per sheet")
    with tempfile.TemporaryDirectory(dir=out.parent) as d:
        tmp = Path(d) / "sheet.png"
        if o.video:
            require(Path(o.video).is_file(), "Video not found")
            info = video_sheet(
                o,
                o.video,
                tmp,
                indices,
                o.columns,
                o.width,
                o.threshold,
                n,
                len(indices) or o.max_images,
            )
        else:
            job = {
                "render": True,
                "frames": n,
                "sheet": str(tmp),
                "width": o.width,
                "columns": o.columns,
            }
            if indices:
                job["selection"] = indices
            else:
                job.update(threshold=o.threshold, cap=o.max_images)
            info = playback.drive(engine, o, job)
        tmp.replace(out)
    return {"output": str(out), **info}


def verify(o, path, raw=False):
    f = tool(
        "ffprobe",
        [
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames,duration,width,height",
            "-of",
            "json",
            path,
        ],
        o,
    )
    streams = json.loads(f.stdout)["streams"]
    if not streams:
        raise Failure("Missing video stream", 4)
    s = streams[0]
    n = int(s["nb_read_frames"])
    length = float(s["duration"])
    if (n < o.frames if raw else n != o.frames) or abs(length - n / o.fps) > 1.01 / o.fps:
        raise Failure("Unexpected recording length", 4, frames=n, seconds=length, expected=o.frames)
    args = template(o, path)
    args[1] = "info"
    proc = tool(
        "ffmpeg",
        [
            *args,
            "-vf",
            "blackdetect=d=0.1:pix_th=0.04,freezedetect=n=-55dB:d=0.5",
            "-an",
            "-f",
            "null",
            "-",
        ],
        o,
    )
    warnings = re.findall(r"(?:black_start:|freeze_start: )([0-9.]+)", proc.stderr)
    return {
        "frames": n,
        "duration": length,
        "size": [s["width"], s["height"]],
        "suspect_intervals": len(warnings),
        "black": [float(x) for x in re.findall(r"black_start:([0-9.]+)", proc.stderr)[:8]],
        "frozen": [float(x) for x in re.findall(r"freeze_start: ([0-9.]+)", proc.stderr)[:8]],
    }


def record(engine, o, out, d):
    off = o.backend == "offscreen"
    require(not off or out.suffix == ".mp4", "Offscreen recording produces a silent MP4")
    require(0 <= o.retries <= 10, "Expected 0 to 10 retries")
    require(not o.segment_frames or off, "Segmented recording needs --backend offscreen")
    if o.preview:
        preview = png(o.preview, o.force)
    mp4 = out.suffix == ".mp4"
    if (mp4 or o.verify or o.preview) and not shutil.which("ffmpeg"):
        raise Failure("Missing ffmpeg", 3)
    if o.verify and not shutil.which("ffprobe"):
        raise Failure("Missing ffprobe", 3)
    data = {}
    raw = d / ("movie.mjpg" if off else "movie.avi")
    for attempt in range(o.retries + 1):
        try:
            job = {"render": True, "frames": o.frames}
            if off:
                job.update(
                    offscreen=True,
                    stream=str(raw),
                    size=[1280, 720],
                    segment=o.segment_frames or o.frames,
                )
                data["audio"] = False
            playback.drive(engine, o, job, None if off else raw)
            if off:
                segments = [
                    Path(str(raw) + f".{i}") for i in range(math.ceil(o.frames / job["segment"]))
                ]
                data["segments"] = len(segments)
                with raw.open("wb") as f:
                    for part in segments:
                        if not part.exists():
                            raise Failure("Missing segment", 4)
                        with part.open("rb") as src:
                            shutil.copyfileobj(src, f)
                        part.unlink()
            if not raw.exists():
                raise Failure("Missing video", 4)
            path = raw
            if mp4:
                path = d / "movie.mp4"
                args = template(o, raw)
                if off:
                    args[4:4] = ["-f", "mjpeg", "-framerate", str(o.fps)]
                else:
                    args += ["-ss", str(2 / o.fps)]
                tool(
                    "ffmpeg",
                    [
                        *args,
                        "-t",
                        str(o.frames / o.fps),
                        "-c:v",
                        "libx264",
                        "-crf",
                        "18",
                        "-pix_fmt",
                        "yuv420p",
                        "-vf",
                        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                        "-c:a",
                        "aac",
                        "-movflags",
                        "+faststart",
                        path,
                    ],
                    o,
                )
            else:
                data["raw_movie"] = True
            if o.verify:
                data["verified"] = verify(o, path, not mp4)
            if o.preview:
                video_sheet(
                    o,
                    path,
                    preview,
                    sorted({int((o.frames - 1) * i / 5) for i in range(6)}),
                    3,
                    960,
                )
                data["preview"] = str(preview)
            path.replace(out)
            return {**data, "attempts": attempt + 1}
        except Failure as exc:
            if exc.code != 4 or attempt >= o.retries:
                raise


def capture(engine, o):
    still = o.cmd == "screenshot"
    out = Path(playback.output(o.output, o.force))
    require(out.suffix in ([".png"] if still else [".avi", ".mp4"]), "Expected PNG or AVI/MP4")
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        d = Path(folder)
        if still:
            tmp = d / "frame.png"
            require(
                o.padding >= 0 and 0 < o.scale <= 32 and not (o.rect and o.node),
                "Bad crop or scale",
            )
            job = {
                "frames": o.frames,
                "render": True,
                "image": str(tmp),
                "padding": o.padding,
                "scale": o.scale,
            }
            if o.node:
                job["node"] = o.node
            if o.rect:
                rect = [int(x) for x in o.rect.split(",")]
                require(len(rect) == 4 and min(rect[2:]) > 0, "Expected x,y,w,h")
                job["rect"] = rect
            info = playback.drive(engine, o, job)
            tmp.replace(out)
        else:
            info = record(engine, o, out, d)
    return {
        "output": str(out),
        "ticks": o.frames,
        "fps": o.fps,
        "bytes": out.stat().st_size,
        **info,
    }
