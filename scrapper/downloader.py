#!/usr/bin/env python3
import argparse
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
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


def run_ffmpeg_download(url: str, output: str, headers: Dict[str, str], copy_codecs: bool) -> int:
    if shutil.which("ffmpeg") is None:
        print("ffmpeg not found on PATH. Install it (e.g., on macOS: brew install ffmpeg)", file=sys.stderr)
        return 2

    ff_headers = build_headers_blob(headers) if headers else ""
    args: List[str] = [
        "ffmpeg",
        "-y",
    ]
    if ff_headers:
        args.extend(["-headers", ff_headers])
    # Input URL
    args.extend(["-i", url])

    if copy_codecs:
        args.extend(["-c", "copy"])
        # For HLS AAC streams, convert ADTS to ASC when remuxing to mp4
        args.extend(["-bsf:a", "aac_adtstoasc"])
    else:
        # Let ffmpeg decide codecs
        pass

    # Output
    args.append(output)

    print("Running:", " ".join(shlex.quote(a) for a in args))
    proc = subprocess.run(args)
    return proc.returncode


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="downloader",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=textwrap.dedent(
            """
            Download a media file from a direct URL.

            - Supports direct MP4 and HLS (m3u8) URLs via ffmpeg
            - Allows passing headers and cookies to mimic a browser session
            - Use only with content you have the legal right to download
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

    url_lower = args.url.lower()
    is_hls = url_lower.endswith(".m3u8") or "m3u8" in url_lower

    os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)

    # For both HLS and MP4 we prefer stream copy; allow override via --transcode
    copy_codecs = not args.transcode

    rc = run_ffmpeg_download(args.url, args.output, headers, copy_codecs)
    if rc != 0:
        print(f"ffmpeg failed with exit code {rc}", file=sys.stderr)
        return rc

    print(f"Saved to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
