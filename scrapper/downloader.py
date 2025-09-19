#!/usr/bin/env python3
import argparse
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
import time
import json
from typing import Dict, List, Optional, Tuple

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


def parse_header_line(line: str) -> Optional[Tuple[str, str]]:
    if not line or ":" not in line:
        return None
    name, value = line.split(":", 1)
    name = name.strip()
    value = value.strip()
    if not name:
        return None
    return name, value


def build_headers_blob(headers: Dict[str, str]) -> str:
    # ffmpeg expects CRLF-terminated header lines
    return "\r\n".join(f"{k}: {v}" for k, v in headers.items()) + "\r\n"


def is_tty() -> bool:
    return sys.stdout.isatty()


def color(text: str, code: str) -> str:
    if not is_tty():
        return text
    return f"\033[{code}m{text}\033[0m"


def draw_progress(prefix: str, percent: Optional[float], elapsed_s: float, total_s: Optional[float]) -> None:
    bar_width = 40
    if percent is not None:
        pct = max(0.0, min(100.0, percent))
        filled = int((pct / 100.0) * bar_width)
        bar = color("#" * filled, "32") + color("-" * (bar_width - filled), "90")
        pct_txt = f"{pct:5.1f}%"
    else:
        # Indeterminate spinner
        t = int(time.time() * 5) % bar_width
        bar = color("#", "33") + " " * t + color("#", "33") + " " * (bar_width - t - 1)
        pct_txt = "  ??%"

    def fmt_time(s: Optional[float]) -> str:
        if s is None or s <= 0:
            return "--:--"
        m, ss = divmod(int(s), 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{ss:02d}"

    total_txt = fmt_time(total_s)
    elapsed_txt = fmt_time(elapsed_s)
    line = f"{prefix} [{bar}] {pct_txt} elapsed {elapsed_txt} / {total_txt}"
    print("\r" + line, end="", flush=True)


def ffprobe_info(url: str, headers: Dict[str, str]) -> Optional[dict]:
    """Return ffprobe JSON info for the URL, or None if probing fails."""
    if shutil.which("ffprobe") is None:
        return None
    ff_headers = build_headers_blob(headers) if headers else ""
    args: List[str] = [
        "ffprobe",
        "-hide_banner",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
    ]
    if ff_headers:
        args.extend(["-headers", ff_headers])
    args.append(url)
    try:
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        data = json.loads(proc.stdout.decode("utf-8", errors="ignore") or "{}")
        return data
    except Exception:
        return None


def extract_total_duration_seconds(info: Optional[dict]) -> Optional[float]:
    if not info:
        return None
    try:
        if info.get("format", {}).get("duration"):
            return float(info["format"]["duration"])
        for st in info.get("streams", []):
            if st.get("codec_type") == "video" and st.get("duration"):
                return float(st["duration"])
    except Exception:
        return None
    return None


def run_ffmpeg_download(url: str, output: str, headers: Dict[str, str], copy_codecs: bool, log_file: Optional[str]) -> int:
    if shutil.which("ffmpeg") is None:
        print("ffmpeg not found on PATH. Install it (e.g., on macOS: brew install ffmpeg)", file=sys.stderr)
        return 2

    # Ensure some browser-ish defaults
    if "Accept" not in headers:
        headers["Accept"] = "*/*"

    ff_headers = build_headers_blob(headers) if headers else ""

    # Probe streams and duration for better defaults
    info = ffprobe_info(url, headers)
    total_s = extract_total_duration_seconds(info)
    audio_codecs: List[str] = []
    if info:
        try:
            audio_codecs = [
                st.get("codec_name")
                for st in info.get("streams", [])
                if st.get("codec_type") == "audio" and st.get("codec_name")
            ]
        except Exception:
            audio_codecs = []

    args: List[str] = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",  # avoid reading accidental commands from stdin
        "-y",
    ]
    if ff_headers:
        args.extend(["-headers", ff_headers])
    # Input URL
    args.extend(["-i", url])

    # Progress output to stdout
    args.extend(["-progress", "pipe:1", "-loglevel", "error", "-stats_period", "0.5"])  # keep output minimal

    # Decide codecs/bitstream filters
    output_lower = output.lower()
    output_is_mp4_like = any(output_lower.endswith(ext) for ext in (".mp4", ".m4v", ".mov"))
    if copy_codecs:
        if output_is_mp4_like and any(ac == "opus" for ac in audio_codecs):
            # MP4 cannot hold Opus reliably; transcode audio while copying video
            args.extend(["-c:v", "copy", "-c:a", "aac", "-b:a", "160k"])
        else:
            args.extend(["-c", "copy"])  # pure remux
            # Only apply ADTS->ASC when AAC into MP4-like containers
            if output_is_mp4_like and any(ac == "aac" for ac in audio_codecs):
                args.extend(["-bsf:a", "aac_adtstoasc"])

    # Output
    args.append(output)

    # Open log file for stderr
    stderr_target = open(log_file, "a") if log_file else subprocess.DEVNULL

    print(color(f"Running: {' '.join(shlex.quote(a) for a in args)}", "90")) if not is_tty() else None

    start = time.time()
    try:
        with subprocess.Popen(
            args,
            stdout=subprocess.PIPE,  # progress key=value lines
            stderr=stderr_target,
            stdin=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        ) as proc:
            last_out_ms = 0
            for line in proc.stdout:  # type: ignore[arg-type]
                line = line.strip()
                if not line:
                    continue
                if line.startswith("out_time_ms="):
                    try:
                        out_ms = int(line.split("=", 1)[1])
                        last_out_ms = out_ms
                    except Exception:
                        pass
                elif line == "progress=end":
                    # finalize
                    break
                # Render progress periodically
                elapsed_s = time.time() - start
                pct = None
                if total_s and last_out_ms > 0:
                    pct = (last_out_ms / 1_000_000.0) / total_s * 100.0
                draw_progress(prefix="Downloading", percent=pct, elapsed_s=elapsed_s, total_s=total_s)
            rc = proc.wait()
            # ensure a newline after progress
            if is_tty():
                print()
            return rc
    finally:
        if hasattr(stderr_target, "close"):
            try:
                stderr_target.close()
            except Exception:
                pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="downloader",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=textwrap.dedent(
            """
            Download a media file from a direct URL.

            - Supports direct MP4 and HLS (m3u8) URLs via ffmpeg
            - Allows passing headers and cookies to mimic a browser session
            - Logs ffmpeg details to a file while printing a concise progress bar
            """
        ),
    )
    parser.add_argument("--url", required=True, help="Direct media URL (e.g., https://.../video.mp4 or .../index.m3u8)")
    parser.add_argument("--output", required=True, help="Output file path (e.g., video.mp4)")
    parser.add_argument(
        "--header",
        action="append",
        default=[],
        metavar="NAME: VALUE",
        help="Additional HTTP header(s). Can be specified multiple times.",
    )
    parser.add_argument(
        "--cookie",
        default=None,
        help="Optional Cookie header value (e.g., 'key1=val1; key2=val2').",
    )
    parser.add_argument(
        "--referer",
        default=None,
        help="Optional Referer header value.",
    )
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="User-Agent header to send (default is a common desktop UA).",
    )
    parser.add_argument(
        "--transcode",
        action="store_true",
        help="Transcode instead of stream-copy. Slower but can fix incompatible streams.",
    )
    parser.add_argument("--log-file", default=None, help="Path to append ffmpeg logs (default: <output>.log)")

    args = parser.parse_args(argv)

    headers: Dict[str, str] = {"User-Agent": args.user_agent}
    for line in args.header or []:
        parsed = parse_header_line(line)
        if parsed:
            name, value = parsed
            headers[name] = value
    if args.cookie:
        headers["Cookie"] = args.cookie
    if args.referer:
        headers["Referer"] = args.referer

    os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)

    log_file = args.log_file or f"{args.output}.log"

    copy_codecs = not args.transcode

    rc = run_ffmpeg_download(args.url, args.output, headers, copy_codecs, log_file)
    if rc != 0:
        print(f"ffmpeg failed with exit code {rc}", file=sys.stderr)
        return rc

    print(color(f"Saved to {args.output}", "32"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
