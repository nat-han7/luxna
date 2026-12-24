"""Turn a short Live Photo movie into a web clip and optional still."""

import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from imageio_ffmpeg import get_ffmpeg_exe
from werkzeug.exceptions import BadRequest


def _convert(args, timeout):
    # No shell, remote protocols, inherited app secrets or user-supplied paths.
    return subprocess.run(
        [
            get_ffmpeg_exe(),
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-threads",
            "1",
            "-max_pixels",
            "9000000",
            "-codec_whitelist",
            "h264,hevc,aac,alac,pcm_s16le,pcm_s16be",
            "-filter_threads",
            "1",
            *args,
        ],
        env={"LANG": "C"},
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        check=True,
    ).stdout


def prepare(movie, need_still):
    try:
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.mov"
            clip = Path(folder) / "clip.mp4"
            movie.save(source)
            # Convert a little past the limit to detect long clips without
            # decoding a whole movie. Keep the original audio if present.
            progress = _convert(
                [
                    "-i",
                    source,
                    "-map",
                    "0:V:0",
                    "-map",
                    "0:a:0?",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-t",
                    "6.25",
                    "-vf",
                    "fps=24,scale='min(iw,1280)':'min(ih,1280)':force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1",
                    "-c:v",
                    "libx264",
                    "-threads",
                    "1",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-crf",
                    "23",
                    "-maxrate",
                    "5M",
                    "-bufsize",
                    "5M",
                    "-c:a",
                    "aac",
                    "-ac",
                    "2",
                    "-ar",
                    "44100",
                    "-b:a",
                    "96k",
                    "-movflags",
                    "+faststart",
                    "-progress",
                    "pipe:1",
                    clip,
                ],
                16,
            )
            stats = dict(
                line.split(b"=", 1) for line in progress.splitlines() if b"=" in line
            )
            frames = int(stats.get(b"frame", b"0"))
            if frames < 2:
                raise BadRequest("Das Live Photo enthält keine abspielbare Bewegung.")
            if frames > 144 or int(stats[b"out_time_us"]) > 6_050_000:
                raise BadRequest("Das Live Photo darf höchstens 6 Sekunden dauern.")
            still = None
            if need_still:
                poster = Path(folder) / "poster.jpg"
                _convert(
                    [
                        "-ss",
                        str((frames // 2) / 24),
                        "-i",
                        clip,
                        "-an",
                        "-frames:v",
                        "1",
                        "-q:v",
                        "2",
                        poster,
                    ],
                    3,
                )
                still = BytesIO(poster.read_bytes())
            return clip.read_bytes(), still
    except (subprocess.SubprocessError, KeyError, ValueError, FileNotFoundError) as exc:
        raise BadRequest(
            "Das Live Photo konnte nicht verarbeitet werden. Wähle einen kurzen MOV- oder MP4-Clip mit H.264 oder HEVC."
        ) from exc
