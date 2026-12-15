"""Fetch a web page as plain text, for the `fetch_page` tool in Modules 1 and 2.

Web search itself runs on the model provider's side (OpenAI's built-in
`{"type": "web_search"}` tool), so no search API key is needed. This helper
covers the other half of research: reading a page the search turned up.
"""

from html.parser import HTMLParser

import httpx

_SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag in _SKIP and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if not self._skip_depth and data.strip():
            self.parts.append(data.strip())


def fetch_page_text(url: str, max_chars: int = 4000) -> str:
    """Return the readable text of `url`, truncated to `max_chars`. Errors come back as text."""
    try:
        resp = httpx.get(url, timeout=15, follow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0 (modular-workshops research agent)"})
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        return f"Could not fetch {url}: {exc}"
    if "html" not in resp.headers.get("content-type", "html"):
        return resp.text[:max_chars]
    parser = _TextExtractor()
    parser.feed(resp.text)
    text = " ".join(parser.parts)
    return text[:max_chars] + (" ... [truncated]" if len(text) > max_chars else "")
