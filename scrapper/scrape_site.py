#!/usr/bin/env python3
import argparse
import sys
import textwrap
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse, urljoin

import requests
from bs4 import BeautifulSoup


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


@dataclass
class MediaCandidate:
    element: str
    url: str
    type: Optional[str]
    label: Optional[str]


def parse_header_line(line: str) -> Optional[Tuple[str, str]]:
    if not line or ":" not in line:
        return None
    name, value = line.split(":", 1)
    name = name.strip()
    value = value.strip()
    if not name:
        return None
    return name, value


def parse_cookie_items(cookie_items: Optional[List[str]]) -> Dict[str, str]:
    cookies: Dict[str, str] = {}
    if not cookie_items:
        return cookies
    for item in cookie_items:
        if not item:
            continue
        if ";" in item and "=" not in item.split(";", 1)[0]:
            # Looks like a full Cookie header string; split into pairs
            parts = [p.strip() for p in item.split(";") if p.strip()]
            for p in parts:
                if "=" in p:
                    k, v = p.split("=", 1)
                    cookies[k.strip()] = v.strip()
            continue
        if "=" in item:
            k, v = item.split("=", 1)
            cookies[k.strip()] = v.strip()
    return cookies


def fetch_html_requests(
    url: str,
    timeout_seconds: int = 20,
    extra_headers: Optional[Dict[str, str]] = None,
    cookies: Optional[Dict[str, str]] = None,
) -> str:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        # Adding common browser-y headers sometimes helps reduce 403s
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }
    if extra_headers:
        headers.update(extra_headers)

    session = requests.Session()
    session.headers.update(headers)

    response = session.get(url, timeout=timeout_seconds, cookies=cookies)
    response.raise_for_status()
    return response.text


def fetch_html_browser(
    url: str,
    extra_headers: Optional[Dict[str, str]] = None,
    cookies: Optional[Dict[str, str]] = None,
    timeout_seconds: int = 60, # Increased the timeout to wait longer
) -> str:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC

    options = ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument(f"--user-agent={DEFAULT_USER_AGENT}")
    lang_header = (extra_headers or {}).get("Accept-Language", "en-US,en;q=0.9")
    options.add_argument(f"--lang={lang_header.split(',')[0]}")

    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(timeout_seconds)

    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.hostname or ''}"

    try:
        # Open origin to allow setting cookies
        driver.get(origin)

        # Add cookies if provided
        if cookies:
            for name, value in cookies.items():
                try:
                    driver.add_cookie({"name": name, "value": value, "path": "/"})
                except Exception:
                    pass

        # Navigate to target URL
        driver.get(url)

        # Wait for DOM readiness
        try:
            WebDriverWait(driver, 15).until(
                lambda d: d.execute_script("return document.readyState") in ("complete", "interactive")
            )
        except Exception:
            pass

        # Try to scroll to trigger lazy loading
        try:
            for _ in range(3):
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                WebDriverWait(driver, 2).until(lambda d: True)
        except Exception:
            pass

        # Try to click a common play/start button to trigger player injection
        try:
            selectors = [
                "button.play",
                ".btn-play",
                ".b-player__btn",
                ".player__start",
                ".js-start",
                ".js-start__btn",
                "#player .start, .player .start",
            ]
            for sel in selectors:
                clicked = driver.execute_script(
                    "var el = document.querySelector(arguments[0]); if (el) { el.click(); return true; } return false;",
                    sel,
                )
                if clicked:
                    WebDriverWait(driver, 2).until(lambda d: True)
                    break
        except Exception:
            pass

        # Wait for any media-related element to appear
        try:
            WebDriverWait(driver, 10).until(
                lambda d: d.execute_script("return document.querySelector('video, source, iframe, embed, object') !== null;")
            )
        except Exception:
            pass

        html = driver.page_source
        return html
    finally:
        driver.quit()


def capture_manifests_with_browser(
    url: str,
    extra_headers: Optional[Dict[str, str]] = None,
    cookies: Optional[Dict[str, str]] = None,
    timeout_seconds: int = 60, 
    sniff_seconds: int = 6,
) -> Tuple[str, List[str]]:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    import time
    import json

    options = ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument(f"--user-agent={DEFAULT_USER_AGENT}")
    options.add_argument("--autoplay-policy=no-user-gesture-required")
    lang_header = (extra_headers or {}).get("Accept-Language", "en-US,en;q=0.9")
    options.add_argument(f"--lang={lang_header.split(',')[0]}")

    # Enable performance logs to capture Network.* events
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(timeout_seconds)

    # Enable Network domain via CDP
    try:
        driver.execute_cdp_cmd("Network.enable", {})
    except Exception:
        pass

    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.hostname or ''}"

    try:
        driver.get(origin)
        if cookies:
            for name, value in cookies.items():
                try:
                    driver.add_cookie({"name": name, "value": value, "path": "/"})
                except Exception:
                    pass
        driver.get(url)

        try:
            WebDriverWait(driver, 15).until(
                lambda d: d.execute_script("return document.readyState") in ("complete", "interactive")
            )
        except Exception:
            pass

        # Attempt to start playback/UI interactions
        try:
            selectors = [
                "button.play",
                ".btn-play",
                ".b-player__btn",
                ".player__start",
                ".js-start",
                ".js-start__btn",
                "#player .start, .player .start",
            ]
            for sel in selectors:
                clicked = driver.execute_script(
                    "var el = document.querySelector(arguments[0]); if (el) { el.click(); return true; } return false;",
                    sel,
                )
                if clicked:
                    break
        except Exception:
            pass

        # Sniff performance logs for a few seconds
        manifests: List[str] = []
        seen = set()
        start_time = time.time()
        while time.time() - start_time < sniff_seconds:
            time.sleep(0.5)
            try:
                logs = driver.get_log("performance")
            except Exception:
                logs = []
            for entry in logs:
                try:
                    message = json.loads(entry.get("message", "{}"))
                    msg = message.get("message", {})
                    method = msg.get("method")
                    params = msg.get("params", {})
                    if method == "Network.responseReceived":
                        resp = params.get("response", {})
                        url_seen = resp.get("url", "")
                        ctype = (resp.get("headers", {}).get("content-type") or resp.get("mimeType") or "").lower()
                        if (
                            url_seen and (
                                url_seen.lower().endswith(".m3u8") or url_seen.lower().endswith(".mpd")
                                or "application/vnd.apple.mpegurl" in ctype
                                or "application/dash+xml" in ctype
                            )
                        ):
                            if url_seen not in seen:
                                seen.add(url_seen)
                                manifests.append(url_seen)
                    elif method == "Network.requestWillBeSent":
                        req = params.get("request", {})
                        url_seen = req.get("url", "")
                        if url_seen and (url_seen.lower().endswith(".m3u8") or url_seen.lower().endswith(".mpd")):
                            if url_seen not in seen:
                                seen.add(url_seen)
                                manifests.append(url_seen)
                except Exception:
                    continue

        html = driver.page_source
        return html, manifests
    finally:
        driver.quit()


def resolve_url(raw: Optional[str], base_url: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    if base_url:
        try:
            return urljoin(base_url, raw)
        except Exception:
            return raw
    return raw


def parse_media_candidates(html: str, base_url: Optional[str] = None) -> List[MediaCandidate]:
    soup = BeautifulSoup(html, "lxml")
    candidates: List[MediaCandidate] = []

    # <video src>
    for video in soup.find_all("video"):
        src = resolve_url(video.get("src"), base_url)
        if src:
            candidates.append(
                MediaCandidate(element="video", url=src, type=video.get("type"), label=video.get("label"))
            )
        for source in video.find_all("source"):
            src2 = resolve_url(source.get("src"), base_url)
            if src2:
                candidates.append(
                    MediaCandidate(
                        element="source",
                        url=src2,
                        type=source.get("type"),
                        label=source.get("label") or source.get("res") or source.get("data-quality"),
                    )
                )

    # <source> outside of <video>
    for source in soup.find_all("source"):
        src = resolve_url(source.get("src"), base_url)
        if src:
            candidates.append(
                MediaCandidate(
                    element="source",
                    url=src,
                    type=source.get("type"),
                    label=source.get("label") or source.get("res") or source.get("data-quality"),
                )
            )

    # <iframe src>
    for iframe in soup.find_all("iframe"):
        src_attr = iframe.get("src") or iframe.get("data-src")
        src = resolve_url(src_attr, base_url)
        if src:
            candidates.append(
                MediaCandidate(
                    element="iframe",
                    url=src,
                    type=None,
                    label=iframe.get("title") or iframe.get("name"),
                )
            )

    # <embed src> and <object data>
    for emb in soup.find_all("embed"):
        src = resolve_url(emb.get("src"), base_url)
        if src:
            candidates.append(MediaCandidate(element="embed", url=src, type=emb.get("type"), label=None))
    for obj in soup.find_all("object"):
        data = resolve_url(obj.get("data"), base_url)
        if data:
            candidates.append(MediaCandidate(element="object", url=data, type=obj.get("type"), label=None))

    # Elements with data-* URLs
    for el in soup.find_all(attrs={"data-src": True}):
        val = resolve_url(el.get("data-src"), base_url)
        if isinstance(val, str):
            if val.startswith("http") or val.startswith("//") or val.startswith("/"):
                candidates.append(MediaCandidate(element="data-src", url=resolve_url(val, base_url), type=None, label=el.get("title")))
    for el in soup.find_all(attrs={"data-url": True}):
        val = resolve_url(el.get("data-url"), base_url)
        if isinstance(val, str):
            if val.startswith("http") or val.startswith("//") or val.startswith("/"):
                candidates.append(MediaCandidate(element="data-url", url=resolve_url(val, base_url), type=None, label=el.get("title")))
    for el in soup.find_all(attrs={"data-href": True}):
        val = resolve_url(el.get("data-href"), base_url)
        if isinstance(val, str):
            if val.startswith("http") or val.startswith("//") or val.startswith("/"):
                candidates.append(MediaCandidate(element="data-href", url=resolve_url(val, base_url), type=None, label=el.get("title")))

    # Links to likely players or direct media
    for a in soup.find_all("a"):
        href = resolve_url(a.get("href"), base_url)
        if not href or not isinstance(href, str):
            continue
        if href.startswith("http") and (
            any(x in href.lower() for x in ["player", "embed", "iframe"]) or
            any(href.lower().endswith(ext) for ext in [".m3u8", ".mp4", ".webm"]) or
            "manifest" in href.lower()
        ):
            candidates.append(MediaCandidate(element="a", url=href, type=None, label=a.get_text(strip=True) or None))

    # De-duplicate by url while keeping first occurrence
    seen = set()
    unique: List[MediaCandidate] = []
    for c in candidates:
        if c.url in seen:
            continue
        seen.add(c.url)
        unique.append(c)

    return unique


def check_url_status(urls: Iterable[str], timeout_seconds: int = 10) -> dict:
    results = {}
    session = requests.Session()
    session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
    for u in urls:
        try:
            head = session.head(u, allow_redirects=True, timeout=timeout_seconds)
            results[u] = f"{head.status_code} {head.reason}"
        except Exception as exc:
            results[u] = f"error: {exc}"
    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="scrape_site",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=textwrap.dedent(
            """
            Fetch a web page and print discovered media element sources.

            Notes:
            - Only use on pages you have the right to access. Respect Terms and robots.txt.
            - This script does not download, decrypt, or bypass protections. It only lists candidates.
            """
        ),
    )
    parser.add_argument(
        "--url",
        required=True,
        help="Target page URL (e.g., https://example.com/page)",
    )
    parser.add_argument(
        "--check-status",
        action="store_true",
        help="Issue HEAD requests to discovered URLs to report HTTP status",
    )
    parser.add_argument(
        "--header",
        action="append",
        default=[],
        metavar="NAME: VALUE",
        help="Additional HTTP header(s). Can be specified multiple times.",
    )
    parser.add_argument(
        "--cookie",
        action="append",
        default=[],
        metavar="NAME=VALUE or full Cookie string",
        help=(
            "Cookie(s) to send. Provide multiple --cookie flags for pairs or a single full Cookie string."
        ),
    )
    parser.add_argument(
        "--referer",
        default=None,
        help="Optional Referer header value.",
    )
    parser.add_argument(
        "--use-browser",
        action="store_true",
        help="Use a headless browser (Selenium/Chrome) to fetch rendered HTML (helps with JS/anti-bot pages).",
    )
    parser.add_argument(
        "--save-html",
        default=None,
        help="Optional file path to save fetched HTML for inspection.",
    )
    parser.add_argument(
        "--find-manifests",
        action="store_true",
        help="When used with --use-browser, capture network and print detected HLS/DASH manifest URLs (.m3u8/.mpd).",
    )

    args = parser.parse_args(argv)

    extra_headers: Dict[str, str] = {}
    for line in args.header or []:
        parsed = parse_header_line(line)
        if parsed:
            name, value = parsed
            extra_headers[name] = value

    if args.referer:
        extra_headers["Referer"] = args.referer

    cookies = parse_cookie_items(args.cookie)

    manifests: List[str] = []

    try:
        if args.use_browser and args.find_manifests:
            html, manifests = capture_manifests_with_browser(
                args.url, extra_headers=extra_headers, cookies=cookies
            )
        elif args.use_browser:
            html = fetch_html_browser(args.url, extra_headers=extra_headers, cookies=cookies)
        else:
            html = fetch_html_requests(args.url, extra_headers=extra_headers, cookies=cookies)
    except Exception as exc:
        print(f"Failed to fetch page: {exc}", file=sys.stderr)
        return 2

    if args.save_html:
        try:
            with open(args.save_html, "w", encoding="utf-8") as f:
                f.write(html)
            print(f"Saved HTML to {args.save_html}")
        except Exception as exc:
            print(f"Failed to save HTML: {exc}", file=sys.stderr)

    soup = BeautifulSoup(html, "lxml")
    title = soup.title.string.strip() if soup.title and soup.title.string else "(no title)"
    print(f"Page title: {title}")

    if manifests:
        print(f"Detected {len(manifests)} manifest URL(s):")
        for idx, m in enumerate(manifests, start=1):
            print(f"  {idx:02d}. {m}")

    candidates = parse_media_candidates(html, base_url=args.url)
    if not candidates and not manifests:
        print("No media candidates found.")
        return 0

    if candidates:
        print(f"Found {len(candidates)} media candidate(s):")
        for idx, c in enumerate(candidates, start=1):
            label = f" [{c.label}]" if c.label else ""
            type_info = f" type={c.type}" if c.type else ""
            print(f"  {idx:02d}. <{c.element}>{label}{type_info}: {c.url}")

    if args.check_status:
        urls = [c.url for c in candidates] + manifests
        if urls:
            print("\nChecking HTTP status of discovered URLs...")
            status_map = check_url_status(urls)
            for u, st in status_map.items():
                print(f"  {st} - {u}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
