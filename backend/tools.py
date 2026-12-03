"""
The two tools the researcher can call.

  web_search(query)   -> titles, URLs and snippets from Tavily
  read_webpage(url)   -> the readable text of one page

Both return plain strings (never raise), so a failure becomes information the
model can react to ("that page failed, try another") instead of a crash.
"""

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import requests
import trafilatura
from langchain_core.tools import tool

from key_pool import KeyPool, keys_from_env, looks_like_rate_limit

DEFAULT_RESULTS = 5
MAX_RESULTS = 8
MAX_PAGE_CHARS = 6000        # keep page text small so prompts stay cheap
MAX_DOWNLOAD_BYTES = 2_000_000
MAX_REDIRECTS = 3

_pool: KeyPool | None = None


def _get_pool() -> KeyPool:
    """Built on first use, after .env has been loaded."""
    global _pool
    if _pool is None:
        _pool = KeyPool(keys_from_env("TAVILY"))
    return _pool


def _search_with_key(key: str, query: str, count: int) -> list[dict]:
    from tavily import TavilyClient

    response = TavilyClient(api_key=key).search(query, max_results=count, search_depth="basic")
    return response.get("results", [])


@tool
def web_search(query: str, max_results: int = DEFAULT_RESULTS) -> str:
    """Search the web. Returns a list of results with title, URL and a short snippet.

    Use short, specific queries (a few words work best).

    Args:
        query: What to search for.
        max_results: How many results to return (default 5, max 8).
    """
    pool = _get_pool()
    if not pool:
        return "Web search isn't configured: add TAVILY_API_KEY_1 to the .env file."

    query = (query or "").strip()
    if not query:
        return "A search query is required."

    count = max(1, min(int(max_results or DEFAULT_RESULTS), MAX_RESULTS))
    last_error = None

    for key in pool.ordered_keys():
        try:
            results = _search_with_key(key, query, count)
        except Exception as exc:
            last_error = exc
            if looks_like_rate_limit(exc):
                pool.mark_limited(key)
            continue

        if not results:
            return f"No results found for '{query}'."
        lines = [f"Search results for '{query}':"]
        for r in results:
            title = (r.get("title") or "").strip()
            snippet = (r.get("content") or "").strip()[:400]
            lines.append(f"- {title} ({r.get('url', '')}): {snippet}")
        return "\n".join(lines)

    return f"Search failed on every configured key: {last_error}"


# ---------------------------------------------------------------------------
# read_webpage. The *model* chooses the URL, so we must not let it point the
# server at internal addresses (localhost, 10.x, cloud metadata, ...).
# ---------------------------------------------------------------------------

def is_public_url(url: str) -> bool:
    """True only for http(s) URLs whose host resolves to public IP addresses."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if (
                ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified
            ):
                return False
        return bool(infos)
    except (ValueError, OSError):
        return False


def _download(url: str) -> bytes:
    """Fetch a page, re-checking every redirect hop, with size and type limits."""
    for _ in range(MAX_REDIRECTS + 1):
        if not is_public_url(url):
            raise ValueError("only public http(s) URLs can be read")

        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (research-agent)"},
            timeout=10,
            stream=True,
            allow_redirects=False,
        )
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                if not location:
                    raise ValueError("redirect without a Location header")
                url = urljoin(url, location)
                continue

            resp.raise_for_status()
            ctype = resp.headers.get("Content-Type", "").lower()
            if "html" not in ctype and "text/plain" not in ctype:
                raise ValueError(f"unsupported content type: {ctype or 'unknown'}")

            data = b""
            for chunk in resp.iter_content(chunk_size=65536):
                data += chunk
                if len(data) >= MAX_DOWNLOAD_BYTES:
                    break
            return data
        finally:
            resp.close()

    raise ValueError("too many redirects")


@tool
def read_webpage(url: str) -> str:
    """Read the main text of one web page. Use this when a search snippet is not
    enough and you need the details from a specific page.

    Args:
        url: A full http(s) URL, usually taken from a web_search result.
    """
    try:
        html = _download((url or "").strip())
    except Exception as exc:
        return f"Could not read {url}: {exc}"

    text = trafilatura.extract(html, include_comments=False, include_tables=True)
    if not text or not text.strip():
        return f"Could not extract readable text from {url}."

    text = text.strip()
    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + "\n[...page truncated...]"
    return f"Content of {url}:\n{text}"


TOOLS = [web_search, read_webpage]
