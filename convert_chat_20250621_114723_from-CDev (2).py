#!/usr/bin/env python3
"""
Optimized Content Extraction and Multi-format Exporter

- Fetches URLs in parallel.
- Splits by h1/h2, with aggressive noise/duplication filtering.
- Exports each section as HTML, enhanced Markdown (with full YAML front matter), plaintext, and JSON.
- Concatenates all files by format, preserving order.
- Logs skipped and deduped sections for traceability.
"""

import concurrent.futures
import hashlib
import json
import logging
import os
import re
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import List, Tuple, Dict, Any
from urllib.parse import urlparse, urljoin

import requests
from bs4 import BeautifulSoup, NavigableString, Tag
from markdownify import markdownify as mdify

# Configuration
OUTPUT_DIR = Path("C:/dev/projects/content_extractor/output")
THREADS = min(8, os.cpu_count() or 4)
HEADERS_TO_SKIP = {
    "on this page", "was this helpful?", "related products", "more resources",
    "resources", "related resources", "features", "index", "table of contents"
}
HTML_NOISE_CLASSES = {"toc", "feedback", "sidebar", "breadcrumb", "nav", "header", "footer"}
MIN_SECTION_TEXT_LEN = 30  # Exclude extremely short/no-content sections

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
)
logger = logging.getLogger(__name__)


def slugify(text: str, maxlen: int = 50) -> str:
    safe = re.sub(r"[^\w\s-]", "", text).strip().lower().replace(" ", "_")
    safe = re.sub(r"_+", "_", safe)[:maxlen].strip("_")
    return safe or "section"


def slugify_url(url: str) -> str:
    parsed = urlparse(url)
    base = parsed.netloc + parsed.path
    return slugify(base)


def fetch_html(url: str, timeout: int = 12) -> str:
    logger.debug(f"Fetching {url}")
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.text


def clean_html_section(html: str) -> str:
    """Remove unwanted nav, feedback, and similar elements from section HTML."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(True):
        if (
            tag.get("class") and any(c in HTML_NOISE_CLASSES for c in tag.get("class"))
            or tag.name in {"nav", "aside", "footer", "form"}
        ):
            tag.decompose()
    return str(soup)


def filter_noise_heading(heading: str) -> bool:
    return heading.strip().lower() not in HEADERS_TO_SKIP


def split_sections(soup: BeautifulSoup) -> List[Tuple[str, str]]:
    """
    Splits soup into (section_title, section_html) for each <h1>/<h2> section,
    skipping navigation, feedback, and noise blocks.
    """
    dedup = set()
    sections = []
    for heading in soup.find_all(["h1", "h2"]):
        title = heading.get_text(strip=True)
        if not title or not filter_noise_heading(title):
            logger.info(f"Skipped noise heading: {title}")
            continue
        content_parts = []
        for sib in heading.find_next_siblings():
            if isinstance(sib, Tag) and sib.name in ["h1", "h2"]:
                break
            if isinstance(sib, NavigableString):
                if sib.strip():
                    content_parts.append(str(sib))
            elif isinstance(sib, Tag):
                if not (
                    sib.get("class")
                    and any(c in HTML_NOISE_CLASSES for c in sib.get("class"))
                ):
                    content_parts.append(str(sib))
        html = clean_html_section("".join(content_parts)).strip()
        dedup_key = (title.strip().lower(), hashlib.md5(html.encode()).hexdigest())
        # Skip if too short or already present
        if len(BeautifulSoup(html, "html.parser").get_text(strip=True)) < MIN_SECTION_TEXT_LEN:
            logger.info(f"Deduped or empty section: {title}")
            continue
        if dedup_key in dedup:
            logger.info(f"Deduped or empty section: {title}")
            continue
        dedup.add(dedup_key)
        sections.append((title, html))
    return sections


def build_front_matter(metadata: Dict[str, Any]) -> str:
    """YAML front matter for Markdown export."""
    # Safe YAML, use "quotes" on all fields with possible special chars
    items = [f'{k}: "{str(v).replace(\'"\', "\'")}"' for k, v in metadata.items()]
    return "---\n" + "\n".join(items) + "\n---\n\n"


def save_section(
    section: Tuple[str, str], base_dir: Path, url_slug: str, idx: int, url: str
) -> None:
    title, html = section
    safe_title = slugify(title)
    out_dir = base_dir / url_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"{idx:02d}_{safe_title}"

    # Metadata for all outputs
    metadata = {
        "title": title,
        "url": f"{url}#section-{idx}",
        "timestamp": datetime.utcnow().isoformat(timespec="seconds"),
        "canonical_url": url,
        "section_index": idx,
        "slug": safe_title,
    }

    # HTML
    html_doc = BeautifulSoup(
        f"""<html><head><meta charset='utf-8'/><title>{title}</title>
        <style>body{{font-family:Arial,sans-serif;margin:2em;}}h1,h2{{color:#333;}}</style>
        </head><body>
        <h1>{title}</h1>
        {html}
        </body></html>""", "html.parser"
    ).prettify()
    (out_dir / f"{prefix}.html").write_text(html_doc, encoding="utf-8")

    # Markdown (YAML front matter)
    md_content = mdify(html, heading_style="ATX")
    (out_dir / f"{prefix}.md").write_text(build_front_matter(metadata) + md_content, encoding="utf-8")

    # Plain text
    text = BeautifulSoup(html, "html.parser").get_text(separator="\n", strip=True)
    (out_dir / f"{prefix}.txt").write_text(f"{title}\n\n{text}", encoding="utf-8")

    # JSON summary
    summary = dict(metadata)
    summary.update({"html": html, "markdown": md_content, "text": text})
    (out_dir / f"{prefix}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def process_url(url: str, output_dir: Path):
    try:
        html = fetch_html(url)
        soup = BeautifulSoup(html, "html.parser")
        sections = split_sections(soup)
        slug = slugify_url(url)
        for i, sec in enumerate(sections, 1):
            save_section(sec, output_dir, slug, i, url)
        logger.info(f"Saved {len(sections)} clean sections for {url}")
    except Exception as e:
        logger.warning(f"Skip URL {url}: {e}")


def export_urls_parallel(urls: List[str], output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=THREADS) as executor:
        futures = [executor.submit(process_url, url, output_dir) for url in urls]
        for fut in concurrent.futures.as_completed(futures):
            if fut.exception():
                logger.error(f"Error during fetch/export: {fut.exception()}")


def combine_formats(output_dir: Path) -> None:
    """Concatenate all section files by format in output_dir into combined files, sorted."""
    exts = ["txt", "md", "html", "json"]
    for ext in exts:
        files = sorted(output_dir.rglob(f"*.{ext}"))
        if not files:
            continue
        if ext == "json":
            combined = [json.loads(f.read_text(encoding="utf-8")) for f in files]
            (output_dir / f"combined.{ext}").write_text(json.dumps(combined, indent=2), encoding="utf-8")
        elif ext == "html":
            parts = ["<html><body>"] + [f.read_text(encoding="utf-8") for f in files] + ["</body></html>"]
            (output_dir / f"combined.{ext}").write_text("\n".join(parts), encoding="utf-8")
        else:
            combined = "\n\n---\n\n".join(f.read_text(encoding="utf-8") for f in files)
            (output_dir / f"combined.{ext}").write_text(combined, encoding="utf-8")


def main():
    urls = [
        "https://developers.cloudflare.com/pages/",
        "https://developers.cloudflare.com/pages/configuration/branch-build-controls",
        "https://developers.cloudflare.com/pages/configuration/build-caching",
        "https://developers.cloudflare.com/pages/configuration/build-configuration",
        "https://developers.cloudflare.com/pages/configuration/build-image",
        "https://developers.cloudflare.com/pages/configuration/build-watch-paths",
        "https://developers.cloudflare.com/pages/configuration/custom-domains",
        "https://developers.cloudflare.com/pages/configuration/debugging-pages",
        "https://developers.cloudflare.com/pages/configuration/deploy-hooks",
        "https://developers.cloudflare.com/pages/configuration/early-hints",
        "https://developers.cloudflare.com/pages/configuration/git-integration",
        "https://developers.cloudflare.com/pages/configuration/git-integration/github-integration",
        "https://developers.cloudflare.com/pages/configuration/git-integration/gitlab-integration",
        "https://developers.cloudflare.com/pages/configuration/git-integration/troubleshooting",
        "https://developers.cloudflare.com/pages/configuration/headers",
        "https://developers.cloudflare.com/pages/configuration/monorepos",
        "https://developers.cloudflare.com/pages/configuration/preview-deployments",
        "https://developers.cloudflare.com/pages/configuration/redirects",
        "https://developers.cloudflare.com/pages/configuration/api",
        "https://developers.cloudflare.com/pages/configuration/rollbacks",
        "https://developers.cloudflare.com/pages/configuration/serving-pages",
        "https://developers.cloudflare.com/pages/functions",
        "https://developers.cloudflare.com/pages/functions/get-started",
        "https://developers.cloudflare.com/pages/functions/routing",
        "https://developers.cloudflare.com/pages/functions/api-reference",
        "https://developers.cloudflare.com/pages/functions/middleware",
        "https://developers.cloudflare.com/pages/functions/wrangler-configuration",
        "https://developers.cloudflare.com/pages/functions/local-development",
        "https://developers.cloudflare.com/pages/functions/bindings",
        "https://developers.cloudflare.com/pages/functions/typescript",
        "https://developers.cloudflare.com/pages/functions/advanced-mode",
        "https://developers.cloudflare.com/pages/functions/metrics",
        "https://developers.cloudflare.com/pages/functions/debugging-and-logging",
        "https://developers.cloudflare.com/pages/functions/pricing",
        "https://developers.cloudflare.com/pages/functions/module-support",
        "https://developers.cloudflare.com/pages/functions/smart-placement",
        "https://developers.cloudflare.com/pages/functions/source-maps",
        "https://developers.cloudflare.com/pages/tutorials",
        "https://developers.cloudflare.com/pages/demos",
        "https://developers.cloudflare.com/pages/how-to/custom-branch-aliases",
        "https://developers.cloudflare.com/pages/how-to/add-custom-http-headers",
        "https://developers.cloudflare.com/pages/how-to/deploy-a-wordpress-site",
        "https://developers.cloudflare.com/pages/how-to/web-analytics",
        "https://developers.cloudflare.com/pages/how-to/enable-zaraz",
        "https://developers.cloudflare.com/pages/how-to/npm-private-registry",
        "https://developers.cloudflare.com/pages/how-to/preview-with-cloudflare-tunnel",
        "https://developers.cloudflare.com/pages/how-to/redirect-to-custom-domain",
        "https://developers.cloudflare.com/pages/how-to/www-redirect",
        "https://developers.cloudflare.com/pages/how-to/build-commands-branches",
        "https://developers.cloudflare.com/pages/how-to/use-direct-upload-with-continuous-integration",
        "https://developers.cloudflare.com/pages/how-to/use-worker-for-ab-testing-in-pages",
        "https://developers.cloudflare.com/pages/platform/limits",
        "https://developers.cloudflare.com/workers/platform/storage-options",
        "https://developers.cloudflare.com/pages/platform/changelog",
        "https://developers.cloudflare.com/pages/platform/known-issues",
        "https://developers.cloudflare.com/workers/static-assets/migrate-from-pages",
        "https://developers.cloudflare.com/pages",
        "https://developers.cloudflare.com/pages",
        "https://developers.cloudflare.com/pages/tutorials",
        "https://developers.cloudflare.com/pages/demos",
        "https://developers.cloudflare.com/workers/static-assets/migrate-from-pages"
    ]
    export_urls_parallel(urls, OUTPUT_DIR)
    logger.info("Combining formats...")
    combine_formats(OUTPUT_DIR)
    logger.info("All done. Combined files created.")


if __name__ == "__main__":
    main()

# End-to-end test block for split_sections()
def _test_split_sections():
    html = """
    <h1>Main</h1><p>Main section.</p>
    <h2>Sub</h2><p>Subsection content.</p>
    <h2>On this page</h2><ul><li>Noise</li></ul>
    <h2>Was this helpful?</h2>
    """
    soup = BeautifulSoup(html, "html.parser")
    sections = split_sections(soup)
    assert sections and all(filter_noise_heading(t) for t, _ in sections), "Noise headings not filtered"
    assert all(len(BeautifulSoup(h, "html.parser").get_text(strip=True)) >= MIN_SECTION_TEXT_LEN for _, h in sections if h)
    print("split_sections test passed.")