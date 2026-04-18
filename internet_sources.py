import re
from typing import Optional

import requests

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _extract_html_text(html: str) -> str:
    if BeautifulSoup is None:
        text = re.sub(r"<script.*?>.*?</script>", " ", html, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"<style.*?>.*?</style>", " ", text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"<[^>]+>", " ", text)
        return _normalize(text)

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside"]):
        tag.decompose()

    text = soup.get_text(" ", strip=True)
    return _normalize(text)


def fetch_url_text(url: str, timeout: int = 12) -> Optional[str]:
    try:
        if not url.startswith(("http://", "https://")):
            return None

        headers = {
            "User-Agent": "StudyAI/1.0 (+local-learning-bot)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
        }
        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()

        content_type = (response.headers.get("Content-Type") or "").lower()
        if "text/plain" in content_type:
            text = _normalize(response.text)
        else:
            text = _extract_html_text(response.text)

        if len(text) < 120:
            return None

        return text[:20000]
    except Exception:
        return None


def fetch_web_context(urls: list[str], per_url_limit: int = 1) -> list[str]:
    contexts: list[str] = []
    seen = set()

    for raw in urls:
        url = raw.strip()
        if not url or url in seen:
            continue
        seen.add(url)

        text = fetch_url_text(url)
        if text:
            contexts.append(f"Quelle: {url}\n{text}")

        if len(contexts) >= max(1, per_url_limit * len(urls)):
            break

    return contexts
