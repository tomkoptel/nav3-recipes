# Scrapper

This folder contains a small, self-contained Python setup for scraping public page metadata (titles
and embedded media links) from websites for educational and debugging purposes.

Important:

- Only scrape content you have the legal right to access.
- Respect each website's Terms of Service and `robots.txt`.
- This script does NOT download or bypass protections for video streams; it only lists publicly
  visible media element sources on the page.

## Prerequisites

- Python 3.9+ installed and available on PATH
- macOS/Linux shell (tested on zsh/bash)

## Quick start

```bash
# From the project root
cd scrapper
./setup.sh

# Activate venv in current shell
source .venv/bin/activate

# Run the scraper against a URL
python scrape_site.py --url "https://example.com/page"

# Deactivate when done
deactivate
```

## What it does

- Fetches the HTML of the target page
- Parses for `<title>`, `<video>`, `<source>`, and `<iframe>` elements
- Prints any candidate media sources it finds
- Optionally checks HTTP status of discovered links

## Notes

- Many streaming sites load media dynamically with JavaScript, embed via third-party players, or use
  DRM-protected manifests (e.g., HLS/DASH). This script intentionally avoids circumventing such
  measures.
- If you control the target site or have written permission, consider adding a headless browser (
  e.g., Selenium/Playwright) to render JS and extract client-side-inserted nodes. Keep usage
  compliant with laws and site policies.

## Downloading when you have a direct media URL

If you have a direct MP4 or HLS (m3u8) URL and the right to download it, you can use the generic
`downloader.py` wrapper around `ffmpeg`:

```bash
# Example for HLS
python downloader.py \
  --url "https://example.cdn/path/playlist.m3u8" \
  --output "video.mp4" \
  --referer "https://example.com/page" \
  --cookie "key1=val1; key2=val2" \
  --header "Accept-Language: en-US,en;q=0.9"

# Example for MP4
python downloader.py \
  --url "https://example.cdn/path/video.mp4" \
  --output "video.mp4"
```

Requirements:

- `ffmpeg` must be installed and on PATH (macOS: `brew install ffmpeg`).
- Only use with content you’re authorized to download.

The downloader does not extract streaming URLs from embed pages and does not bypass DRM.
