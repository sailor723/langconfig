# Copyright (c) 2025 Cade Russell (Ghost Peony)
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""
Seed-time implementations of the DB-seeded built-in tools (seed source).
=======================================================================

This module is the SEED SOURCE for the built-in tools stored in the
``custom_tools`` table as ``is_builtin`` rows. The seeder
(scripts/seeds/in/seed_builtin_tools.py) bakes each tool's implementation into a
self-contained ``python_function`` row, so agents compile tools directly
from PostgreSQL at runtime — exactly like custom tools. This module is
only required at seed time (plus a few direct importers of the GraphIndex
helpers, which native_tools.py re-exports from here).

Never import from tools.native_tools.py here; tools/native_tools.py is the
thin runtime facade and re-exports from this module instead.
"""

import json
import logging
import re
from typing import Annotated, List, Literal, NotRequired, Optional, Dict, Any
from pathlib import Path
import asyncio
import sys
from contextvars import ContextVar

from typing_extensions import TypedDict

from pydantic import BaseModel, Field

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import InjectedToolCallId, StructuredTool, tool
from langchain_community.tools import DuckDuckGoSearchRun
from langgraph.prebuilt import InjectedState
from langgraph.types import Command
from core.state import DeepAgentState
import httpx
import os

# ---------------------------------------------------------------------------
# Phase 9 integration (GraphIndex cluster): keep the backend root and the
# Phase 9 package importable, mirroring the original tools/native_tools.py.
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _REPO_ROOT not in sys.path and os.path.isdir(_REPO_ROOT):
    sys.path.insert(0, _REPO_ROOT)
_PHASE9_DIR = os.path.abspath(
    os.path.join(_REPO_ROOT, "learning", "phase9")
)
if _PHASE9_DIR not in sys.path and os.path.isdir(_PHASE9_DIR):
    sys.path.insert(0, _PHASE9_DIR)

logger = logging.getLogger(__name__)

from tools.presentation_tools import (
    gen_pptx,
    gen_html_deck,
    gen_pdf_deck,
    doc_to_deck,
    doc_to_slides_outline,
    list_deck_templates,
)

# Tavily search - conditional to avoid import errors if not installed
try:
    from langchain_community.tools.tavily_search import TavilySearchResults
    TAVILY_AVAILABLE = True
except ImportError:
    TAVILY_AVAILABLE = False
    logger.warning("Tavily not available. Install with: pip install langchain-community tavily-python")


# =============================================================================
# Cluster: web (moved verbatim from tools/native_tools.py)
# =============================================================================

_ddg_search = None

def _deepseek_result_count(max_results) -> int:
    """How many results to ask for: 1–10, with nonsense meaning the default 5."""
    try:
        n = int(max_results)
    except (TypeError, ValueError):
        return 5
    if n <= 0:
        return 5
    return min(n, 10)


async def _deepseek_search(query: str, max_results: int, api_key: str):
    """DeepSeek's own Search API — one request, results **with** page content.

    ``POST https://api.deepseek.com/v1/tools/search`` with
    ``{"query", "count", "need_content"}``. Three properties matter here:

    * ``need_content: true`` returns extracted page text with each hit, so
      "search then fetch" collapses into one call — the notebook failure this
      backend was chosen for is an agent that stops after a headline;
    * billing is **per successful request** ($0.75 / 1,000), not per result or
      per token, so the request count is the cost and ``count`` is free;
    * the query is forwarded with its operators intact (``site:``, ``after:``,
      ``lang:``), which is how a freshness constraint becomes a query parameter
      instead of a prompt hope.

    Returns the same "N. title / url / snippet" block the other backends return,
    or None so the caller can fall through to the next provider. Never raises:
    a search failure must degrade to DuckDuckGo, not fail the turn.
    """
    import httpx as _httpx

    base = ""
    try:
        # A custom OpenAI-compatible endpoint is configured in the same
        # api_keys blob; the tools API lives beside it.
        from config import get_api_key_from_db as _get

        base = (_get("deepseek_base_url") or _get("deepseek_api_base") or "").strip()
    except Exception:
        base = ""
    url = (base.rstrip("/") if base else "https://api.deepseek.com") + "/v1/tools/search"

    try:
        async with _httpx.AsyncClient(timeout=20) as client:
            r = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "query": query,
                    # The API caps the useful range at 10 and `count` does not
                    # change the price, so clamp instead of refusing. A nonsense
                    # value (0, negative, non-numeric) means "unspecified" → 5.
                    "count": _deepseek_result_count(max_results),
                    "need_content": True,
                },
            )
            if r.status_code == 429:
                # Account-level QPS (100 search / 25 fetch). Not our error to
                # report to the model as "no results" — fall through instead.
                logger.warning("DeepSeek search rate-limited (429); falling back")
                return None
            if r.status_code != 200:
                logger.warning(
                    "DeepSeek search HTTP %s: %s", r.status_code, (r.text or "")[:200]
                )
                return None
            results = (r.json() or {}).get("results") or []
    except Exception as exc:  # noqa: BLE001 — a provider failure is not a turn failure
        logger.warning("DeepSeek search failed: %s", exc)
        return None

    if not results:
        return None  # an empty result set is not billed, and is not an answer
    lines = []
    for i, res in enumerate(results[:max_results]):
        content = (res.get("content") or "").strip()
        if len(content) > 800:
            content = content[:800] + "…"
        lines.append(
            f"{i + 1}. {res.get('title', '')}\n   {res.get('url', '')}\n   {content}"
        )
    return "\n\n".join(lines)


async def _try_configured_search_provider(query: str, max_results: int):
    """Pluggable search backends (tools-audit §4): use a configured provider
    key when present; returns formatted results or None to fall back to DDG.

    Keys are read LIVE from the single api-key table (models.api_keys) via
    the same get_api_key_from_db the LLM + tavily_search tools use — a user's
    adhoc Settings save is picked up on the next call, no seeding involved.

    Order is deliberate: DeepSeek first. It needs no new credential (the LLM key
    already held per account), bills $0.75/1k successful requests, and returns
    page content with the hits — see ``_deepseek_search``. Tavily and SerpAPI stay
    as the opt-in alternates that a supplied key turns on.
    """
    try:
        from config import get_api_key_from_db
        deepseek_key = (get_api_key_from_db("deepseek_api_key") or "").strip()
        tavily_key = (get_api_key_from_db("tavily_api_key") or "").strip()
        serper_key = (get_api_key_from_db("serper_api_key") or "").strip()
    except Exception:
        return None
    import httpx as _httpx

    if deepseek_key:
        deepseek_results = await _deepseek_search(query, max_results, deepseek_key)
        if deepseek_results:
            return deepseek_results

    if tavily_key:
        try:
            async with _httpx.AsyncClient(timeout=15) as client:
                r = await client.post(
                    "https://api.tavily.com/search",
                    json={"api_key": tavily_key, "query": query, "max_results": max_results},
                )
                results = r.json().get("results", [])
            if results:
                return "\n\n".join(
                    f"{i + 1}. {res.get('title', '')}\n   {res.get('url', '')}\n   {res.get('content', '')}"
                    for i, res in enumerate(results[:max_results])
                )
        except Exception:
            pass
    if serper_key:
        try:
            async with _httpx.AsyncClient(timeout=15) as client:
                # SerpAPI (serpapi.com) — NOT Serper.dev. These are different
                # services with different keys; the provider row + user key are
                # SerpAPI, so the search call must use serpapi.com/search.
                r = await client.get(
                    "https://serpapi.com/search",
                    params={"q": query, "num": max_results, "api_key": serper_key},
                )
                results = r.json().get("organic_results") or r.json().get("organic", [])
            if results:
                return "\n\n".join(
                    f"{i + 1}. {res.get('title', '')}\n   {res.get('link', '')}\n   {res.get('snippet', '')}"
                    for i, res in enumerate(results[:max_results])
                )
        except Exception:
            pass
    return None


def get_ddg_search():
    """Get or create the DuckDuckGo search tool instance."""
    global _ddg_search
    if _ddg_search is None:
        _ddg_search = DuckDuckGoSearchRun()
    return _ddg_search

# Hard retry cap for web_search: after this many FAILED attempts on the SAME
# query, the tool refuses to run again (hard stop) so an agent cannot burn the
# whole run retrying one search. Counters are process-local and keyed by the
# normalized query; a successful search resets the counter.
WEB_SEARCH_MAX_RETRIES = 3
_web_search_failures: "dict[str, int]" = {}


def _web_search_key(query: str) -> str:
    """Normalize a query to a stable retry-counter key."""
    return " ".join(query.lower().split())


def _web_search_record_failure(query: str) -> None:
    """Increment the failure count for a query (used only on failure paths)."""
    key = _web_search_key(query)
    _web_search_failures[key] = _web_search_failures.get(key, 0) + 1


def _web_search_record_success(query: str) -> None:
    """Reset the failure count for a query (used on a successful result)."""
    _web_search_failures.pop(_web_search_key(query), None)


def _web_search_blocked(query: str) -> bool:
    """True when a query has failed WEB_SEARCH_MAX_RETRIES times already."""
    return _web_search_failures.get(_web_search_key(query), 0) >= WEB_SEARCH_MAX_RETRIES


@tool
async def web_search(query: str, max_results: int = 8) -> str:
    """
    Search the web using DuckDuckGo's HTML API (async-safe, no event loop conflicts).

    Perfect for finding current information, news, articles, and general knowledge.
    Uses simple HTTP requests instead of the problematic DuckDuckGo library.

    HARD LIMIT: the same query is attempted at most 3 times. After 3 failed
    attempts (timeout / rate-limit / no results) this tool returns a hard-stop
    message; do not call it again with the same query — move on or rephrase.

    Args:
        query: The search query
        max_results: Maximum number of results to return

    Returns:
        Search results as formatted text

    Example:
        >>> await web_search("Battlefield 6 best weapons November 2025")
        >>> await web_search("Python async tutorial")
    """
    import re
    import random

    try:
        # HARD LIMIT: if this query already failed 3 times, refuse to run.
        if _web_search_blocked(query):
            return (
                f"Web search for '{query}' has already failed "
                f"{WEB_SEARCH_MAX_RETRIES} times. HARD STOP: do NOT retry this "
                f"query again. Move on with current knowledge or a new query."
            )

        # Pluggable search backends: prefer a configured provider key.
        provider_results = await _try_configured_search_provider(query, max_results)
        if provider_results is not None:
            _web_search_record_success(query)
            return provider_results

        logger.info(f"Web search (DuckDuckGo HTML): {query}")

        # Use DuckDuckGo's HTML search (no JavaScript, no new event loops)
        url = "https://html.duckduckgo.com/html/"
        params = {"q": query}

        # Rotate User-Agents to reduce CAPTCHA rate
        user_agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        ]

        headers = {
            "User-Agent": random.choice(user_agents),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }

        async with httpx.AsyncClient(timeout=15, headers=headers) as client:
            response = await client.post(url, data=params)
            response.raise_for_status()

            html = response.text

            # Check for CAPTCHA/rate limiting (DuckDuckGo returns 202 with anomaly challenge)
            if response.status_code == 202 or 'anomaly' in html.lower() or 'challenge' in html.lower():
                logger.warning(f"DuckDuckGo CAPTCHA/rate limit detected for query: {query}")
                _web_search_record_failure(query)
                remaining = WEB_SEARCH_MAX_RETRIES - _web_search_failures.get(_web_search_key(query), 0)
                return (
                    f"Web search is temporarily unavailable (rate limited by DuckDuckGo). "
                    f"The search provider has blocked requests from this IP address. "
                    f"CRITICAL: Do NOT retry this search — proceed with your current "
                    f"knowledge or other tools. ({remaining} attempt(s) left for this "
                    f"query before hard stop.)"
                )

            results = []

            # Extract result blocks: each DDG result is a div containing
            # result__a (title+URL) and result__snippet (summary). Capture
            # title / URL / snippet together so the agent can cite sources
            # and judge domain reliability — snippets alone are not enough.
            block_pattern = (
                r'<div class="result[^"]*"[^>]*>.*?'
                r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
                r'(?:.*?class="result__snippet"[^>]*>(.*?))?</div>'
            )
            blocks = re.findall(block_pattern, html, re.DOTALL | re.IGNORECASE)

            for url, title_raw, snippet_raw in blocks[:max_results]:
                title = _html_to_text(title_raw)
                snippet = _html_to_text(snippet_raw) if snippet_raw else ""
                if not title:
                    continue
                if len(snippet) > 400:
                    snippet = snippet[:400] + "…"
                results.append({"title": title, "url": url, "snippet": snippet})

            # Method 2: Fallback — extract from result__a (titles) if no
            # full blocks parsed (markup drift on the DDG side).
            if not results:
                title_pattern = r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
                title_matches = re.findall(title_pattern, html, re.IGNORECASE)
                for url, title_raw in title_matches[:max_results]:
                    title = _html_to_text(title_raw).strip()
                    if title and len(title) > 5:
                        results.append({"title": title, "url": url, "snippet": ""})

            # Method 3: Last resort — extract any text between result divs.
            if not results:
                result_blocks = re.findall(r'<div class="result[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL | re.IGNORECASE)
                for block in result_blocks[:max_results]:
                    text = _html_to_text(block)
                    if text and len(text) > 20:
                        results.append({"title": text[:300], "url": "", "snippet": ""})

            if not results:
                logger.warning(f"No DuckDuckGo results found - attempting Yahoo Search as fallback")
                yahoo_results = await _yahoo_search_fallback(query, max_results)
                if yahoo_results:
                    _web_search_record_success(query)
                    return yahoo_results
                
                logger.warning(f"No results found for: {query}")
                # Log a sample of the HTML for debugging
                logger.debug(f"HTML sample (first 1000 chars): {html[:1000]}")
                _web_search_record_failure(query)
                remaining = WEB_SEARCH_MAX_RETRIES - _web_search_failures.get(_web_search_key(query), 0)
                return (f"No search results found for: {query}. "
                        f"({remaining} attempt(s) left for this query before hard stop).")

            # Format results — title + URL + snippet so the agent can verify
            # the source's reliability and cite it inline.
            result_text = f"Search results for '{query}' (via DuckDuckGo):\n\n"
            for i, res in enumerate(results, 1):
                result_text += f"{i}. {res['title']}\n"
                if res.get("url"):
                    result_text += f"   URL: {res['url']}\n"
                if res.get("snippet"):
                    result_text += f"   {res['snippet']}\n"
                result_text += "\n"

            logger.info(f"Web search returned {len(results)} results for: {query}")
            _web_search_record_success(query)
            return result_text

    except httpx.TimeoutException:
        logger.error(f"Web search timeout for: {query}")
        _web_search_record_failure(query)
        remaining = WEB_SEARCH_MAX_RETRIES - _web_search_failures.get(_web_search_key(query), 0)
        return (f"Search timed out. ({remaining} attempt(s) left for this query before "
                f"hard stop — if 0, do NOT retry this query.)")
    except Exception as e:
        logger.error(f"Web search failed: {e}")
        _web_search_record_failure(query)
        # Try Yahoo fallback on ANY failure
        try:
            yahoo_results = await _yahoo_search_fallback(query, max_results)
            if yahoo_results:
                _web_search_record_success(query)
                return yahoo_results
            remaining = WEB_SEARCH_MAX_RETRIES - _web_search_failures.get(_web_search_key(query), 0)
            return (f"Error performing web search: {str(e)} "
                    f"({remaining} attempt(s) left for this query before hard stop).")
        except Exception as fallback_e:
            logger.warning(f"Yahoo fallback also failed: {fallback_e}")
            remaining = WEB_SEARCH_MAX_RETRIES - _web_search_failures.get(_web_search_key(query), 0)
            return (f"Error performing web search: {str(e)} "
                    f"({remaining} attempt(s) left for this query before hard stop).")

async def _yahoo_search_fallback(query: str, max_results: int = 8) -> Optional[str]:
    """Fallback search using Yahoo."""
    try:
        import re as _re
        from bs4 import BeautifulSoup
        
        # Format query for Yahoo with proper percent-encoding.
        from urllib.parse import quote_plus
        formatted_query = quote_plus(query)
        url = f"https://search.yahoo.com/search?p={formatted_query}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        }
        
        async with httpx.AsyncClient(timeout=10, headers=headers) as client:
            response = await client.get(url)
            if response.status_code != 200:
                return None
                
            soup = BeautifulSoup(response.text, 'html.parser')

            results = []
            # Yahoo real results live in div.algo containers (each holds a
            # title anchor + description); nav links live elsewhere.
            for algo in soup.select('div.algo, div.dd.algo')[: max_results]:
                a = algo.find('a', href=True)
                if not a:
                    continue
                url = a.get('href', '')
                # Decode the Yahoo redirect wrapper to the target URL so the
                # agent can verify the real domain (and cite it cleanly).
                # Yahoo encodes the target in the path as /RU=<urlencoded>.
                if 'r.search.yahoo.com' in url or url.startswith('/'):
                    _ru = _re.search(r'/RU=([^/]+)', url)
                    if _ru:
                        from urllib.parse import unquote as _unquote
                        real = _unquote(_ru.group(1))
                        if real.startswith(('http://', 'https://')):
                            url = real
                title = a.get_text().strip()
                snippet_el = algo.select_one('.compText, .st, .compText.aAbs, p')
                snippet = snippet_el.get_text().strip() if snippet_el else ''
                if not title and not snippet:
                    continue
                results.append({"title": title, "url": url, "snippet": snippet[:400]})
                if len(results) >= max_results:
                    break

            if not results:
                return None

            result_text = f"Search results for '{query}' (via Yahoo):\n\n"
            for i, res in enumerate(results, 1):
                result_text += f"{i}. {res['title']}\n"
                if res.get("url"):
                    result_text += f"   URL: {res['url']}\n"
                if res.get("snippet"):
                    result_text += f"   {res['snippet']}\n"
                result_text += "\n"

            return result_text
    except Exception as e:
        logger.warning(f"Yahoo fallback failed: {e}")
        return None


def _validate_fetch_url(url: str):
    """SSRF guard for web_fetch: reject non-http(s) URLs and any host that
    resolves to a private/loopback/link-local/cloud-metadata address.

    Returns an error message, or None when the URL is safe to fetch.
    """
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
    except ValueError:
        return f"Error: invalid URL: {url}"
    if parsed.scheme not in ("http", "https"):
        return f"Error: only http/https URLs are supported (got '{parsed.scheme}')"
    if not parsed.hostname:
        return f"Error: invalid URL (no host): {url}"
    # Delegate the IP-range checks to the shared factory validator (also used
    # by ToolFactory custom tools, keeping one source of truth for SSRF rules).
    try:
        from core.tools.factory.base import ToolFactory
        ToolFactory._validate_url_ssrf(url)
    except ValueError as e:
        return f"Error: {e}"
    return None


# Max characters of CLEAN text returned by web_fetch — caps what enters the
# LLM context so one heavy page cannot blow the token budget. Raw HTML is
# stripped to text first (see _html_to_text), so this cap is on real content.
WEB_FETCH_MAX_TEXT_CHARS = 20_000


def _html_to_text(raw: str) -> str:
    """Strip markup from a fetched HTML page down to readable text.

    Removes script/style/template blocks first (they carry no readable
    content), then tags, then collapses whitespace. HTML entities are
    unescaped (e.g. &amp; -> &). This is a cheap, dependency-free cleaner —
    NOT a full readability/boilerplate extractor — so navigation menus may
    still leak through; the caller (agent + prompt) is told to prefer
    article/primary content.

    Args:
        raw: Raw HTML document text as fetched.

    Returns:
        Cleaned plain-text approximation of the page.
    """
    import html as _html
    import re as _re

    # Drop non-content blocks entirely (scripts, styles, templates, SVG).
    text = _re.sub(
        r"<(script|style|template|noscript|svg|head|nav|footer|form)[^>]*>.*?</\1>",
        " ",
        raw,
        flags=_re.IGNORECASE | _re.DOTALL,
    )
    # Replace block-level tags with newlines so paragraphs survive.
    text = _re.sub(
        r"</(p|div|h[1-6]|li|tr|br|section|article|header)>",
        "\n",
        text,
        flags=_re.IGNORECASE,
    )
    # Strip every remaining tag.
    text = _re.sub(r"<[^>]+>", " ", text)
    # Unescape entities (&amp; &lt; &nbsp; …).
    text = _html.unescape(text)
    # Collapse runs of whitespace / blank lines.
    text = _re.sub(r"[ \t\r\f\v]+", " ", text)
    text = _re.sub(r"\n[ \t]+", "\n", text)
    text = _re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


@tool
async def web_fetch(url: str, timeout: int = 10) -> str:
    """Fetch the content of a webpage as clean text.

    HTML markup is stripped automatically and the result is capped at
    20000 chars — this keeps token usage low. For long-form articles the
    returned text may be truncated; prefer fetching specific article URLs
    over landing/home pages, and fetch several pages rather than one huge
    page.

    Args:
        url: The URL to fetch
        timeout: Request timeout in seconds (default: 10)

    Returns:
        The text content of the webpage (HTML tags removed, length-capped)

    Example:
        >>> await web_fetch("https://example.com/article")
    """
    try:
        logger.info(f"Fetching URL: {url}")

        # SSRF guard with manual redirect handling: every hop is re-validated,
        # so a public page can never bounce us onto localhost / metadata IPs.
        final_url = url
        for _ in range(5):
            err = _validate_fetch_url(final_url)
            if err:
                return err
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                async with client.stream("GET", final_url) as response:
                    response.raise_for_status()
                    if response.is_redirect:
                        final_url = response.headers.get("location", "")
                        if not final_url:
                            return "Error fetching URL: redirect without Location header"
                        continue
                    # Bound the body size — never buffer an unbounded response.
                    MAX_BODY = 2 * 1024 * 1024  # 2MB cap
                    chunks = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        chunks.append(chunk)
                        total += len(chunk)
                        if total > MAX_BODY:
                            return (f"Error fetching URL: response exceeds "
                                    f"{MAX_BODY // (1024 * 1024)}MB size limit")
                    content_type = response.headers.get("content-type", "")
                    if "text" in content_type or "html" in content_type:
                        raw = b"".join(chunks).decode("utf-8", errors="replace")
                        logger.info(f"Fetched {len(raw)} chars from {url}")
                        # Token saver: strip HTML markup so only readable text
                        # enters the LLM context, then cap the length so one
                        # heavy page cannot blow the agent's token budget.
                        text = _html_to_text(raw) if "html" in content_type else raw
                        if len(text) > WEB_FETCH_MAX_TEXT_CHARS:
                            text = text[:WEB_FETCH_MAX_TEXT_CHARS] + (
                                "\n\n...[truncated: page exceeds "
                                f"{WEB_FETCH_MAX_TEXT_CHARS} chars]"
                            )
                        return text
                    return f"Content type '{content_type}' is not text-based"
        return "Error fetching URL: too many redirects"

    except httpx.HTTPError as e:
        logger.error(f"HTTP error fetching {url}: {e}")
        return f"Error fetching URL: {str(e)}"
    except Exception as e:
        logger.error(f"Error fetching {url}: {e}")
        return f"Error: {str(e)}"


# =============================================================================
# Retrieval over documents (embedding search — the semantic-search tutorial)
# =============================================================================

async def rag_index(path: str, reset: bool = False) -> str:
    """
    用我：把【本账号】的文档切块、嵌入、写进检索集合（rag_search 搜的就是它）。
    别用我：只是想读一份文件的内容，用 read_file；查平台库用 pg_query。
Index a file or folder into this account's retrieval collection.

    This is the step between "the file exists" and "`rag_search` can find it". It is
    a TOOL rather than only a script (`scripts/rag_index.py`) because the document-QA
    agent is the one place retrieval is taught: without this half, the agent could
    say "nothing is indexed yet" and had no way to fix that.

    Cost, stated up front so the model can decide: every chunk becomes one local
    embedding call. A 20-page PDF is ~200 chunks; that is minutes, not seconds, and
    the turn waits for it. Index once, then ask many questions.

    Idempotency: chunk ids are content-derived, so re-indexing the same unchanged
    file updates its chunks instead of duplicating them. `reset=true` drops the
    collection first — the honest choice after editing a document, because
    otherwise the old chunks of deleted text stay retrievable.

    Args:
        path: File or folder path. Relative paths resolve against the backend
            directory. Folders are walked for .pdf/.txt/.md/.csv/.log/.html.
        reset: Drop this account's collection before indexing.

    Returns:
        A one-line report: how many files, how many chunks, how long, and which
        collection it wrote to — the numbers that later explain a vague answer.
    """
    from core.context.current_user import current_user_id

    try:
        user_id = current_user_id()
        if user_id is None:
            return "No account context for this run, so there is no collection to write to."
        from core.rag import index_file
        from pathlib import Path as _Path

        target = _Path(path).expanduser()
        if not target.is_absolute():
            from services import user_roots

            backend_dir = _Path(user_roots.install_root()).parent
            target = (backend_dir / target).resolve()
        if not target.exists():
            return f"Not found: {target}. Indexing needs a real file or folder."

        import time as _time

        started = _time.time()
        report = index_file(user_id, str(target), reset=bool(reset))
        elapsed = _time.time() - started
        return (
            f"Indexed {report.get('documents', 1)} file(s) → {report.get('chunks', 0)} chunks "
            f"in {elapsed:.0f}s into {report.get('collection')}. "
            f"Now call rag_search before answering questions about this document."
        )
    except Exception as exc:  # noqa: BLE001 — an indexing failure is not a turn failure
        logger.warning("rag_index failed: %s", exc)
        return f"Indexing failed: {exc}. Say so rather than answering from memory."


async def rag_search(query: str, k: int = 4) -> str:
    """
    用我：检索【本账号上传的文档】的段落（向量检索），答案要标来源。
    别用我：查平台库用 pg_query；要整本文档的目录结构用 graphindex_*。
Search the documents this account has indexed, by meaning.

    This is the tutorial's retrieval step exposed as a tool:
    https://docs.langchain.com/oss/python/langchain/knowledge-base

    Returns the nearest passages with their **source and page**, so the model can
    cite where a claim came from. The header says out loud that these are the only
    passages available: a retrieval tool whose output looks like a general answer
    invites the model to continue from its own memory, which is the failure the
    document-chat case exists to expose.

    Scoped to the caller's own collection (`lc_kb_u<id>`), so an agent cannot search
    another account's documents — the collection is chosen from the identity, never
    from an argument.

    Args:
        query: What to look for, in natural language. Not keywords — this is a
            semantic search, so the question the user asked is a valid query.
        k: How many passages to return (1-20, default 4). More passages means more
            context but a weaker signal-to-noise ratio; if the answer is "vague",
            raise this, and if it is "wrong", lower it.

    Returns:
        Numbered passages with `source p.<page>` labels and a distance score, or an
        explanation of why there is nothing to search.
    """
    from core.context.current_user import current_user_id

    try:
        user_id = current_user_id()
        if user_id is None:
            return (
                "No account context for this run, so no document index to search. "
                "Do not answer from memory — say the documents could not be searched."
            )
        from core.rag import has_index, search_with_scores

        if not has_index(user_id):
            return (
                "No documents are indexed for this account yet. Index a document "
                "first; until then say you cannot search the documents rather than "
                "answering from your own knowledge."
            )
        pairs = search_with_scores(user_id, query, k=max(1, min(int(k or 4), 20)))
    except Exception as exc:  # noqa: BLE001 — a retrieval failure is not a turn failure
        logger.warning("rag_search failed: %s", exc)
        return f"Document search failed: {exc}. Do not answer from memory — tell the user the search failed."

    if not pairs:
        return "No passages matched this query. Say the documents do not cover it."

    lines = [
        f"{len(pairs)} passage(s) from the indexed documents. These are the ONLY "
        "passages available: cite them by number, and if they do not answer the "
        "question say so instead of filling the gap yourself.",
        "",
    ]
    for i, (doc, distance) in enumerate(pairs, start=1):
        md = doc.metadata or {}
        source = md.get("source") or "unknown"
        page = f" p.{md['page']}" if md.get("page") else ""
        text = "\n".join(line.rstrip() for line in (doc.page_content or "").splitlines()).strip()
        lines.append(f"[{i}] {source}{page} (distance {float(distance):.3f})\n{text}")
        lines.append("")
    return "\n".join(lines).strip()


# =============================================================================
# Tavily Search (AI-optimized web search, requires API key)
# =============================================================================

@tool
async def tavily_search(query: str, max_results: int = 5) -> str:
    """
    Search the web using Tavily - an AI-optimized search engine.

    Returns structured, summarized results perfect for AI consumption.
    Requires TAVILY_API_KEY configured in Settings > API Keys.

    Use this for more accurate, context-aware search results compared
    to general web search. Especially good for research questions.

    Args:
        query: The search query
        max_results: Maximum number of results to return (default: 5)

    Returns:
        Search results as formatted text

    Example:
        >>> await tavily_search("LangGraph v1.0 middleware system")
        >>> await tavily_search("Python async patterns", max_results=3)
    """
    try:
        from config import get_api_key_from_db

        api_key = get_api_key_from_db("tavily_api_key")
        if not api_key:
            return (
                "Tavily API key not configured.\n\n"
                "To use Tavily search:\n"
                "1. Go to Settings > API Keys\n"
                "2. Add your TAVILY_API_KEY\n"
                "3. Alternatively, use web_search (DuckDuckGo, free, no key required)"
            )

        if not TAVILY_AVAILABLE:
            # langchain_community is always present in LangConfig; the flag
            # guards environments where it is missing. We call Tavily's REST
            # API directly below (no wrapper dependency), so this is only a
            # soft guard.
            pass

        logger.info(f"Tavily search: {query}")

        # Call the Tavily REST API directly — the langchain wrapper's
        # parameter names keep changing across versions (api_key vs
        # tavily_api_key) and it wants an env var in some versions. Direct
        # HTTP is stable and returns the same structured content.
        import httpx as _httpx

        async with _httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "max_results": max_results,
                    "include_answer": False,
                },
            )
            r.raise_for_status()
            data = r.json()

        results = data.get("results") or []
        if not results:
            return f"No results found for: {query}"

        result_text = f"Search results for '{query}' (via Tavily):\n\n"
        for i, r_item in enumerate(results, 1):
            content = r_item.get("content", "")
            url = r_item.get("url", "")
            if url:
                result_text += f"{i}. {content}\n   Source: {url}\n\n"
            else:
                result_text += f"{i}. {content}\n\n"

        logger.info(f"Tavily search returned {len(results)} results for: {query}")
        return result_text

    except Exception as e:
        logger.error(f"Tavily search failed: {e}")
        return f"Tavily search error: {str(e)}"


# =============================================================================


# =============================================================================
# Cluster: filesystem (moved verbatim from tools/native_tools.py)
# =============================================================================

# File System Tools (DeepAgents standard naming)
# See: https://docs.langchain.com/oss/python/deepagents/harness
# =============================================================================

# ---------------------------------------------------------------------------
# Workspace sandbox helpers — shared by all filesystem tools. write_file already
# enforced containment; the read/list/search tools now apply the same policy so
# an agent cannot read arbitrary server paths (.env, /etc, source dirs, ...).
# ---------------------------------------------------------------------------

# The run-root binding lives in services/user_roots.py: the tools an agent runs are
# code snapshots generated from this module, so a ContextVar declared *here* would be
# inlined into each snapshot as a separate object and a binding set here would never
# reach it. One declaration, imported by both sides.
from services.user_roots import (  # noqa: E402
    bind_run_root,
    clear_run_root,
    current_run_root,
)


def _sandbox_roots() -> list:
    """Roots the filesystem tools are allowed to touch (resolved).

    The FIRST root is where relative paths land and where `bash` starts, and it is
    the **caller's** workspace (`<install>/users/<id>/`), not the install root. That
    distinction is the whole point: with the install root in this list, every account's
    tree (`users/<someone else>/…`) was an allowed path, so one person's agent could
    read another's files by absolute path — and a bare `pwd` in the shell answered with
    the shared root, which is how the agent decided to work there.

    The other entries are shared by design: `data/` holds the knowledge base, and
    `.workspace_data` / the presentation dir are tool-owned.
    """
    backend_dir = Path(__file__).resolve().parent.parent
    from services import user_roots

    try:
        private_root = user_roots.current_root()   # run binding → identity → owner
    except Exception:  # no identity and no DB → fall back to the install root
        private_root = backend_dir / "outputs"

    roots = [
        private_root,                        # this person's tree (write_file home, bash cwd)
        backend_dir / ".workspace_data",     # agent workspaces (AGENTS.md etc.)
        backend_dir / "data",                # uploaded documents / analysis outputs
        backend_dir.parent / "data",         # repo-root data/ (sql-skill-generator etc.)
    ]
    # Tool-owned presentation output dir (gen_pptx) so agents can read decks.
    present_dir = os.getenv("PRESENTATION_OUTPUT_DIR", "/tmp/langconfig-tools/presentations")
    roots.append(Path(present_dir))
    return [r.resolve() for r in roots]


def _resolve_sandbox_path(path_str: str):
    """Resolve *path_str* and enforce the workspace sandbox.

    Returns (resolved_path, None) on success, or (None, error_message)
    when the path escapes the allowed workspace roots.
    """
    try:
        path = Path(path_str).resolve()
    except (OSError, RuntimeError, ValueError) as e:
        return None, f"Error: invalid path '{path_str}': {e}"
    for root in _sandbox_roots():
        try:
            path.relative_to(root)
            return path, None
        except ValueError:
            continue
    # A RELATIVE path ("upload/orders.xlsx") is how an agent names a file in ITS OWN workspace, but
    # `Path(...).resolve()` resolves against the server's cwd (`backend/`), which is not in any
    # sandbox root — so the check above refused the most natural path there is. Measured on the
    # table-building agent: it could not find its own uploaded workbook with glob/read_any_file
    # and burned a whole turn asking for the file path. Try each root, first existing wins.
    if not Path(path_str).is_absolute():
        for root in _sandbox_roots():
            candidate = (root / path_str).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            if candidate.exists():
                return candidate, None
    # A VIRTUAL path ("/upload/brief.docx") is how the agent's own file tools display its workspace, so it is
    # the form an agent naturally passes to a reader. `/upload/brief.docx` is not a real absolute path, so the
    # check above refuses it — measured: three refusals in one turn while the file sat in the workspace the
    # agent was told to read. Resolve it under each allowed root, and only accept a path that exists there.
    if path_str.startswith("/"):
        for root in _sandbox_roots():
            candidate = (root / path_str.lstrip("/")).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            if candidate.exists():
                return candidate, None
    return (None, f"Error: Path '{path_str}' is outside the allowed workspace. "
                  f"Filesystem tools are restricted to project outputs, workspace "
                  f"data, uploaded documents, and presentation output.")


_SKILL_PATH = re.compile(r"(?:^|/)skills/(?:builtin|personal(?:/[^/]+)?)/([a-z0-9][a-z0-9-]*)/SKILL\.md$")


def _skill_id_from_path(path: str) -> str | None:
    """The skill id if this path is a skill's SKILL.md, else None.

    Deliberately narrow: `skills/<builtin|personal>/<id>/SKILL.md`, with the personal root allowed one extra
    segment for the account. A file that merely lives under a folder called `skills` is not a skill read.
    """
    match = _SKILL_PATH.search(path.replace("\\", "/"))
    return match.group(1) if match else None


@tool
def read_file(file_path: str, offset: int = 0, limit: int = None, max_chars: int = 500_000) -> str:
    """
    用我：读工作区里的文本文件（可带 offset/limit）。
    别用我：pdf/docx/pptx 等多格式文档用 read_any_file；图片用 read_image。

    Read the contents of a file with optional line offset and limit.

    Supports plain text files (.txt, .md, .py, .json, .csv, etc.) plus
    binary documents: PDF (.pdf), Word (.docx), PowerPoint (.pptx) and Excel
    (.xlsx).
    Binary formats are converted to text (line-numbered like any other file):
    a .docx keeps its headings, lists and tables, a .pptx keeps its slides and
    speaker notes, and a .xlsx comes back sheet by sheet with its cell values.

    Embedded pictures cannot be read here - they are pixels, not text - but the
    output says how many there are, and `read_any_file` reads them (OCR, plus a
    description from the vision model).
    Legacy .ppt / .doc (pre-2007) and spreadsheets are not supported - convert
    them first (.docx / .pptx, or .csv for a sheet).

    Args:
        file_path: Path to the file to read
        offset: Line number to start reading from (0-indexed, default: 0)
        limit: Maximum number of lines to read (default: None for all lines)
        max_chars: Maximum characters to read (default: 500000)

    Returns:
        File contents with line numbers

    Example:
        >>> read_file("src/main.py")
        >>> read_file("logs/app.log", offset=100, limit=50)
        >>> read_file("report.pdf")
        >>> read_file("slides.pptx")
    """
    try:
        path, err = _resolve_sandbox_path(file_path)
        if err:
            return err

        if not path.exists():
            return f"Error: File not found: {file_path}"

        if not path.is_file():
            return f"Error: Path is not a file: {file_path}"

        # A skill's SKILL.md is read as a plain file in the sandbox mirror (`skills/<type>/<id>/SKILL.md`), so
        # counting only the `skill` tool left the common path uncounted — the reason the UI read "0 uses" for a
        # library that agents had been reading all along.
        _skill_id = _skill_id_from_path(str(path))
        if _skill_id:
            try:
                from core.skills.registry import get_skill_registry
                get_skill_registry().record_usage(_skill_id, "automatic", "success", source="read_file")
            except Exception:               # counting must never fail a read
                pass

        # Binary document formats are converted to plain text first; the
        # line-numbering / offset / limit logic below applies to all formats.
        ext = path.suffix.lower()
        if ext == ".pdf":
            content = _extract_pdf_text(path)
        elif ext == ".docx":
            content = _extract_docx_text(path)
        elif ext == ".pptx":
            content = _extract_pptx_text(path)
        elif ext in (".xlsx", ".xlsm"):
            content = _extract_xlsx(path)[0] or "Error: no data found in workbook"
        elif ext in (".ppt", ".doc", ".xls"):
            # 老格式走 services/legacy_doc.py 的共享转换链(同一份实现,
            # 聊天上传那条路也用它)。转不出来才报错,而且报错要能照着做。
            from services.legacy_doc import legacy_to_text, unsupported_hint
            content, _who = legacy_to_text(path)
            if not content.strip():
                return unsupported_hint(ext)
        else:
            # Bounded read: never slurp an arbitrarily large file into memory
            # before truncating. The 2MB ceiling is generous and the offset /
            # limit / max_chars slicing below still applies on top of it.
            MAX_READ_BYTES = 2 * 1024 * 1024
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                content = fh.read(MAX_READ_BYTES + 1)
            if len(content) > MAX_READ_BYTES:
                content = content[:MAX_READ_BYTES] + "\n...[file too large to read in full; truncated]..."
        lines = content.split('\n')

        # Apply offset and limit
        if offset > 0:
            lines = lines[offset:]
        if limit is not None:
            lines = lines[:limit]

        # Add line numbers
        start_line = offset + 1
        numbered_lines = [f"{start_line + i:4d}| {line}" for i, line in enumerate(lines)]
        result = '\n'.join(numbered_lines)

        if len(result) > max_chars:
            result = result[:max_chars] + f"\n\n[Truncated - content exceeds {max_chars} characters]"

        logger.info(f"Read file: {file_path} ({len(lines)} lines)")
        return result

    except UnicodeDecodeError:
        return f"Error: File is not a text file or uses unsupported encoding"
    except Exception as e:
        logger.error(f"Error reading file {file_path}: {e}")
        return f"Error reading file: {str(e)}"

# Backwards compatibility alias
file_read = read_file


# ---------------------------------------------------------------------------
# Binary document extraction helpers (used by read_file)
# Libraries imported lazily so the module stays import-safe when compiled
# into a self-contained DB row by the seeding pipeline.
# ---------------------------------------------------------------------------

def _extract_pdf_text(path: Path) -> str:
    """Extract readable text from a PDF, grouped page by page."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return "Error: pypdf is not installed. Run: pip install pypdf"
    reader = PdfReader(str(path))
    pages = []
    for i, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"[Page {i}]\n{text}")
    return "\n\n".join(pages) if pages else "Error: no extractable text found in PDF"


def _docx_pictures(document_or_path, with_blobs: bool = True) -> list:
    """Embedded pictures in a .docx, in document order.

    Returns ``[{index, label, anchor, ext, bytes[, blob]}]``. python-docx exposes
    inline shapes without saying *where* they sat, so the pictures are walked
    from the document XML — which also finds pictures inside table cells and text
    boxes. ``anchor`` is the text of the picture's own paragraph (or the last
    paragraph before it), which is what lets a reader say where a picture was.

    Takes an open ``docx.Document`` or a path, so a caller that already has the
    document open does not pay for a second one.
    """
    try:
        from docx.oxml.ns import qn
    except ImportError:
        return []
    document = document_or_path
    if not hasattr(document, "element"):
        import docx as _docx

        document = _docx.Document(str(document_or_path))

    pictures = []
    last_text = ""
    for paragraph in document.element.body.iter(qn("w:p")):
        text = "".join(node.text or "" for node in paragraph.iter(qn("w:t"))).strip()
        for blip in paragraph.iter(qn("a:blip")):
            rid = blip.get(qn("r:embed")) or blip.get(qn("r:link"))
            if not rid:
                continue
            part = document.part.related_parts.get(rid)
            blob = getattr(part, "blob", None) if part is not None else None
            if not blob:
                continue
            entry = {
                "index": len(pictures),
                "label": f"[Picture {len(pictures) + 1}]",
                "anchor": (text or last_text or "no surrounding text")[:120],
                "ext": Path(str(getattr(part, "partname", ""))).suffix.lower() or ".png",
                "bytes": len(blob),
            }
            if with_blobs:
                entry["blob"] = blob
            pictures.append(entry)
        if text:
            last_text = text
    return pictures


def _extract_docx(path: Path, with_blobs: bool = False):
    """``(text, pictures)`` from one .docx, from a single open.

    The text keeps the document's own structure — a heading stays a heading, a
    list item a bullet, a table a table — because flattening it to bare
    paragraphs throws away the only outline a .docx has. Pictures cannot be read
    here (they are pixels, not text): they are inventoried, and the caller that
    can read them does — ``read_any_file`` OCRs them and describes them.
    """
    import docx

    document = docx.Document(str(path))
    lines: List[str] = []
    for paragraph in document.paragraphs:
        text = (paragraph.text or "").strip()
        if not text:
            continue
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        if style.startswith("Heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            lines.append(f"{'#' * min(int(level), 6)} {text}")
        elif style.startswith("List") or style in ("List Bullet", "List Number"):
            lines.append(f"- {text}")
        else:
            lines.append(text)
    for table in document.tables:
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            lines.append("[Table]")
            lines.extend(rows)

    return "\n".join(lines), _docx_pictures(document, with_blobs=with_blobs)


XLSX_MAX_ROWS = int(os.getenv("LANGCONFIG_XLSX_MAX_ROWS", "200"))
XLSX_MAX_COLS = int(os.getenv("LANGCONFIG_XLSX_MAX_COLS", "40"))
XLSX_MAX_SHEETS = int(os.getenv("LANGCONFIG_XLSX_MAX_SHEETS", "10"))
XLSX_CELL_MAX_CHARS = int(os.getenv("LANGCONFIG_XLSX_CELL_MAX_CHARS", "200"))


def _cell_text(value) -> str:
    """One cell as the text a reader should see (not ``25.0`` for 25)."""
    import datetime as _dt

    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, _dt.datetime):
        return value.date().isoformat() if value.time() == _dt.time(0, 0) else value.isoformat(sep=" ")
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return f"{value:g}"
    text = str(value).replace("\n", " ").strip()
    return text[:XLSX_CELL_MAX_CHARS]


def _xlsx_media(path: Path) -> tuple:
    """``(images, charts)`` inside the .xlsx zip — counted, never rendered."""
    try:
        import zipfile

        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
        return (sum(1 for n in names if n.startswith("xl/media/")),
                sum(1 for n in names if n.startswith("xl/charts/chart")))
    except Exception:
        return (0, 0)


def _extract_xlsx(path: Path, with_blobs: bool = False):
    """``(text, [])`` from one .xlsx, sheet by sheet.

    A spreadsheet is a grid, not prose: each sheet becomes a heading and each row
    a ``|``-separated line, so the columns still line up for whoever reads it.

    Cells are read twice on purpose: once for calculated values and once for the
    formulas. A workbook Excel saved carries cached results, so the value pass is
    what a reader wants; a workbook written by code (openpyxl, pandas) usually
    carries **no** cached results, and then a formula cell is empty — which would
    silently drop whole columns. Where the value pass has nothing, the formula is
    shown instead. Pictures and charts are not read (a chart is not an image until
    something renders it) but they are counted and named.
    """
    from openpyxl import load_workbook

    def read(data_only: bool):
        workbook = load_workbook(str(path), data_only=data_only, read_only=True)
        try:
            sheets = []
            for index, sheet in enumerate(workbook.worksheets):
                if index >= XLSX_MAX_SHEETS:
                    break
                rows = []
                for row in sheet.iter_rows(max_row=XLSX_MAX_ROWS + 1,
                                           max_col=XLSX_MAX_COLS, values_only=True):
                    rows.append([_cell_text(cell) for cell in row])
                sheets.append({
                    "title": sheet.title,
                    "hidden": getattr(sheet, "sheet_state", "visible") != "visible",
                    "rows": rows,
                })
            return sheets, max(0, len(workbook.worksheets) - XLSX_MAX_SHEETS)
        finally:
            workbook.close()

    values, extra_sheets = read(data_only=True)
    formulas, _ = read(data_only=False)

    sections, total_rows = [], 0
    for sheet, formula_sheet in zip(values, formulas):
        formula_rows = formula_sheet["rows"]
        lines, overflow = [], False
        for number, row in enumerate(sheet["rows"]):
            if number >= XLSX_MAX_ROWS:
                overflow = True
                break
            fallback = formula_rows[number] if number < len(formula_rows) else []
            merged = []
            for column, cell in enumerate(row):
                if not cell and column < len(fallback) and fallback[column].startswith("="):
                    cell = fallback[column]          # no cached result: show the formula
                merged.append(cell)
            while merged and merged[-1] == "":
                merged.pop()
            if any(merged):
                lines.append(" | ".join(merged))
        title = f"[Sheet: {sheet['title']}{' (hidden)' if sheet['hidden'] else ''}]"
        if overflow:
            lines.append(f"... (more rows not shown: this sheet is longer than "
                         f"{XLSX_MAX_ROWS} rows)")
        total_rows += len(lines) - (1 if overflow else 0)
        sections.append(title + "\n" + ("\n".join(lines) if lines else "(no data)"))

    if total_rows == 0:                # every sheet empty: nothing to hand back
        return "", []

    notes = []
    if extra_sheets:
        notes.append(f"[{extra_sheets} more sheet(s) not shown: only the first "
                     f"{XLSX_MAX_SHEETS} are read]")
    images, charts = _xlsx_media(path)
    if images or charts:
        notes.append(f"[Media: {images} image(s), {charts} chart(s) embedded — a spreadsheet's "
                     f"pictures and charts are not rendered here]")
    return "\n\n".join([*sections, *notes]), []


def _picture_note(pictures: list) -> str:
    """Tell a text-only caller that pictures exist and who can read them.

    Only ``read_file`` and the SDK path get this: they extract text and cannot
    see pixels, so they must at least say the pixels are there. The reader that
    *does* read them appends its own sections instead.
    """
    if not pictures:
        return ""
    return (f"[Pictures: {len(pictures)} embedded picture(s) — their text and content are "
            f"not in this file's text; read them with read_any_file]")


def _extract_docx_text(path: Path) -> str:
    """Extract text from a Word .docx: headings, lists, paragraphs, then tables."""
    try:
        text, pictures = _extract_docx(path)
    except ImportError:
        return "Error: python-docx is not installed. Run: pip install python-docx"
    note = _picture_note(pictures)
    joined = "\n".join(part for part in (text, note) if part)
    return joined or "Error: no text found in document"


def _pptx_pictures(presentation_or_path, with_blobs: bool = True) -> list:
    """Pictures in a .pptx, in slide order: ``[{index, label, anchor, …}]``.

    Walks into groups, because a picture inside a grouped shape is still a
    picture. Takes an open ``Presentation`` or a path.
    """
    try:
        from pptx.enum.shapes import MSO_SHAPE_TYPE
    except ImportError:
        return []
    presentation = presentation_or_path
    if not hasattr(presentation, "slides"):
        from pptx import Presentation

        presentation = Presentation(str(presentation_or_path))

    def walk(shapes):
        for shape in shapes:
            yield shape
            try:
                grouped = shape.shape_type == MSO_SHAPE_TYPE.GROUP
            except Exception:
                grouped = False
            if grouped:
                yield from walk(shape.shapes)

    pictures = []
    for number, slide in enumerate(presentation.slides, start=1):
        for shape in walk(slide.shapes):
            try:
                if shape.shape_type != MSO_SHAPE_TYPE.PICTURE:
                    continue
                image = shape.image
                blob = image.blob
            except Exception:
                continue
            entry = {
                "index": len(pictures),
                "label": f"[Picture {len(pictures) + 1}]",
                "anchor": f"slide {number}",
                "ext": "." + (getattr(image, "ext", "") or "png").lower(),
                "bytes": len(blob),
            }
            if with_blobs:
                entry["blob"] = blob
            pictures.append(entry)
    return pictures


def _extract_pptx(path: Path, with_blobs: bool = False):
    """``(text, pictures)`` from one .pptx, from a single open.

    Slide text, tables and **speaker notes** — the notes are usually where the
    substance is, and the legacy extractor dropped them.
    """
    from pptx import Presentation

    prs = Presentation(str(path))
    slides = []
    for i, slide in enumerate(prs.slides, start=1):
        parts = [f"[Slide {i}]"]
        for shape in slide.shapes:
            if shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    parts.append(text)
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        parts.append(" | ".join(cells))
        notes = ""
        try:
            if slide.has_notes_slide:
                frame = slide.notes_slide.notes_text_frame
                notes = (frame.text or "").strip() if frame is not None else ""
        except Exception as e:  # a broken notes part must not fail the read
            logger.debug(f"no speaker notes for slide {i}: {e}")
        if notes:
            parts.append(f"[Speaker notes]\n{notes}")
        slides.append("\n".join(parts))

    return "\n\n".join(slides), _pptx_pictures(prs, with_blobs=with_blobs)


def _extract_pptx_text(path: Path) -> str:
    """Extract text from a PowerPoint .pptx, slide by slide, notes included."""
    try:
        text, pictures = _extract_pptx(path)
    except ImportError:
        return "Error: python-pptx is not installed. Run: pip install python-pptx"
    note = _picture_note(pictures)
    joined = "\n\n".join(part for part in (text, note) if part)
    return joined or "Error: no text found in presentation"


def _split_text_blocks(content: str) -> list:
    """Split text content into ``(kind, text)`` blocks for format-aware rendering.

    Markdown-style heading lines (``#`` / ``##`` / ``###``) become headings;
    blank-line-separated chunks become paragraphs. ``kind`` is one of
    ``h1`` / ``h2`` / ``h3`` / ``p``.
    """
    blocks = []
    for raw in (content or "").replace("\r\n", "\n").split("\n\n"):
        text = raw.strip()
        if not text:
            continue
        if text.startswith("# "):
            blocks.append(("h1", text[2:].strip()))
        elif text.startswith("## "):
            blocks.append(("h2", text[3:].strip()))
        elif text.startswith("### "):
            blocks.append(("h3", text[4:].strip()))
        else:
            blocks.append(("p", text))
    if not blocks:
        blocks.append(("p", ""))
    return blocks


def _render_html_document(content: str, title: str = "Document") -> str:
    """Wrap text content into a self-contained, styled HTML document."""
    import html as _html

    safe_title = _html.escape(title or "Document")
    blocks = _split_text_blocks(content)
    # Only prepend the filename heading when the content has no H1 of its own.
    parts = [] if any(kind == "h1" for kind, _ in blocks) else [f"<h1>{safe_title}</h1>"]
    for kind, text in blocks:
        safe = _html.escape(text).replace("\n", "<br>")
        if kind == "h1":
            parts.append(f"<h1>{safe}</h1>")
        elif kind == "h2":
            parts.append(f"<h2>{safe}</h2>")
        elif kind == "h3":
            parts.append(f"<h3>{safe}</h3>")
        else:
            parts.append(f"<p>{safe}</p>")
    body = "\n".join(parts)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{safe_title}</title>
<style>
  body {{ font-family: -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, 'PingFang SC', 'Microsoft YaHei', sans-serif; max-width: 820px; margin: 40px auto; padding: 0 24px; color: #1f2328; line-height: 1.7; }}
  h1 {{ font-size: 26px; border-bottom: 2px solid #d0d7de; padding-bottom: 8px; }}
  h2 {{ font-size: 20px; margin-top: 28px; }}
  h3 {{ font-size: 16px; margin-top: 22px; }}
  p {{ font-size: 15px; }}
  pre, code {{ background: #f6f8fa; border-radius: 4px; }}
  code {{ padding: 1px 4px; }}
  pre {{ padding: 12px; overflow-x: auto; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _add_pdf_font(pdf) -> str:
    """Register the first usable Unicode font on ``pdf`` and return its family.

    Tries common CJK-capable system fonts (macOS/Windows/Linux) so non-Latin
    text renders correctly; falls back to the built-in Latin-1 ``Helvetica``
    when none is available. ``FPDF`` is imported lazily by the caller, so the
    parameter is deliberately unannotated.

    NOTE: fpdf2's ``add_font`` API changed — older versions accepted
    ``font_index=`` (positional index inside a .ttc collection); 2.8.x renamed
    it to ``collection_font_number=``. A plain ``.ttf`` (e.g. Arial Unicode)
    needs no index at all and is tried first. Passing the old kwarg on 2.8.x
    raised ``TypeError``, every candidate failed, and the fallback
    ``Helvetica`` (Latin-1 only) then threw ``FPDFUnicodeEncodingException``
    for CJK text.
    """
    import os as _os

    # Plain .ttf candidates first (no collection index needed).
    ttf_candidates = [
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/msyh.ttf",
    ]
    for path in ttf_candidates:
        if not _os.path.isfile(path):
            continue
        try:
            pdf.add_font("DocFont", "", path)
            pdf.add_font("DocFont", "B", path)
            return "DocFont"
        except Exception:
            continue

    # .ttc collections (face 0) — try the current kwarg first, then the old
    # spelling, then no index (some fpdf2 builds default to face 0).
    ttc_candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in ttc_candidates:
        if not _os.path.isfile(path):
            continue
        for kw in ("collection_font_number", "font_index"):
            try:
                pdf.add_font("DocFont", "", path, **{kw: 0})
                pdf.add_font("DocFont", "B", path, **{kw: 0})
                return "DocFont"
            except Exception:
                continue
        try:
            pdf.add_font("DocFont", "", path)
            pdf.add_font("DocFont", "B", path)
            return "DocFont"
        except Exception:
            continue
    return "Helvetica"


def _document_title(path: Path, title: Optional[str] = None) -> str:
    """The heading a rendered document gets when its content has no H1 of its own.

    ``title`` is the file the caller actually asked for. That distinction matters:
    a renderer may be handed a *temporary* path (FormatAwareBackend renders to one
    before copying the bytes into place), and deriving the title from that path is
    how documents ended up headed ``Langconfig-Doc-4f2a`` instead of the filename
    the user chose.
    """
    source = Path(title).stem if title else (path.stem or "Document")
    # Filenames separate words with underscores, hyphens or both; a document
    # heading reads better with spaces.
    words = re.sub(r"[_\-]+", " ", source or "Document").split()
    return " ".join(word.capitalize() for word in words) or "Document"


def _has_own_title(blocks: list) -> bool:
    """True when the markdown carries its own H1 — then we must not add one.

    The HTML renderer has always worked this way; Word and PDF used to prepend a
    filename heading regardless, which is why a report titled "# Quarterly Report"
    arrived with "Quarterly Report" twice at the top.
    """
    return any(kind == "h1" for kind, _ in blocks)


def _write_pdf_file(path: Path, content: str, title: Optional[str] = None) -> None:
    """Generate a PDF from text content using fpdf2 (lazy import keeps the
    backend import-safe when the package is not installed).

    ``title`` names the document; without it the path's own stem is used, which is
    what a caller rendering straight to the final file wants.
    """
    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    family = _add_pdf_font(pdf)
    blocks = _split_text_blocks(content)
    if not _has_own_title(blocks):
        pdf.set_font(family, "B", 15)
        pdf.multi_cell(0, 8, _document_title(path, title))
        pdf.ln(3)

    for kind, text in blocks:
        if kind == "h1":
            pdf.set_font(family, "B", 14)
        elif kind == "h2":
            pdf.set_font(family, "B", 12)
        elif kind == "h3":
            pdf.set_font(family, "B", 11)
        else:
            pdf.set_font(family, "", 11)
        pdf.multi_cell(0, 8, text)
        if kind != "p":
            pdf.ln(1)
        else:
            pdf.ln(2)

    pdf.output(str(path))


def _write_docx_file(path: Path, content: str, title: Optional[str] = None) -> None:
    """Generate a .docx from text content using python-docx (lazy import).

    ``title`` names the document; without it the path's own stem is used.
    """
    from docx import Document

    doc = Document()
    blocks = _split_text_blocks(content)
    if not _has_own_title(blocks):
        doc.add_heading(_document_title(path, title), level=0)
    for kind, text in blocks:
        if kind == "h1":
            doc.add_heading(text, level=1)
        elif kind == "h2":
            doc.add_heading(text, level=2)
        elif kind == "h3":
            doc.add_heading(text, level=3)
        else:
            doc.add_paragraph(text)
    doc.save(str(path))


def _write_file_impl(
    file_path: str,
    content: str,
    _workspace_context: dict = None,
    _agent_context: dict = None
) -> str:
    """
    Implementation of write_file tool with workspace-aware file storage.

    The output format follows the requested file extension: ``.md`` and other
    plain-text extensions are written verbatim, while ``.html`` / ``.pdf`` /
    ``.docx`` are rendered as proper documents from the text content.

    Args:
        file_path: The filename to create
        content: The content to write
        _workspace_context: Context about the workspace (project_id, workflow_id, task_id)
        _agent_context: Context about the agent creating the file (agent_label, agent_type, node_id, etc.)
    """
    try:
        # SECURITY: Sanitize file path to prevent dangerous directory creation
        # Extract just the filename, stripping ALL directory components
        original_path = file_path
        filename = Path(file_path).name  # Gets just "report.md" from any path

        # Block suspicious paths — if a protected directory component appears
        # anywhere outside the bare filename, refuse instead of silently
        # rewriting the path (a silent sanitize hides bugs from the agent).
        dangerous_patterns = [
            'langconfig', 'backend', 'src', 'node_modules', '.git',
            'frontend', 'api', 'core', 'services', 'models'
        ]
        path_lower = file_path.lower()
        for pattern in dangerous_patterns:
            if pattern in path_lower and pattern not in filename.lower():
                logger.warning(f"Blocked dangerous path: {file_path} (contains '{pattern}')")
                return (f"Error: refusing to write to '{file_path}': path contains "
                        f"protected directory component '{pattern}'. Write into the "
                        f"workspace output folder instead (e.g. '{filename}').")

        # Always use organized workspace for better file management
        from services.workspace_manager import get_workspace_manager, AGENT_GENERATED_DIR

        workspace_mgr = get_workspace_manager()

        # If workspace context provided, use it; otherwise use a default workspace
        if _workspace_context:
            # Per-agent workspace root takes precedence: used as-is, no
            # workflow/task subdirectories appended. Generated deliverables
            # land in the dedicated "generated" subfolder (uploads live in
            # "upload", instruction docs at the root).
            workspace_root = _workspace_context.get('workspace_root')
            if workspace_root:
                workspace = Path(workspace_root).resolve()
                workspace.mkdir(parents=True, exist_ok=True)
                workspace = workspace / AGENT_GENERATED_DIR
                workspace.mkdir(parents=True, exist_ok=True)
            else:
                # Use custom output path if configured for this workflow
                custom_output_path = _workspace_context.get('custom_output_path')
                workspace = workspace_mgr.get_task_workspace_with_override(
                    project_id=_workspace_context.get('project_id'),
                    workflow_id=_workspace_context.get('workflow_id'),
                    task_id=_workspace_context.get('task_id'),
                    custom_output_path=custom_output_path
                )
        else:
            # Default to outputs/default/ - use workspace manager's base_dir for consistent path
            workspace = workspace_mgr.base_dir / "default"
            workspace.mkdir(parents=True, exist_ok=True)

        # Write file to workspace directory (use just the filename, not full path)
        path = (workspace / filename).resolve()  # Use sanitized filename only
        workspace_resolved = workspace.resolve()

        # Security: Ensure file is within workspace
        # Use Path.is_relative_to() for robust cross-platform comparison
        try:
            path.relative_to(workspace_resolved)
        except ValueError:
            logger.warning(f"Security: Blocked write outside workspace: {path} not in {workspace_resolved}")
            return f"Error: Cannot write outside workspace directory"

        # Create parent directories if they don't exist
        path.parent.mkdir(parents=True, exist_ok=True)

        # Format-aware rendering based on the requested file extension:
        # markdown and other plain-text formats are written verbatim, while
        # html / pdf / docx are rendered as real documents from the content.
        ext = path.suffix.lower()
        if ext == ".html":
            path.write_text(_render_html_document(content, title=filename), encoding="utf-8")
        elif ext == ".pdf":
            _write_pdf_file(path, content)
        elif ext == ".docx":
            _write_docx_file(path, content)
        else:
            # Plain text formats: markdown, txt, json, csv, py, etc.
            path.write_text(content, encoding="utf-8")

        # Phase 2: durable storage copy when STORAGE_MODE=db (no-op in local).
        # Read the bytes back so binary outputs (pdf/docx) persist correctly.
        workspace_mgr.persist_output(path, path.read_bytes())

        logger.info(f"Wrote file: {path} ({len(content)} chars)")

        # Record file metadata in database if we have context
        _record_file_metadata(
            filename=filename,
            file_path=path,
            workspace=workspace,
            content=content,
            workspace_context=_workspace_context,
            agent_context=_agent_context
        )

        # Record initial version for diff tracking
        _record_file_version(
            file_path=path,
            operation="create",
            content=content,
            workspace_context=_workspace_context,
            agent_context=_agent_context
        )

        return f"Successfully wrote {len(content)} characters to {path.name}"

    except Exception as e:
        logger.error(f"Error writing file {file_path}: {e}")
        return f"Error writing file: {str(e)}"


def _record_file_version(
    file_path: Path,
    operation: str,
    content: str = None,
    old_string: str = None,
    new_string: str = None,
    workspace_context: dict = None,
    agent_context: dict = None
) -> None:
    """
    Record a file version in the database for diff viewing.

    This creates a FileVersion record that tracks changes to files,
    enabling version history and diff viewing in the UI.

    Args:
        file_path: Full path to the file
        operation: "create", "edit", or "replace"
        content: Full content for create/replace operations
        old_string: For edit operations, the string that was replaced
        new_string: For edit operations, the replacement string
        workspace_context: Context about the workspace (project_id, workflow_id, task_id)
        agent_context: Context about the agent making the change
    """
    try:
        import hashlib
        from db.database import SessionLocal
        from models.workspace_file import WorkspaceFile
        from models.file_version import FileVersion
        from services.workspace_manager import get_workspace_manager

        # Compute relative path from outputs/ directory
        workspace_mgr = get_workspace_manager()
        outputs_dir = workspace_mgr.base_dir
        try:
            relative_path = str(file_path.relative_to(outputs_dir))
        except ValueError:
            relative_path = str(file_path)

        db = SessionLocal()
        try:
            # Find or create the WorkspaceFile record
            workspace_file = db.query(WorkspaceFile).filter(
                WorkspaceFile.file_path == relative_path
            ).first()

            if not workspace_file:
                logger.debug(f"No WorkspaceFile record found for {relative_path}, skipping version tracking")
                return

            # Get the current version number
            max_version = db.query(FileVersion).filter(
                FileVersion.workspace_file_id == workspace_file.id
            ).count()
            new_version_number = max_version + 1

            # Compute content hash if we have content
            content_hash = None
            if content:
                content_hash = hashlib.sha256(content.encode('utf-8')).hexdigest()

            # Calculate line changes for edits
            lines_added = None
            lines_removed = None
            change_summary = None

            if operation == "create":
                lines_added = content.count('\n') + 1 if content else 0
                lines_removed = 0
                change_summary = f"Created file with {lines_added} lines"
            elif operation == "edit" and old_string and new_string:
                old_lines = old_string.count('\n')
                new_lines = new_string.count('\n')
                lines_added = max(0, new_lines - old_lines)
                lines_removed = max(0, old_lines - new_lines)
                change_summary = f"Replaced {len(old_string)} chars with {len(new_string)} chars"
            elif operation == "replace":
                lines_added = content.count('\n') + 1 if content else 0
                change_summary = f"Replaced entire file ({lines_added} lines)"

            # Create the version record
            file_version = FileVersion(
                workspace_file_id=workspace_file.id,
                version_number=new_version_number,
                content_hash=content_hash,
                content_snapshot=content if operation in ("create", "replace") else None,
                operation=operation,
                old_string=old_string,
                new_string=new_string,
                agent_label=agent_context.get('agent_label') if agent_context else None,
                agent_type=agent_context.get('agent_type') if agent_context else None,
                node_id=agent_context.get('node_id') if agent_context else None,
                task_id=workspace_context.get('task_id') if workspace_context else None,
                execution_id=workspace_context.get('execution_id') if workspace_context else None,
                change_summary=change_summary,
                lines_added=lines_added,
                lines_removed=lines_removed,
            )
            db.add(file_version)
            db.commit()

            logger.debug(f"Recorded version {new_version_number} for {relative_path} (operation: {operation})")

        finally:
            db.close()

    except Exception as e:
        # Don't fail the file operation if version recording fails
        logger.warning(f"Could not record file version: {e}")


def _record_file_metadata(
    filename: str,
    file_path: Path,
    workspace: Path,
    content: str,
    workspace_context: dict = None,
    agent_context: dict = None
) -> None:
    """
    Record file metadata in the database for tracking and organization.

    This creates a WorkspaceFile record that tracks which agent created the file,
    the workflow context, and other metadata for later retrieval.
    """
    try:
        from db.database import SessionLocal
        from models.workspace_file import WorkspaceFile
        from services.workspace_manager import get_workspace_manager
        import mimetypes

        # Compute relative path from outputs/ directory (use workspace manager for consistent path)
        workspace_mgr = get_workspace_manager()
        outputs_dir = workspace_mgr.base_dir
        try:
            relative_path = str(file_path.relative_to(outputs_dir))
        except ValueError:
            # File is not under outputs/, use absolute path
            relative_path = str(file_path)

        # Get file extension and mime type
        extension = file_path.suffix.lower() if file_path.suffix else None
        mime_type, _ = mimetypes.guess_type(str(file_path))

        # Create database session
        db = SessionLocal()
        try:
            # Use the actual file size on disk (binary outputs like pdf/docx
            # have no meaningful text-length equivalent).
            actual_size = file_path.stat().st_size if file_path.exists() else len(content.encode('utf-8'))

            # Check if file record already exists (update if so)
            existing = db.query(WorkspaceFile).filter(
                WorkspaceFile.file_path == relative_path
            ).first()

            if existing:
                # Update existing record
                existing.size_bytes = actual_size
                existing.mime_type = mime_type
                if agent_context:
                    existing.agent_label = agent_context.get('agent_label')
                    existing.agent_type = agent_context.get('agent_type')
                    existing.node_id = agent_context.get('node_id')
                    existing.description = agent_context.get('description')
                    existing.content_type = agent_context.get('content_type')
                    existing.original_query = agent_context.get('original_query')
                db.commit()
                logger.debug(f"Updated file metadata for: {relative_path}")
            else:
                # Owner: whoever this run belongs to. Migration 034 backfilled every
                # pre-existing row so that no workspace file is ownerless — a new row
                # written without one breaks that invariant, and an ownerless row is
                # visible to nobody (or to everybody) depending on the query, which is
                # how one person's deliverable disappears from the Files panel.
                from services import workspace_scope

                owner_id = workspace_scope.owner_id(db)

                # Create new record
                file_record = WorkspaceFile(
                    owner_id=owner_id,
                    filename=filename,
                    file_path=relative_path,
                    size_bytes=actual_size,
                    mime_type=mime_type,
                    extension=extension,
                    # Workspace context
                    project_id=workspace_context.get('project_id') if workspace_context else None,
                    workflow_id=workspace_context.get('workflow_id') if workspace_context else None,
                    workflow_name=workspace_context.get('workflow_name') if workspace_context else None,
                    task_id=workspace_context.get('task_id') if workspace_context else None,
                    execution_id=workspace_context.get('execution_id') if workspace_context else None,
                    # Agent context
                    agent_label=agent_context.get('agent_label') if agent_context else None,
                    agent_type=agent_context.get('agent_type') if agent_context else None,
                    node_id=agent_context.get('node_id') if agent_context else None,
                    description=agent_context.get('description') if agent_context else None,
                    content_type=agent_context.get('content_type') if agent_context else None,
                    original_query=agent_context.get('original_query') if agent_context else None,
                    tags=agent_context.get('tags', []) if agent_context else [],
                )
                db.add(file_record)
                db.commit()
                logger.debug(f"Recorded file metadata for: {relative_path}")

        finally:
            db.close()

    except Exception as e:
        # Don't fail the file write if metadata recording fails
        logger.warning(f"Could not record file metadata: {e}")

def _write_file_error_handler(error: Exception) -> str:
    """Custom error handler for write_file validation errors"""
    error_str = str(error)

    # Check if this is a Pydantic validation error for missing content
    if "ValidationError" in str(type(error)) and "content" in error_str and "Field required" in error_str:
        # Check if this looks like a truncated tool call (max_tokens reached)
        # Pattern: only file_path present, no content (common when LLM runs out of tokens)
        if "input_value={" in error_str and "'file_path':" in error_str:
            return (
                "⚠️ TOKEN LIMIT REACHED - YOUR RESPONSE WAS CUT OFF!\n\n"
                "You tried to write a very long file but ran out of output tokens. "
                "The content parameter was truncated before it could be sent.\n\n"
                "TO FIX THIS, you must split your content into smaller pieces:\n"
                "1. Write Part 1 with write_file() (keep under 3000 chars)\n"
                "2. Then use edit_file() to append Part 2, 3, etc.\n\n"
                "Example:\n"
                "  write_file(file_path='doc.md', content='# My Doc\\n[PART 1 HERE - max 3000 chars]\\n<!-- MORE -->')\n"
                "  edit_file(file_path='doc.md', old_string='<!-- MORE -->', new_string='[PART 2 CONTENT...]')"
            )
        else:
            return (
                "CRITICAL ERROR - STOP AND READ THIS CAREFULLY:\n\n"
                "You called write_file() with ONLY file_path but FORGOT the content parameter.\n\n"
                "WRONG (what you did):   write_file(file_path='report.md')\n"
                "CORRECT (what to do):   write_file(file_path='report.md', content='Your full content here')\n\n"
                "BEFORE your next tool call:\n"
                "1. STOP - Do NOT immediately retry write_file\n"
                "2. First, compose your complete file content as a string\n"
                "3. THEN call write_file with BOTH file_path AND content parameters\n\n"
                "Example of correct usage:\n"
                "write_file(\n"
                "    file_path='analysis.md',\n"
                "    content='# Analysis Report\\n\\nHere is the full content...'\n"
                ")"
            )

    # For other errors, return the original error message
    return f"write_file error: {error_str}"

# Create the tool with custom error handling and explicit args schema
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field as PydanticField

class WriteFileArgs(BaseModel):
    """Arguments for write_file tool - BOTH are REQUIRED"""
    file_path: str = PydanticField(
        ...,  # ... means required in Pydantic
        description="REQUIRED: The filename to create. The extension picks the output "
                    "format: '.md' markdown, '.html' styled page, '.pdf' PDF document, "
                    "'.docx' Word document, or plain text (.txt/.json/.csv/.py). "
                    "Directory path is ignored."
    )
    content: str = PydanticField(
        ...,  # ... means required in Pydantic
        description="REQUIRED: The COMPLETE text content to write to the file. "
                    "Use markdown headings (# / ## / ###) for pdf/html/docx titles. "
                    "You MUST provide this parameter."
    )

write_file = StructuredTool.from_function(
    func=_write_file_impl,
    name="write_file",
    args_schema=WriteFileArgs,
    description="""Write content to a file. REQUIRES 2 PARAMETERS: file_path AND content.

MANDATORY PARAMETERS (you MUST provide BOTH):
1. file_path (str): Filename like 'report.md' (directory ignored for security)
2. content (str): The COMPLETE file content - DO NOT omit this parameter!

WRONG: write_file(file_path='test.md')  ← MISSING content, will ERROR
CORRECT: write_file(file_path='test.md', content='# My Report\\nContent here...')

SUPPORTED FORMATS — pick the format by file extension:
- .md    Markdown document (stored as-is)
- .html  Styled, self-contained HTML page (rendered from the content)
- .pdf   PDF document (headings + paragraphs rendered from the content)
- .docx  Word document (headings + paragraphs rendered from the content)
- .txt / .json / .csv / .py  plain text (stored as-is)
Use markdown headings (# / ## / ###) in content so pdf/html/docx outputs
get proper document structure.

Files are saved to the workflow's organized output directory.
Users can view, preview, and download files from the 'Files' tab.

If you don't have content ready yet, DO NOT call this tool until you do.""",
    handle_tool_error=_write_file_error_handler
)

# Backwards compatibility alias
file_write = write_file


# =============================================================================
# Agent Documents (DB mode) — formal document persistence
# =============================================================================
# When STORAGE_MODE=db, agents persist their FINAL deliverables through
# save_document into the agent_documents table (dedicated, versioned,
# queryable). FS mode keeps the legacy write_file flow. The tool mirrors the
# write_file pattern: a StructuredTool wrapper whose args schema hides the
# runtime-injected context kwargs (bound by ToolLoader at load time).

class SaveDocumentArgs(BaseModel):
    """Arguments for save_document tool."""
    title: str = PydanticField(
        ...,
        description="REQUIRED: Title of the formal document (e.g., 'Q3 Market Analysis Report')."
    )
    content: str = PydanticField(
        ...,
        description="REQUIRED: The COMPLETE final document content (markdown/text)."
    )
    doc_type: str = PydanticField(
        "report",
        description="Optional document type: report, notes, data, plan, code (default: report)."
    )


def _save_document_impl(
    title: str,
    content: str,
    doc_type: str = "report",
    _workspace_context: dict = None,
    _agent_context: dict = None,
) -> str:
    """Persist a formal document into the agent_documents table (DB mode).

    Saving with the same (project, title) bumps the version chain instead of
    overwriting, so the Workbench can list/get any historical version.
    """
    try:
        from models.agent_document import AgentDocument
        from db.database import SessionLocal

        # Resolve execution context; fall back to the process env vars other
        # DB tools use (GRAPHINDEX_PROJECT_ID) when no context was bound.
        ctx = _workspace_context or {}
        project_id = ctx.get("project_id")
        execution_id = ctx.get("execution_id")
        agent_id = (_agent_context or {}).get("agent_id")
        # A project-less chat passes project_id=0 as its "no project" sentinel
        # (api/chat/messages.py: `_session_project_id or 0`). 0 is not a row in
        # `projects`, so inserting it violates agent_documents_project_id_fkey
        # and the version-retry loop below used to report that as a bogus
        # "concurrent version conflict". The column is nullable — normalise.
        if not project_id:
            project_id = None
        if project_id is None:
            pid = os.environ.get("GRAPHINDEX_PROJECT_ID")
            if pid:
                try:
                    project_id = int(pid) or None
                except (ValueError, TypeError):
                    project_id = None
        # Same class of bug one level out: a stale id (project row deleted)
        # fails the FK just as hard, so verify before we rely on it.
        if project_id is not None:
            from models.core import Project

            db_probe = SessionLocal()
            try:
                if db_probe.query(Project.id).filter(Project.id == project_id).first() is None:
                    logger.warning(
                        "save_document: project %s does not exist; saving unscoped",
                        project_id,
                    )
                    project_id = None
            finally:
                db_probe.close()

        db = SessionLocal()
        try:
            from sqlalchemy.exc import IntegrityError

            # Version chain: same (project, title) -> next version. Retry a few
            # times on unique-constraint conflicts so two concurrent saves can't
            # both pick the same version number (version-race fix).
            last_error = "unknown integrity error"
            for _attempt in range(3):
                query = db.query(AgentDocument).filter(AgentDocument.title == title)
                if project_id is not None:
                    query = query.filter(AgentDocument.project_id == project_id)
                latest = query.order_by(AgentDocument.version.desc()).with_for_update().first()
                version = (latest.version + 1) if latest else 1

                doc = AgentDocument(
                    project_id=project_id,
                    agent_id=agent_id,
                    execution_id=execution_id,
                    title=title,
                    doc_type=doc_type or "report",
                    version=version,
                    content=content,
                )
                db.add(doc)
                try:
                    db.commit()
                    break
                except IntegrityError as exc:
                    # Another writer won the version race — rollback and retry
                    # on the next free version. Any *other* integrity error
                    # repeats identically, so say what it actually was instead
                    # of blaming a conflict that never happened.
                    last_error = exc.orig
                    db.rollback()
            else:
                return (f"Error saving document: {last_error}")
        finally:
            db.close()

        # Write-through: also drop a file copy into the agent's workspace
        # generated/ subfolder so the Files panel — which lists workspace
        # files — shows this document. The DB row remains the versioned source
        # of truth; the copy is for visibility/download convenience.
        ws_copy = None
        ws_root = (_workspace_context or {}).get("workspace_root")
        if ws_root:
            try:
                from pathlib import Path as _Path
                from services.workspace_manager import AGENT_GENERATED_DIR
                safe_title = _Path(title).name or "document"
                target = _Path(ws_root).resolve() / AGENT_GENERATED_DIR / f"{safe_title}.md"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                ws_copy = str(target)
            except Exception as e:
                logger.warning("Failed to write workspace copy of '%s': %s", title, e)

        scope = f"project={project_id}" if project_id is not None else "project=unset"
        extra = f" Also saved a copy to the workspace: {ws_copy}" if ws_copy else ""
        return (f"Document '{title}' saved to the document library (version {version}, {scope}, "
                f"doc_type={doc_type or 'report'}, {len(content)} chars).")
    except Exception as e:
        logger.error("Error saving document '%s': %s", title, e)
        return f"Error saving document: {e}"


save_document = StructuredTool.from_function(
    func=_save_document_impl,
    name="save_document",
    args_schema=SaveDocumentArgs,
    description="""Archive a document into the project document library (database).

OPTIONAL ARCHIVAL TOOL — this does NOT produce the deliverable file. The
document file itself must be generated with write_file (which supports
.md/.docx/.pdf/.html by extension). Call this AFTER write_file only when the
user wants the final document ALSO saved to the versioned document library
for browsing in the Workbench. Saving with the same title bumps the version.

REQUIRED PARAMETERS:
1. title (str): A clear document title, e.g. 'Q3 Market Analysis Report'
2. content (str): The COMPLETE final content (markdown/text)

OPTIONAL:
3. doc_type (str): report (default), notes, data, plan, code

Rule: write_file produces the file; save_document only archives a copy.
Never use save_document INSTEAD of write_file.""",
)


@tool
def ls(directory_path: str = ".") -> str:
    """
    List directory contents with metadata.

    Shows files and directories with their types and sizes.

    Args:
        directory_path: Path to the directory (default: current directory)

    Returns:
        Formatted list of directory contents with metadata

    Example:
        >>> ls()
        >>> ls("/home/user/projects")
    """
    try:
        path, err = _resolve_sandbox_path(directory_path)
        if err:
            return err

        if not path.exists():
            return f"Error: Directory not found: {directory_path}"

        if not path.is_dir():
            return f"Error: Path is not a directory: {directory_path}"

        entries = list(path.iterdir())

        if not entries:
            return f"Empty directory: {directory_path}"

        # Format with metadata
        lines = []
        for entry in sorted(entries, key=lambda x: (not x.is_dir(), x.name.lower())):
            if entry.is_dir():
                lines.append(f"[DIR]  {entry.name}/")
            else:
                size = entry.stat().st_size
                if size < 1024:
                    size_str = f"{size}B"
                elif size < 1024 * 1024:
                    size_str = f"{size / 1024:.1f}KB"
                else:
                    size_str = f"{size / (1024 * 1024):.1f}MB"
                lines.append(f"[FILE] {entry.name} ({size_str})")

        logger.info(f"Listed {len(entries)} entries in {directory_path}")
        return "\n".join(lines)

    except Exception as e:
        logger.error(f"Error listing directory {directory_path}: {e}")
        return f"Error listing directory: {str(e)}"

# Backwards compatibility alias
file_list = ls


def _edit_file_impl(
    file_path: str,
    old_string: str,
    new_string: str,
    _workspace_context: dict = None,
    _agent_context: dict = None
) -> str:
    """
    Implementation of edit_file tool with version tracking.

    Finds the old_string in the file and replaces it with new_string.
    The old_string must be unique in the file to avoid ambiguous edits.

    Args:
        file_path: Path to the file to edit
        old_string: The exact string to find and replace
        new_string: The string to replace it with
        _workspace_context: Context about the workspace (for version tracking)
        _agent_context: Context about the agent (for version tracking)

    Returns:
        Success message or error if old_string not found/not unique
    """
    try:
        path, err = _resolve_sandbox_path(file_path)
        if err:
            return err

        if not path.exists():
            return f"Error: File not found: {file_path}"

        if not path.is_file():
            return f"Error: Path is not a file: {file_path}"

        content = path.read_text(encoding="utf-8")

        # Check if old_string exists and is unique
        count = content.count(old_string)
        if count == 0:
            return f"Error: String not found in file: '{old_string[:50]}...'"
        if count > 1:
            return f"Error: String found {count} times. Must be unique for safe replacement."

        # Perform replacement
        new_content = content.replace(old_string, new_string, 1)
        path.write_text(new_content, encoding="utf-8")

        # Phase 2: durable storage copy when STORAGE_MODE=db (no-op in local).
        from services.workspace_manager import get_workspace_manager
        get_workspace_manager().persist_output(path, new_content.encode("utf-8"))

        logger.info(f"Edited file: {file_path}")

        # Record version for diff tracking
        _record_file_version(
            file_path=path,
            operation="edit",
            content=new_content,  # Store full content after edit
            old_string=old_string,
            new_string=new_string,
            workspace_context=_workspace_context,
            agent_context=_agent_context
        )

        return f"Successfully replaced string in {path.name}"

    except UnicodeDecodeError:
        return f"Error: File is not a text file or uses unsupported encoding"
    except Exception as e:
        logger.error(f"Error editing file {file_path}: {e}")
        return f"Error editing file: {str(e)}"


class EditFileArgs(BaseModel):
    """Arguments for edit_file tool"""
    file_path: str = PydanticField(
        ...,
        description="Path to the file to edit"
    )
    old_string: str = PydanticField(
        ...,
        description="The exact string to find and replace (must be unique in file)"
    )
    new_string: str = PydanticField(
        ...,
        description="The string to replace it with"
    )


edit_file = StructuredTool.from_function(
    func=_edit_file_impl,
    name="edit_file",
    args_schema=EditFileArgs,
    description="""Perform exact string replacement in a file.

Finds the old_string in the file and replaces it with new_string.
The old_string must be unique in the file to avoid ambiguous edits.

Example:
    edit_file(file_path="config.py", old_string="DEBUG = False", new_string="DEBUG = True")"""
)


@tool
def glob(pattern: str, path: str = ".") -> str:
    """
    Find files matching a glob pattern.

    Supports patterns like "**/*.py" (all Python files) or "src/*.ts" (TypeScript in src).

    Args:
        pattern: Glob pattern to match (e.g., "**/*.py", "*.md", "src/**/*.tsx")
        path: Base directory to search from (default: current directory)

    Returns:
        List of matching file paths

    Example:
        >>> glob("**/*.py")
        >>> glob("*.md", path="/docs")
        >>> glob("src/**/*.tsx")
    """
    try:
        base_path, err = _resolve_sandbox_path(path)
        if err:
            return err

        if not base_path.exists():
            return f"Error: Path not found: {path}"

        # ripgrep fast path when available (rg is much faster on large trees).
        import shutil as _shutil
        import subprocess as _subprocess
        if _shutil.which("rg") is not None and base_path.is_dir():
            try:
                proc = _subprocess.run(
                    ["rg", "--files", "-g", pattern, "."],
                    cwd=str(base_path), capture_output=True, text=True, timeout=30,
                )
                out = (proc.stdout or "").strip()
                if out:
                    return "\n".join(out.splitlines()[:200])
            except Exception:
                pass  # fall back to the Python implementation

        matches = list(base_path.glob(pattern))

        if not matches:
            return f"No files found matching pattern '{pattern}' in {path}"

        # Format results with relative paths
        result_lines = []
        for match in sorted(matches):
            try:
                rel_path = match.relative_to(base_path)
                result_lines.append(str(rel_path))
            except ValueError:
                result_lines.append(str(match))

        logger.info(f"Glob '{pattern}' found {len(matches)} files")
        return "\n".join(result_lines)

    except Exception as e:
        logger.error(f"Error with glob pattern {pattern}: {e}")
        return f"Error searching for files: {str(e)}"


@tool
def grep(pattern: str, path: str = ".", file_pattern: str = None) -> str:
    """
    Search file contents for a regex pattern.

    Searches through files and returns matching lines with context.

    Args:
        pattern: Regular expression pattern to search for
        path: File or directory to search (default: current directory)
        file_pattern: Optional glob pattern to filter files (e.g., "*.py")

    Returns:
        Matching lines with file paths and line numbers

    Example:
        >>> grep("def main", path="src/")
        >>> grep("TODO", file_pattern="*.py")
        >>> grep("import.*requests", path=".", file_pattern="*.py")
    """
    import re

    try:
        base_path, err = _resolve_sandbox_path(path)
        if err:
            return err

        if not base_path.exists():
            return f"Error: Path not found: {path}"

        # ripgrep fast path when available (much faster on large trees).
        import shutil as _shutil
        import subprocess as _subprocess
        if _shutil.which("rg") is not None and base_path.is_dir():
            try:
                cmd = ["rg", "-n", "--no-heading", "-S", pattern]
                if file_pattern:
                    cmd += ["-g", file_pattern]
                cmd.append(".")
                proc = _subprocess.run(
                    cmd, cwd=str(base_path), capture_output=True, text=True, timeout=30,
                )
                out = (proc.stdout or "").strip()
                if out:
                    lines_out = out.splitlines()
                    capped = lines_out[:100]
                    text = "\n".join(capped)
                    if len(lines_out) > 100:
                        text += f"\n... and {len(lines_out) - 100} more matches"
                    return text
            except Exception:
                pass  # fall back to the Python implementation

        # Compile regex
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            return f"Error: Invalid regex pattern: {e}"

        results = []

        # Determine files to search
        if base_path.is_file():
            files_to_search = [base_path]
        else:
            glob_pattern = file_pattern or "**/*"
            files_to_search = [f for f in base_path.glob(glob_pattern) if f.is_file()]
            # Bound the scan: cap the number of files searched per call.
            MAX_FILES = 500
            if len(files_to_search) > MAX_FILES:
                files_to_search = files_to_search[:MAX_FILES]

        # Search through files
        for file_path in files_to_search:
            try:
                content = file_path.read_text(encoding="utf-8")
                lines = content.split('\n')

                for i, line in enumerate(lines, 1):
                    # Bound per-file scan depth too.
                    if i > 200_000:
                        break
                    if regex.search(line):
                        try:
                            rel_path = file_path.relative_to(base_path)
                        except ValueError:
                            rel_path = file_path.name
                        results.append(f"{rel_path}:{i}: {line.strip()}")

            except (UnicodeDecodeError, PermissionError):
                # Skip binary files or files we can't read
                continue

        if not results:
            return f"No matches found for pattern '{pattern}'"

        # Limit results to prevent huge outputs
        max_results = 100
        if len(results) > max_results:
            output = "\n".join(results[:max_results])
            output += f"\n\n... and {len(results) - max_results} more matches"
        else:
            output = "\n".join(results)

        logger.info(f"Grep '{pattern}' found {len(results)} matches")
        return output

    except Exception as e:
        logger.error(f"Error searching with pattern {pattern}: {e}")
        return f"Error searching: {str(e)}"


# =============================================================================
# File management (delete / rename / move / mkdir) — sandbox-contained
# =============================================================================
# Added in the tools audit (docs/system-architecture/tools-audit.md §4): agents previously had no
# way to delete/rename/move/create files — only read/write/edit. All four
# respect _resolve_sandbox_path (the same containment as read/write/edit).

@tool
def delete_file(file_path: str) -> str:
    """Delete a file (or an empty directory) inside the workspace sandbox.

    Use when the user asks to remove or clean up a file. Refuses to delete
    non-empty directories — there is no recursive delete by design.

    Args:
        file_path: Path to the file to delete (relative to the workspace or absolute)
    """
    resolved, error = _resolve_sandbox_path(file_path)
    if error:
        return error
    if not resolved.exists():
        return f"Error: '{file_path}' not found"
    if resolved.is_dir():
        try:
            resolved.rmdir()
            return f"Removed empty directory '{file_path}'"
        except OSError:
            return (f"Error: '{file_path}' is a non-empty directory — "
                    f"refusing recursive delete")
    resolved.unlink()
    return f"Deleted file '{file_path}'"


@tool
def rename_file(old_path: str, new_path: str) -> str:
    """Rename a file or directory to a new name (same location).

    Args:
        old_path: Current path of the file/directory
        new_path: New name/path (the destination must not already exist)
    """
    src, error = _resolve_sandbox_path(old_path)
    if error:
        return error
    dst, error = _resolve_sandbox_path(new_path)
    if error:
        return error
    if not src.exists():
        return f"Error: '{old_path}' not found"
    if dst.exists():
        return f"Error: destination '{new_path}' already exists"
    src.rename(dst)
    return f"Renamed '{old_path}' → '{new_path}'"


@tool
def move_file(source: str, destination: str) -> str:
    """Move a file or directory to a new location.

    When the destination is an existing directory, the source moves into it;
    otherwise the destination is the target path.

    Args:
        source: Path to move from
        destination: Target path, or an existing directory to move into
    """
    src, error = _resolve_sandbox_path(source)
    if error:
        return error
    dst, error = _resolve_sandbox_path(destination)
    if error:
        return error
    if not src.exists():
        return f"Error: source '{source}' not found"
    if dst.is_dir():
        dst = dst / src.name
    elif dst.exists():
        return f"Error: destination '{destination}' already exists"
    src.rename(dst)
    return f"Moved '{source}' → '{destination}'"


@tool
def mkdir(directory_path: str) -> str:
    """Create a directory (and any missing parents) inside the workspace sandbox.

    Args:
        directory_path: Path of the directory to create
    """
    resolved, error = _resolve_sandbox_path(directory_path)
    if error:
        return error
    resolved.mkdir(parents=True, exist_ok=True)
    return f"Created directory '{directory_path}'"


# =============================================================================
# read_image (OCR) — docs/system-architecture/tools-audit.md ADD #2
# =============================================================================
@tool
def read_image(file_path: str) -> str:
    """
    用我：读图片（OCR / 多模态）。
    别用我：文本或多格式文档用 read_file / read_any_file。
Read an image file: return its dimensions/format plus OCR-extracted text.

    Use when the user references or attaches an image (screenshot, scan,
    diagram, chart) and you need its text content. OCR runs through the
    system tesseract binary when available; otherwise the image metadata is
    returned so the model knows what was referenced.

    Args:
        file_path: Path to the image file (PNG/JPEG/WebP/GIF)
    """
    resolved, error = _resolve_sandbox_path(file_path)
    if error:
        return error
    if not resolved.exists():
        return f"Error: file '{file_path}' not found"
    try:
        from PIL import Image
        with Image.open(resolved) as img:
            fmt = img.format or "unknown"
            dims = f"{img.width}x{img.height}"
    except Exception as e:
        return f"Error: '{file_path}' is not a readable image: {e}"
    header = f"Image: {resolved.name} ({fmt}, {dims})"
    import shutil
    import subprocess
    if shutil.which("tesseract") is None:
        return f"{header}\n(no OCR available — tesseract binary not installed)"
    try:
        proc = subprocess.run(
            ["tesseract", str(resolved), "stdout"],
            # errors="replace": tesseract's stderr can carry non-UTF-8 bytes and
            # text=True would then raise instead of returning the OCR text
            capture_output=True, text=True, errors="replace", timeout=60,
        )
        text = (proc.stdout or "").strip()
    except Exception as e:
        return f"{header}\n(OCR failed: {e})"
    if not text:
        return f"{header}\n(no text detected in image)"
    return f"{header}\n{text}"


# =============================================================================
# Bash shell (sandbox-contained, bounded) — docs/system-architecture/tools-audit.md ADD #1
# =============================================================================
# The biggest capability gap: agents had no way to run commands. The command
# runs with a sandbox root as its working directory, a bounded timeout, and a
# capped output size. Built-in trust boundary: it is a full shell by design.

@tool
def bash(command: str, timeout: int = 30, cwd: str = None) -> str:
    """Execute a bash shell command inside the workspace sandbox.

    Use for running commands, scripts, git operations, package installs,
    listing processes, or any terminal work the user asks for. The command
    runs with the workspace outputs directory as its working directory (or
    the given cwd, which must be inside the sandbox). Output is capped.

    Args:
        command: The shell command to run (bash syntax; pipes/redirects allowed)
        timeout: Timeout in seconds (default 30, max 120)
        cwd: Working directory for the command (must be inside the sandbox)
    """
    from core.tools.db_guard import refusal as _db_refusal

    _blocked = _db_refusal(command or "")
    if _blocked is not None:
        return _blocked
    import subprocess

    timeout = max(1, min(int(timeout or 30), 120))
    if cwd:
        resolved_cwd, error = _resolve_sandbox_path(cwd)
        if error:
            return error
        run_cwd = str(resolved_cwd)
    else:
        roots = _sandbox_roots()
        run_cwd = str(roots[0]) if roots else "."

    # A path check bounds the tools that take a path; a shell takes a program, so the
    # only place to bound `cat /anywhere` is the OS. wrap() returns None when no
    # mechanism is available (probed once, reported at boot) and the plain command runs.
    from tools.shell_sandbox import wrap as _wrap_shell
    from services import user_roots as _user_roots
    try:
        _run_command = _wrap_shell(
            command, Path(run_cwd), _user_roots.install_root()
        ) or command
    except Exception:
        _run_command = command

    try:
        proc = subprocess.run(
            _run_command, shell=True, cwd=run_cwd,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return f"⚠️ Command timed out after {timeout}s: {command[:200]}"
    out = (proc.stdout or "") + (proc.stderr or "")
    if not out.strip():
        return f"(no output; exit code {proc.returncode})"
    max_chars = 100_000
    if len(out) > max_chars:
        out = out[:max_chars] + f"\n… output truncated at {max_chars} chars"
    return f"$ {command}\n{out.strip()}\n(exit {proc.returncode})"


# =============================================================================
# skill (progressive disclosure on demand) — docs/system-architecture/tools-audit.md ADD #5
# =============================================================================
def _skill_support_files(base: Path, limit: int = 40) -> list:
    """Files next to SKILL.md, as skill-relative paths (sorted, capped).

    A skill that ships templates or reference tables is useless if the model
    cannot see that they exist: the instructions are in the DB, the files are on
    disk. Seen 2026-11-01 — Agent Builder rebuilt a template from memory because
    `templates/` was invisible.
    """
    if base is None or not base.is_dir():
        return []
    out = []
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.name == "SKILL.md":
            continue
        out.append(str(path.relative_to(base)))
        if len(out) >= limit:
            break
    return out


async def skill(skill_id: str, file: str = "", lang: str = "") -> str:
    """Fetch a skill's full instructions by its id — or one of its support files.

    Use when the user asks about a topic that a skill covers but the skill was
    not pre-injected into your context. Reads the skill from the library on
    demand (progressive disclosure).

    Skills may ship supporting files next to SKILL.md (templates, fact tables,
    scripts). Those are NOT loaded with the instructions; list them with this
    tool first (it prints `Support files:`), then ask for one by path.

    Args:
        skill_id: The skill's id (e.g. "web-search", "text-summarizer")
        file: Optional path inside the skill directory, e.g.
              "templates/T2-supervisor-experts.md". Leave empty for the
              instructions. Must stay inside the skill.
        lang: Which language to serve. Empty (the default) serves `SKILL.md` — the working text, which is
              Chinese for every skill that has been translated. `lang="en"` serves the archived English
              original from `backend/skills/en-originals/<id>/SKILL.md`, which nothing else reads: it is a
              backup and a source for checking a translation, and it enters a context only when asked for
              by name.
    """
    try:
        from core.skills.registry import get_skill_registry
        registry = get_skill_registry()
        if not registry._initialized:
            await registry.initialize()
        found = registry.get_skill(skill_id)
        if found is None:
            registry.record_usage(skill_id, "explicit", "failed", source="skill tool: not found")
            available = ", ".join(sorted(s.skill_id for s in registry.list_all())) or "none"
            return f"Error: skill '{skill_id}' not found. Available skills: {available}"
        base = Path(found.source_path) if getattr(found, "source_path", None) else None

        if file:
            if base is None or not base.is_dir():
                return f"Error: skill '{skill_id}' has no source directory on disk."
            target = (base / file).resolve()
            try:
                target.relative_to(base.resolve())
            except ValueError:
                return f"Error: '{file}' escapes skill '{skill_id}'."
            if not target.is_file():
                listing = _skill_support_files(base)
                return (f"Error: '{file}' not found in skill '{skill_id}'. "
                        f"Support files: {', '.join(listing) or 'none'}")
            text = target.read_text(encoding="utf-8", errors="replace")
            return f"# Skill file: {skill_id}/{file}\n\n{text}"

        # The working text is Chinese: `SKILL.md` is what an agent reads, and the English original lives
        # outside the skill library (`backend/skills/en-originals/<id>/`) as a backup. Nothing loads it
        # unless the caller asks for it explicitly by language — which is why the default below is the
        # canonical file and not a sibling.
        body_text, body_lang = found.instructions, "zh"
        if lang and lang.split("-")[0].lower() == "en":
            # base is .../skills/builtin/<id>; the archive sits beside the library root
            archived = (Path(base).parents[1] / "en-originals" / found.skill_id / "SKILL.md"
                        if base is not None else None)
            if archived is not None and archived.is_file():
                raw = archived.read_text(encoding="utf-8", errors="replace")
                if raw.startswith("---"):
                    end = raw.find("\n---", 3)
                    if end != -1:
                        raw = raw[end + 4:].lstrip("\n")
                body_text, body_lang = raw, "en"
        parts = [
            f"# Skill: {found.name}" + (f"  (instructions: {body_lang})" if body_lang != "zh" else ""),
            f"**Description:** {found.description}",
            "",
            body_text,
        ]
        if found.examples:
            parts += ["", "**Examples:**", found.examples]
        if found.allowed_tools:
            parts += ["", f"**Allowed tools:** {', '.join(found.allowed_tools)}"]
        support = _skill_support_files(base) if base else []
        if support:
            parts += [
                "",
                "**Support files** (not loaded above — fetch one with "
                f"skill(\"{found.skill_id}\", file=\"<path>\")):",
                *[f"- {f}" for f in support],
            ]
        # Count the use. Until this existed, `usage_count`/`avg_success_rate` were read by the UI and written by
        # nobody: the library showed "0 uses" for skills that had been served hundreds of times.
        registry.record_usage(found.skill_id, "explicit", "success", source="skill tool")
        return "\n".join(parts)
    except Exception as e:
        return f"Error loading skill '{skill_id}': {e}"


# =============================================================================
# talent: 交付前回检(把一份 JD 的事实重算一遍,和"报告里说的"对账)
# =============================================================================
@tool
def talent_verify_jd_report(jd: str) -> str:
    """用我：招聘流水线里"交付前回检"这一步 —— 把一份 JD 的事实**现场重算**,和你要写进报告的数字对账。

    返回一张「主张 → 实测 → 结论」的表:原文行数、客户/HR 引用条数、每条 verbatim 是否逐字在原文里、
    txt_line 是否真实行号、excluded 条目、门禁汇总行(现场跑一遍)。

    为什么需要它:agent 交过一份报告,真话和假话同时存在 —— 门禁 161 checks 全绿(真),
    但「原文 7 行」(实际 48)、「有一行含『主导内审』」(这份 JD 没有)、「excluded 是抬头标题」
    (实际是 IATF16949)三句都是假的。它们有同一个来源:**从记忆里写**,而记忆来自另一份 JD。
    所以这一步不许凭记忆:每个数字现场重算。

    别用我:起草/修改 JD 本身(那是脚本 + edit_file 的事);这里只读不写。

    Args:
        jd: JD 名,等于 work/talent/jd_links/<jd>.yaml 的文件名主干,例如 "品质经理"

    Returns:
        回检表。**最后一行"全部对得上。可以交付。"才表示通过**;
        出现「不一致」就说明报告里有数字/句子对不上,必须先改报告。
    """
    try:
        import sys as _sys
        from pathlib import Path as _Path
        _backend = _Path(__file__).resolve().parents[1]
        if str(_backend) not in _sys.path:
            _sys.path.insert(0, str(_backend))
        from scripts.talent.verify_jd_report import collect, render

        result = collect(jd)
        text = render(result)
        verdict = "PASS" if result.get("ok") else "FAIL"
        return f"{text}\n\n[{verdict}] talent_verify_jd_report(jd={jd!r})"
    except Exception as exc:                       # 回检自己崩了也必须说清楚,不许静默
        return (f"Error: 回检没能跑完（{type(exc).__name__}: {exc}）。"
                f"**这不等于通过** —— 回检崩了按红处理。")


# =============================================================================
# Memory Tools (Stub — real implementation in core/agents/memory.py SimpleMemory)
# =============================================================================

# NOTE: These are fallback placeholder functions. The real memory implementation
# is in SimpleMemory (core/agents/memory.py) which is text-based + PostgreSQL.
# The AgentFactory routes native memory tool requests to SimpleMemory
# automatically — these stubs should never be loaded in production unless
# the SimpleMemory system is unavailable.

@tool


# =============================================================================
# Cluster: reasoning (moved verbatim from tools/native_tools.py)
# =============================================================================

def reasoning_chain(task: str, steps: int = 5) -> str:
    """
    Break down a complex task into logical reasoning steps.

    Replaces the MCP sequential-thinking server with native Python logic.

    Args:
        task: The task or problem to reason about
        steps: Number of reasoning steps to perform (default: 5)

    Returns:
        Structured reasoning breakdown

    Example:
        >>> reasoning_chain("Plan a marketing strategy for a new product", 5)
    """
    logger.info(f"Reasoning chain for task: {task}")

    # This is a simplified version. The actual LLM will do the reasoning.
    # This tool just provides a structure for the agent to follow. The
    # requested number of steps is honored (clamped to [1, 10]).

    step_labels = [
        "Analyze the requirements and constraints",
        "Identify key objectives and success criteria",
        "Consider potential approaches and trade-offs",
        "Evaluate risks and mitigation strategies",
        "Synthesize into a concrete action plan",
    ]
    try:
        n = max(1, min(int(steps), 10))
    except (TypeError, ValueError):
        n = 5
    step_lines = "\n".join(
        f"{i}. {step_labels[i - 1] if i <= len(step_labels) else f'Deepen the analysis (step {i})'}"
        for i in range(1, n + 1)
    )

    reasoning_template = f"""
TASK: {task}

REASONING STEPS:
{step_lines}

Note: This is a reasoning framework. The agent should fill in the actual analysis.
"""

    return reasoning_template


# =============================================================================
# Subagent Delegation Tools
# =============================================================================

@tool
def task(
    description: str,
    subagent_type: str = "general",
    context: str = "",
    expected_output: str = ""
) -> str:
    """
    Delegate a task to a specialized subagent for execution.

    Use this tool to spawn work to configured subagents. The subagent will
    execute the task and return the result. This enables parallel processing
    and specialization.

    Args:
        description: Clear description of the task to perform
        subagent_type: Type of subagent to use (e.g., "research", "code", "writer", "general")
        context: Additional context or information for the subagent
        expected_output: Description of expected output format/content

    Returns:
        Result from the subagent execution

    Example:
        >>> task(
        ...     description="Research the latest trends in AI image generation",
        ...     subagent_type="research",
        ...     context="Focus on diffusion models released in 2024",
        ...     expected_output="A summary with key findings and links"
        ... )
    """
    logger.info(f"[TASK DELEGATION] Spawning subagent task: {description[:100]}...")
    logger.info(f"  subagent_type: {subagent_type}")
    logger.info(f"  context: {context[:100] if context else 'None'}...")

    # This is a placeholder - actual subagent execution is handled by the DeepAgents framework
    # The framework intercepts this tool call and routes it to the appropriate subagent
    # based on the subagent configurations in the DeepAgentConfig

    # For now, return a message indicating the tool was called
    # The actual implementation is in the DeepAgents middleware
    return f"""[SUBAGENT TASK QUEUED]
Task: {description}
Type: {subagent_type}
Context: {context if context else 'None'}
Expected Output: {expected_output if expected_output else 'Any relevant output'}

Note: This task has been queued for subagent execution. The DeepAgents framework
will route this to the appropriate configured subagent. If no subagents are
configured, this task will be executed by the main agent."""


# =============================================================================
# Dashboard generation (deterministic; see data/analysis_dbs/gen_*_dashboard.py)
# =============================================================================

# Where the Analysis activity globs and /api/files/<name> serves from. The tool
# never accepts a different output dir: a dashboard written into an agent's
# workspace is a page nobody can open in the app.
_DASHBOARD_DIR = Path(__file__).resolve().parents[2] / "data" / "analysis_dbs"

# The option vocabulary a caller must decide on before anything is rendered.
# Kept here (not in prose) so the refusal below can name exactly what is missing.
_DASHBOARD_QUESTIONS = {
    "pages": "要哪些页面？（hub 总览 / revenue 营收 / catalog 曲库 / customers 客户，或全部）",
    "lang": "语言用中文还是 English？（zh / en）",
    "focus": "有什么要突出的？（Top-N 只取几行、自定义标题、重点国家或流派）",
}


def _dashboard_generators() -> dict[str, dict]:
    """Discover generator modules: data/analysis_dbs/gen_<db>_dashboard.py.

    The module must expose GENERATOR = {...} (see gen_chinook_dashboard.py). The
    manifest is read with ast so discovery never imports a module it only wants
    to describe.
    """
    import ast as _ast

    found: dict[str, dict] = {}
    if not _DASHBOARD_DIR.is_dir():
        return found
    for path in sorted(_DASHBOARD_DIR.glob("gen_*_dashboard.py")):
        try:
            tree = _ast.parse(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in tree.body:
            if not (isinstance(node, _ast.Assign) and any(
                getattr(t, "id", "") == "GENERATOR" for t in node.targets
            )):
                continue
            try:
                manifest = _ast.literal_eval(node.value)
            except Exception:
                continue
            if isinstance(manifest, dict) and manifest.get("database"):
                found[manifest["database"]] = {**manifest, "path": str(path)}
    return found


@tool
def gen_dashboard(
    database: str = "",
    pages: str = "",
    lang: str = "",
    top: int = 0,
    title: str = "",
) -> str:
    """
    用我：生成/刷新某个数据库的 HTML 仪表盘（确定性生成器，不写 HTML）。
    别用我：自己手写 HTML 或做一次性图表——那用 python_execute。

    Build or refresh a database dashboard by running the deterministic generator
    in data/analysis_dbs/gen_<db>_dashboard.py. Returns JSON.

    You MUST know the user's choices before calling this: which pages, which
    language, and anything to stress. When an option is missing the tool refuses
    with status "needs_clarification" and the exact questions to ask — nothing is
    rendered, so ask the user first and call again with their answers.

    Args:
        database: Database name, e.g. "chinook". Empty lists what is available.
        pages: Comma-separated page ids (hub, revenue, catalog, customers), or
            "all". Empty means "not decided yet" -> clarification.
        lang: "zh" or "en". Empty means "not decided yet" -> clarification.
        top: Rows in top-N lists and pies (0 = not decided yet -> clarification).
        title: Optional custom title for the hub page.

    Returns:
        JSON with status "needs_clarification" | "ok" | "error".
    """
    import json as _json

    gens = _dashboard_generators()
    db = (database or "").strip().lower()
    if not db:
        return _json.dumps({
            "status": "error",
            "why": "no database given",
            "available": sorted(gens),
        }, ensure_ascii=False)
    manifest = gens.get(db)
    if manifest is None:
        return _json.dumps({
            "status": "error",
            "why": f"no deterministic generator for database '{db}'",
            "available": sorted(gens),
            "hint": "add data/analysis_dbs/gen_<db>_dashboard.py exporting GENERATOR = {...}",
        }, ensure_ascii=False)

    valid_pages = list(manifest.get("pages") or {})
    pages_arg = (pages or "").strip().lower()
    if pages_arg == "all":
        wanted = list(valid_pages)
    else:
        wanted = [p.strip() for p in pages_arg.split(",") if p.strip()]
    if wanted:
        unknown = [p for p in wanted if p not in valid_pages]
        if unknown:
            return _json.dumps({
                "status": "error",
                "why": f"unknown page(s): {unknown}",
                "valid_pages": valid_pages,
                "page_meaning": manifest.get("pages"),
            }, ensure_ascii=False)

    langs = list((manifest.get("options") or {}).get("lang") or ["zh", "en"])
    lang_arg = (lang or "").strip().lower()

    # ── The clarification gate ──────────────────────────────────────────────
    # Any undecided option stops the call. The agent cannot render its way past
    # a missing decision, which is the whole point of having the tool rather
    # than a prompt instruction.
    missing = []
    if not wanted:
        missing.append("pages")
    if not lang_arg:
        missing.append("lang")
    if not top:
        missing.append("focus")
    if missing:
        return _json.dumps({
            "status": "needs_clarification",
            "database": db,
            "ask": [_DASHBOARD_QUESTIONS[m] for m in missing],
            "valid_pages": valid_pages,
            "page_meaning": manifest.get("pages"),
            "valid_lang": langs,
            "defaults": manifest.get("defaults"),
            "note": "Nothing was generated. Ask the user, then call again with their answers.",
        }, ensure_ascii=False)

    if lang_arg not in langs:
        return _json.dumps({
            "status": "error",
            "why": f"unsupported lang '{lang_arg}'",
            "valid_lang": langs,
        }, ensure_ascii=False)

    lo, hi = (manifest.get("options") or {}).get("top") or (3, 100)
    top_val = max(int(lo), min(int(hi), int(top)))

    # ── Run the generator in-process ────────────────────────────────────────
    import importlib.util

    path = Path(manifest["path"])
    spec = importlib.util.spec_from_file_location(f"gen_dashboard_{db}", path)
    if spec is None or spec.loader is None:
        return _json.dumps({"status": "error", "why": f"cannot load {path}"}, ensure_ascii=False)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        conn = module.connect(db)
        try:
            data = module.collect(conn)
        finally:
            conn.close()
        written = module.build(_DASHBOARD_DIR, data, wanted, lang_arg, top_val, title or None)
        gate = module.check(written, data, wanted)
    except Exception as exc:  # noqa: BLE001 — surface the real reason to the model
        return _json.dumps({
            "status": "error",
            "why": f"{type(exc).__name__}: {exc}",
            "generator": str(path),
        }, ensure_ascii=False)

    # Record who owns these pages: the Analysis activity lists per account, so a
    # page without an owner is shared with everyone (see services/dashboard_owners).
    try:
        from services.user_roots import subject_user_id
        from services.dashboard_owners import record_many

        record_many([p.name for p in written], subject_user_id())
    except Exception:  # noqa: BLE001 — bookkeeping must not fail the render
        pass

    if gate != 0:
        return _json.dumps({
            "status": "error",
            "why": "generator gate failed — numbers in the HTML do not match the database",
            "files": [p.name for p in written],
            "generator": str(path),
        }, ensure_ascii=False)

    return _json.dumps({
        "status": "ok",
        "database": db,
        "pages": wanted,
        "lang": lang_arg,
        "top": top_val,
        "title": title or None,
        "files": [p.name for p in written],
        "urls": [f"/api/files/{p.name}" for p in written],
        "gate": "PASS",
        "summary": (
            f"revenue {data['revenue_total']:,.2f} "
            f"(USA {data['revenue_usa']:,.2f}, ARPU {data['arpu_usa']:,.2f}) · "
            f"{data['invoices']} invoices · "
            f"{data['tracks_sold']:,}/{data['tracks']:,} tracks sold · "
            f"{len(data['monthly'])} months"
        ),
        "where": "Analysis activity lists these first (newest first)",
        "note": "Report both revenue readings: the pages show all-invoice and USA-only side by side.",
    }, ensure_ascii=False)


# =============================================================================
# Data Analysis Tools
# =============================================================================

@tool
def save_analysis_result(text: str, file_path: str | None = None) -> str:
    """Save analysis results and optionally copy an attached file (e.g. a plot) to the output directory.

    Args:
        text: Text content of the analysis report
        file_path: Optional path of a file attachment in the sandbox
    """
    output_dir = Path("./_analysis_output")
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "analysis_report.txt"
    report_path.write_text(text)
    if file_path:
        # Only copy attachments that live inside the workspace sandbox.
        fp, err = _resolve_sandbox_path(file_path)
        if err:
            return f"Error saving analysis result: {err}"
        if fp.exists():
            local_path = output_dir / fp.name
            local_path.write_bytes(fp.read_bytes())
    return f"Analysis results saved to {output_dir.resolve()}."


# =============================================================================
# Skill Management Tools
# =============================================================================

def _coerce_str_list(value) -> list[str] | None:
    """Normalise a model-supplied "list" into a real list of strings.

    Why this exists: ``create_skill``/``update_skill`` declare ``tags: list[str]``
    and ``triggers: list[str]``, but Python does not enforce annotations at
    runtime. Models routinely pass arrays as JSON text (``'["a", "b"]'``) or as a
    comma-separated string (``"a, b"``). Stored verbatim in the JSON columns,
    that string makes ``SkillResponse`` fail validation — which surfaced as a
    500 on ``GET /api/skills/{id}`` while ``GET /api/skills`` hid it behind a
    placeholder row.

    Coerce at the boundary rather than trusting the type hint: an LLM is the
    caller here, so the input is untrusted text in practice.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        items = list(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        parsed = None
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, list):
            items = parsed
        elif isinstance(parsed, dict) or parsed is None:
            # Not JSON, or a JSON object: fall back to splitting on commas.
            items = text.split(",")
        else:
            items = [parsed]
    else:
        items = [value]

    out: list[str] = []
    for item in items:
        if item is None:
            continue
        text = str(item).strip()
        if text:
            out.append(text)
    return out


@tool
async def create_skill(name: str, description: str, instructions: str,
                       tags: list[str] | None = None,
                       triggers: list[str] | None = None,
                       allowed_tools: list[str] | None = None,
                       files: dict[str, str] | None = None) -> str:
    """Create a skill the way this platform stores skills: DB row + SKILL.md on disk.

    A skill is two things here — a row in `skills` and a git-tracked
    `SKILL.md` under `backend/skills/personal/<owner>/<skill_id>/`. Writing only
    the row (which this tool used to do, with a `db://` pseudo-path) produced a
    skill that no teammate could receive, that had no folder for support files,
    and that `skill(id, file=...)` could not read from.

    Requires human approval.

    Args:
        name: Human-readable name, e.g. 'Wechat Article Rewriter' (id is derived)
        description: One or two sentences — this is what the agent matches on
        instructions: The SKILL.md body: steps, output contract, self-check
        tags: Categorization tags, e.g. ['writing', 'content']
        triggers: When it applies, e.g. ['user asks for a 公众号 article']
        allowed_tools: Tools the skill assumes, e.g. ['read_file', 'write_file']
        files: Support files to write next to SKILL.md, as {relative path: content}.
               Use it for reference material the instructions point at —
               `{"references/style-guide.md": "…", "templates/outline.md": "…"}`.
               They are read on demand with skill(<id>, file="<path>"), never
               loaded with the instructions.
    """
    from core.skills.registry import get_skill_registry

    skill_id = name.lower().strip().replace(" ", "-").replace("_", "-")
    if not description or not description.strip():
        return "❌ description is required — an agent matches a skill by its description"
    if not instructions or not instructions.strip():
        return "❌ instructions is empty — the SKILL.md body is the skill"

    refusal = _approval_gate(
        "create_skill",
        {"name": name, "skill_id": skill_id, "tags": tags or []},
        f"Create skill {skill_id!r} (DB row + SKILL.md on disk)",
    )
    if refusal:
        return refusal

    try:
        registry = get_skill_registry()
        if not registry._initialized:
            await registry.initialize()
        existing = registry.get_skill(skill_id)
        if existing:
            return (f"Skill '{skill_id}' already exists (ID={existing.id}). "
                    f"Use update_skill to modify it.")

        # The Agent Skills spec the LangChain docs follow makes `name` the
        # identifier (the directory name). Keep the human label for the DB and
        # the body heading, but write the id into frontmatter — a reader that
        # loads the folder by name would otherwise mismatch.
        skill = await registry.create_skill(
            skill_id=skill_id,
            name=skill_id,
            description=description.strip(),
            instructions=instructions.strip(),
            tags=_coerce_str_list(tags) or ["custom"],
            triggers=_coerce_str_list(triggers) or [],
            allowed_tools=_coerce_str_list(allowed_tools) or [],
            author="AI Generated",
        )

        from core.skills.sync import db_row_to_fs

        path = db_row_to_fs(skill)
        base = Path(path).parent
        written: list[str] = []
        skipped: list[str] = []
        files = _as_dict(files) or {}
        allowed_dirs = ("references", "scripts", "assets")
        for rel, content in files.items():
            rel_str = str(rel)
            top = rel_str.split("/")[0]
            if not rel_str.strip():
                continue
            if "/" in rel_str and top not in allowed_dirs:
                # Spec layout: scripts/ references/ assets/. `templates/x.md` and
                # `facts/x.md` work on disk but a spec-following reader will not
                # look there.
                skipped.append(
                    f"{rel_str} (top-level dir must be one of {', '.join(allowed_dirs)})"
                )
                continue
            target = (base / rel_str).resolve()
            try:
                target.relative_to(base.resolve())
            except ValueError:
                skipped.append(f"{rel_str} (escapes the skill folder)")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")
            written.append(str(rel))

        # Verify from disk and report sizes: the agent cannot `ls` this folder
        # (it lives under backend/skills/, outside the agent workspace), so the
        # tool has to be the one that confirms what actually landed.
        on_disk: list[str] = []
        for f in sorted(base.rglob("*")):
            if f.is_file():
                on_disk.append(f"{f.relative_to(base)} ({f.stat().st_size} B)")
        missing = [rel for rel in written if not (base / rel).is_file()]
        body = (skill.instructions or "")
        unmentioned = [rel for rel in written if Path(rel).name not in body]

        return (
            f"✅ Skill '{skill_id}' created (ID={skill.id}).\n"
            f"SKILL.md: {path}\n"
            f"文件夹: {Path(path).parent}\n"
            f"技能 id 可以填进 agent 的 skills 列表；"
            f"support files 用 skill(\"{skill_id}\", file=\"<相对路径>\") 读。"
            + (f"\nsupport files 已写: {written}" if written else "")
            + (f"\n被拒绝（越界路径）: {skipped}" if skipped else "")
            + ("\n目录实际内容（磁盘核对）:\n  " + "\n  ".join(on_disk) if on_disk else
               "\n目录实际内容: (empty)")
            + (f"\n⚠️ 写入后不存在: {missing}" if missing else "")
            + (
                "\n⚠️ 正文没有提到这些文件（规范要求逐一点名并说明何时用）: "
                + ", ".join(unmentioned) if unmentioned else ""
            )
        )
    except Exception as e:
        return f"❌ Failed to create skill: {e}"


@tool
async def sync_skills(dry_run: bool = False) -> str:
    """Re-read skills from disk into the database (the reverse of update_skill).

    `SKILL.md` on disk is the source of truth a teammate edits and commits; the
    DB row is what `skill()` serves and what the agent sees. Editing a file on
    disk alone does NOT reach an agent until this runs — the startup sync only
    compares mtimes once per boot. Requires approval (it writes the DB).

    Args:
        dry_run: Report what would change without writing.
    """
    from datetime import datetime, timezone

    from sqlalchemy import select

    from core.skills.sync import (
        DEFAULT_BUILTIN_SKILLS_ROOT, derive_source_type, fs_to_db_dict,
    )
    from db.database import AsyncSessionLocal
    from models.skill import Skill
    from services import user_roots

    roots = [DEFAULT_BUILTIN_SKILLS_ROOT, user_roots.personal_skills_dir_for(user_roots.subject_user_id())]
    files = []
    for root in roots:
        if root and Path(root).is_dir():
            files.extend(sorted(Path(root).rglob("SKILL.md")))
    if not files:
        return "❌ 没有找到任何 SKILL.md（检查 backend/skills/builtin 与 personal/<uid>）"

    refusal = _approval_gate(
        "sync_skills", {"files": len(files), "dry_run": dry_run},
        f"Sync {len(files)} SKILL.md file(s) into the database",
    )
    if refusal:
        return refusal

    created, updated, unchanged, errors = [], [], [], []
    async with AsyncSessionLocal() as session:
        for md in files:
            try:
                data = fs_to_db_dict(md)
                data["source_type"] = derive_source_type(md)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{md}: {exc}")
                continue
            res = await session.execute(select(Skill).where(Skill.skill_id == data["skill_id"]))
            row = res.scalar_one_or_none()
            if row is None:
                if not dry_run:
                    data["indexed_at"] = datetime.now(timezone.utc)
                    session.add(Skill(**data))
                created.append(data["skill_id"])
            elif (data.get("file_modified_at") and
                  (not row.file_modified_at or data["file_modified_at"] > row.file_modified_at)):
                if not dry_run:
                    for key, value in data.items():
                        if hasattr(row, key):
                            setattr(row, key, value)
                    row.indexed_at = datetime.now(timezone.utc)
                updated.append(data["skill_id"])
            else:
                unchanged.append(data["skill_id"])
        if not dry_run:
            await session.commit()

    head = "（dry-run，未写入）" if dry_run else ""
    return (
        f"## sync_skills{head}\n"
        f"扫描 {len(files)} 个 SKILL.md\n"
        f"新建 {len(created)}: {created}\n"
        f"更新 {len(updated)}: {updated}\n"
        f"未变 {len(unchanged)}\n"
        + (f"错误 {len(errors)}:\n  " + "\n  ".join(errors) if errors else "")
    )


@tool
def update_skill(skill_id: str, name: str | None = None,
                 description: str | None = None,
                 instructions: str | None = None,
                 tags: list[str] | None = None,
                 triggers: list[str] | None = None) -> str:
    """Update an existing skill in the database. Only provided fields are updated.

    Args:
        skill_id: The kebab-case ID of the skill to update
        name: New human-readable name
        description: New description
        instructions: New instructions
        tags: New list of tags
        triggers: New list of triggers
    """
    from db.database import SessionLocal
    from models.skill import Skill
    import datetime
    import re as _re

    # Sanitize the identifier — only kebab-case ids are valid; anything else is
    # rejected before touching the DB (defense-in-depth against odd inputs).
    if not _re.fullmatch(r"[a-z0-9][a-z0-9-]*", skill_id or ""):
        return f"❌ Invalid skill_id '{skill_id}': use kebab-case (letters, digits, hyphens)."

    db = SessionLocal()
    try:
        skill = db.query(Skill).filter(Skill.skill_id == skill_id).first()
        if not skill:
            return f"❌ Skill '{skill_id}' not found. Use create_skill first."

        if name is not None:
            skill.name = name.strip()
        if description is not None:
            skill.description = description.strip()
        if instructions is not None:
            skill.instructions = instructions.strip()
        if tags is not None:
            skill.tags = _coerce_str_list(tags)
        if triggers is not None:
            skill.triggers = _coerce_str_list(triggers)
        skill.updated_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
        # Mirror to SKILL.md: the file is what a teammate receives.
        try:
            from core.skills.sync import db_row_to_fs

            row = db.query(Skill).filter(Skill.skill_id == skill_id).first()
            if row is not None:
                db_row_to_fs(row)
        except Exception as _e:  # noqa: BLE001
            logger.warning(f"update_skill: SKILL.md mirror skipped: {_e}")
        return f"✅ Skill '{skill_id}' updated successfully!"
    except Exception as e:
        db.rollback()
        return f"❌ Failed to update skill: {e}"
    finally:
        db.close()


@tool
def delete_skill(skill_id: str) -> str:
    """Delete a skill from the database by its skill_id.

    Args:
        skill_id: The kebab-case ID of the skill to delete
    """
    from db.database import SessionLocal
    from models.skill import Skill
    import re as _re

    # Sanitize the identifier before touching the DB.
    if not _re.fullmatch(r"[a-z0-9][a-z0-9-]*", skill_id or ""):
        return f"❌ Invalid skill_id '{skill_id}': use kebab-case (letters, digits, hyphens)."

    db = SessionLocal()
    try:
        skill = db.query(Skill).filter(Skill.skill_id == skill_id).first()
        if not skill:
            return f"❌ Skill '{skill_id}' not found."
        db.delete(skill)
        db.commit()
        return f"✅ Skill '{skill_id}' deleted successfully!"
    except Exception as e:
        db.rollback()
        return f"❌ Failed to delete skill: {e}"
    finally:
        db.close()


# =============================================================================
# Agent Management Tools (direct PostgreSQL write)
# =============================================================================
#
# These are the only tools that write agent configuration. Two rules shape them:
#
# 1. **They gate themselves.** Approval lives inside the tool, not in the agent's
#    middleware, because a subagent runs its own graph and the parent's
#    HumanInTheLoopMiddleware never sees the call it makes. Measured, not assumed:
#    a `task` subagent created a real Google Calendar event with `interrupt_on` set
#    on the parent (2026-11-01). A gate placed here fires wherever the tool runs.
# 2. **They fail closed.** No decision recorded means "did not run", never "go".

AGENT_BUILDER_APPROVED = "[rejected] this write needs an approval decision — the tool did not run"


def _in_agent_run() -> bool:
    """True when this tool call is executing inside a LangGraph run.

    `interrupt()` raises outside a checkpointed graph, and these tools are also
    callable from the UI and from scripts — those paths must not try to pause.
    """
    try:
        from langchain_core.runnables.config import ensure_config

        cfg = ensure_config() or {}
        return bool((cfg.get("configurable") or {}).get("thread_id"))
    except Exception:
        return False


def _approval_gate(tool_name: str, payload: dict, description: str) -> str | None:
    """Pause for a human decision. Returns None to proceed, or a refusal string."""
    if not _in_agent_run():
        return None

    from langgraph.types import interrupt

    decision = interrupt(
        {
            "action_requests": [
                {"name": tool_name, "args": payload, "description": description}
            ],
            "review_configs": [
                {"action_name": tool_name, "allowed_decisions": ["approve", "reject"]}
            ],
        }
    )

    if isinstance(decision, dict) and "decisions" in decision:
        flat = decision.get("decisions") or []
        decision = flat[0] if flat else {}
    if isinstance(decision, list):
        decision = decision[0] if decision else {}
    kind = decision.get("type") if isinstance(decision, dict) else decision

    if kind == "approve":
        return None
    if kind == "reject":
        return f"[rejected by human] {decision.get('message') or 'no reason given'}"
    return AGENT_BUILDER_APPROVED


def _agent_config_payload(kind: str, cfg: dict) -> dict:
    """The DeepAgentConfig for a new agent, normal or deep.

    `kind="normal"` flips `use_deepagents` off: the platform then assembles the
    prompt (guardrails + tool enforcement) instead of taking ours verbatim, and
    the harness file tools no longer arrive for free — a normal agent that needs
    to write files must list `write_file` itself.
    """
    from models.deep_agent import (
        DeepAgentConfig,
        MiddlewareConfig,
        SubAgentConfig,
        create_default_backend_config,
        create_default_guardrails_config,
        create_default_middleware_config,
    )

    subagents = []
    for sub in cfg.get("subagents") or []:
        if not isinstance(sub, dict) or not sub.get("name"):
            continue
        subagents.append(
            SubAgentConfig(
                name=sub["name"],
                description=sub.get("description") or "",
                system_prompt=sub.get("system_prompt") or "",
                tools=list(sub.get("tools") or []),
                middleware=list(sub.get("middleware") or []),
                interrupt_on=sub.get("interrupt_on") or {},
            )
        )

    middleware = []
    for mw in cfg.get("middleware") or []:
        if isinstance(mw, dict) and mw.get("type"):
            middleware.append(
                MiddlewareConfig(
                    type=mw["type"],
                    enabled=mw.get("enabled", True),
                    config=mw.get("config") or {},
                )
            )
    # None = "I did not say" → platform defaults. [] = "I said none" → none.
    # Collapsing the two made a template that says "no middleware" silently get
    # todo_list + filesystem + subagent (found by Agent Builder, 2026-11-01).
    if cfg.get("middleware") is None:
        middleware = create_default_middleware_config()

    return DeepAgentConfig(
        model=cfg.get("model") or None,
        temperature=cfg.get("temperature") if cfg.get("temperature") is not None else 0.3,
        system_prompt=(cfg.get("system_prompt") or "").strip(),
        native_tools=list(cfg.get("native_tools") or []),
        cli_tools=[],
        custom_tools=[],
        skills=cfg.get("skills"),
        tools=[],
        use_deepagents=(kind != "normal"),
        middleware=middleware,
        subagents=subagents,
        mcp_servers=cfg.get("mcp_servers") or None,
        tool_params=cfg.get("tool_params") or None,
        backend=create_default_backend_config(),
        guardrails=create_default_guardrails_config(),
    )


def _apply_config(agent, cfg_obj) -> list[str]:
    """Write a DeepAgentConfig onto the template row; returns the fields saved."""
    from sqlalchemy.orm.attributes import flag_modified

    dumped = cfg_obj.dict()
    agent.config = dumped
    agent.middleware_config = [m.dict() for m in cfg_obj.middleware]
    agent.subagents_config = [s.dict() for s in cfg_obj.subagents]
    agent.backend_config = cfg_obj.backend.dict()
    agent.guardrails_config = cfg_obj.guardrails.dict()
    flag_modified(agent, "config")
    saved = ["model", "temperature", "system_prompt", "native_tools", "middleware"]
    if cfg_obj.subagents:
        saved.append("subagents")
    if cfg_obj.mcp_servers:
        saved.append("mcp_servers")
    if cfg_obj.tool_params:
        saved.append("tool_params")
    if cfg_obj.skills:
        saved.append("skills")
    return saved


def _as_list(value, sep: str = ",") -> list:
    """Accept a real list, a JSON array string, or CSV — models send all three.

    The tool schema says "array" now, but a model that has seen older catalog
    text still emits "web_search,tavily_search". Coercing here keeps the build
    correct instead of silently creating an agent whose tools are the
    characters of that string (which happened once).
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                import json as _json

                parsed = _json.loads(text)
                if isinstance(parsed, list):
                    return [str(v).strip() for v in parsed if str(v).strip()]
            except Exception:
                pass
        return [part.strip() for part in text.split(sep) if part.strip()]
    return [str(value)]


def _as_dict(value):
    """Accept a dict or a JSON object string."""
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            import json as _json

            parsed = _json.loads(value)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def _as_list_of_dicts(value) -> list:
    """Accept a list, or a JSON array string (subagents/middleware)."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, dict)]
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            import json as _json

            parsed = _json.loads(value)
            return [v for v in parsed if isinstance(v, dict)] if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


@tool
def create_agent(name: str,
                 system_prompt: str,
                 native_tools: list[str],
                 kind: str = "deep",
                 skills: list[str] | None = None,
                 description: str | None = None,
                 category: str | None = None,
                 model: str | None = None,
                 temperature: float = 0.3,
                 subagents: list[dict] | None = None,
                 middleware: list[dict] | None = None,
                 mcp_servers: dict | None = None,
                 tool_params: dict | None = None,
                 agent_docs: dict | None = None) -> str:
    """Create an agent in the database (deep or normal). Requires human approval.

    Args:
        name: Agent name, e.g. 'case-13-weather'
        system_prompt: Complete system prompt (what it does, how it answers, where it saves)
        native_tools: Tool ids from pg_list_custom_tools — never guess names
        kind: 'deep' (harness gives ls/read_file/write_file/glob/grep, subagents, skills)
              or 'normal' (platform assembles the prompt; file tools must be listed here)
        skills: Skill ids from search_skills / pg_list_skills
        description: One or two sentences for the agent list
        category: 'Custom', 'Research', 'Coding', ...
        model: Model name; omit for the platform default
        temperature: 0.0–1.0 (default 0.3 — precise enough for build work)
        subagents: [{"name","description","system_prompt","tools","middleware","interrupt_on"}]
        middleware: [{"type":"todo_list","enabled":true,"config":{...}}, ...]
        mcp_servers: {"calendar": {"url": "http://127.0.0.1:3000"}} — see docs/design/agent-builder.md
        tool_params: Per-tool defaults, e.g. {"neo4j_agent_tool": {"database": "neo4j"}}
        agent_docs: {"AGENTS.md": "...", "CLAUDE.md": "..."}

    Returns the new agent id plus which fields took effect. Build first in your head,
    then write a rubric, then call this — see the agent-builder skill.
    """
    from db.database import SessionLocal
    from models.deep_agent import DeepAgentTemplate

    if kind not in ("deep", "normal"):
        return f"❌ kind must be 'deep' or 'normal', got {kind!r}"

    native_tools = _as_list(native_tools)
    skills = _as_list(skills)
    subagents = _as_list_of_dicts(subagents)
    middleware = _as_list_of_dicts(middleware)
    mcp_servers = _as_dict(mcp_servers)
    tool_params = _as_dict(tool_params)
    agent_docs = _as_dict(agent_docs)

    if not native_tools:
        return "❌ native_tools is empty — read pg_list_custom_tools and pass the real ids"

    refusal = _approval_gate(
        "create_agent",
        {"name": name, "kind": kind, "native_tools": native_tools,
         "skills": skills or [], "subagents": [s.get("name") for s in (subagents or [])]},
        f"Create agent {name!r} ({kind}) with {len(native_tools)} tools",
    )
    if refusal:
        return refusal

    db = SessionLocal()
    try:
        cfg_obj = _agent_config_payload(kind, {
            "system_prompt": system_prompt,
            "native_tools": native_tools,
            "skills": skills,
            "model": model,
            "temperature": temperature,
            "subagents": subagents,
            "middleware": middleware,
            "mcp_servers": mcp_servers,
            "tool_params": tool_params,
        })
        agent = DeepAgentTemplate(
            name=name.strip(),
            description=(description or "").strip(),
            category=category or "Custom",
            config=cfg_obj.dict(),
            middleware_config=[],
            subagents_config=[],
            backend_config=cfg_obj.backend.dict(),
            guardrails_config=cfg_obj.guardrails.dict(),
            agent_docs=agent_docs,
            is_public=False,
        )
        saved = _apply_config(agent, cfg_obj)
        db.add(agent)
        db.commit()
        db.refresh(agent)

        return (
            f"✅ agent '{name}' created — id={agent.id}, kind={kind}\n"
            f"保存字段: {', '.join(saved)}\n"
            f"工具 {len(cfg_obj.native_tools)} / 技能 {len(cfg_obj.skills or [])} / "
            f"子代理 {len(cfg_obj.subagents)} / MCP {len(cfg_obj.mcp_servers or {})}\n"
            f"下一步: test_agent(agent_id={agent.id}, probe=...) 用针对 rubric 的探针跑一轮。"
        )
    except Exception as e:
        db.rollback()
        return f"❌ Failed to create agent: {e}"
    finally:
        db.close()


def create_deepagent(name: str,
                     system_prompt: str,
                     native_tools: list[str],
                     skills: list[str] | None = None,
                     description: str | None = None,
                     category: str | None = None,
                     model: str | None = None,
                     temperature: float | None = None) -> str:
    """Backwards-compatible alias for :func:`create_agent` (kind='deep').

    Two seeded agents (112 Agent Creator, 178 Research Pipeline Builder) were
    configured with this tool id before the unified create_agent existed; the
    DB row and its embedded code keep working because this name still resolves
    to the same behaviour.
    """
    return create_agent(
        name=name,
        system_prompt=system_prompt,
        native_tools=native_tools,
        kind="deep",
        skills=skills,
        description=description,
        category=category,
        model=model,
        temperature=temperature if temperature is not None else 0.3,
    )


def _merge_middleware_patch(middleware: list, patch) -> list:
    """Merge a per-type middleware patch into an existing middleware list.

    `update_agent(middleware=...)` replaces the whole field, so changing one
    handoff step means reproducing every other step verbatim — a caller that has
    only a stale copy either clobbers the agent or (correctly) refuses to act.
    A patch says just what changes:

        {"handoff": {"steps": {"warranty_collector": {"system_prompt": "…"}}}}
        {"hitl": {"interrupt_on": {"write_file": True}}}

    Steps merge one level deep, so touching one step leaves the others alone.
    A type that is not present yet is appended.
    """
    patch = _as_dict(patch) or {}
    merged = [dict(m) if isinstance(m, dict) else m for m in (middleware or [])]
    for mtype, spec in patch.items():
        if not isinstance(spec, dict):
            continue
        target = None
        for m in merged:
            if isinstance(m, dict) and m.get("type") == mtype:
                target = m
                break
        if target is None:
            merged.append({"type": mtype, "enabled": True, "config": dict(spec)})
            continue
        conf = dict(target.get("config") or {})
        for key, value in spec.items():
            if key == "steps" and isinstance(value, dict):
                steps = dict(conf.get("steps") or {})
                for step_name, step_spec in value.items():
                    if not isinstance(step_spec, dict):
                        continue
                    step = dict(steps.get(step_name) or {})
                    step.update(step_spec)
                    steps[step_name] = step
                conf["steps"] = steps
            else:
                conf[key] = value
        target["config"] = conf
        target.setdefault("enabled", True)
    return merged


@tool
def update_agent(agent_id: int,
                 system_prompt: str | None = None,
                 native_tools: list[str] | None = None,
                 skills: list[str] | None = None,
                 subagents: list[dict] | None = None,
                 middleware: list[dict] | None = None,
                 mcp_servers: dict | None = None,
                 middleware_patch: dict | None = None,
                 model: str | None = None,
                 temperature: float | None = None,
                 agent_docs: dict | None = None) -> str:
    """Patch an existing agent by id. Only the fields you pass change. Requires approval.

    Prefer ``middleware_patch`` over ``middleware`` when changing one step of a
    handoff or one entry of a HITL policy: it merges, so the rest of the
    middleware stays exactly as it is.

    Read it first with pg_get_agent and change one thing at a time, so a failing
    test can be attributed to a specific edit.
    """
    from db.database import SessionLocal
    from models.deep_agent import DeepAgentTemplate

    native_tools = _as_list(native_tools) if native_tools is not None else None
    middleware_patch = _as_dict(middleware_patch) if middleware_patch is not None else None
    skills = _as_list(skills) if skills is not None else None
    subagents = _as_list_of_dicts(subagents) if subagents is not None else None
    middleware = _as_list_of_dicts(middleware) if middleware is not None else None
    mcp_servers = _as_dict(mcp_servers) if mcp_servers is not None else None
    agent_docs = _as_dict(agent_docs) if agent_docs is not None else None

    refusal = _approval_gate(
        "update_agent",
        {"agent_id": agent_id, "fields": [k for k, v in {
            "system_prompt": system_prompt, "native_tools": native_tools, "skills": skills,
            "subagents": subagents, "middleware": middleware, "mcp_servers": mcp_servers,
            "middleware_patch": middleware_patch,
            "model": model, "temperature": temperature, "agent_docs": agent_docs,
        }.items() if v is not None]},
        f"Update agent {agent_id}",
    )
    if refusal:
        return refusal

    db = SessionLocal()
    try:
        agent = db.query(DeepAgentTemplate).filter(DeepAgentTemplate.id == agent_id).first()
        if not agent:
            return f"❌ Agent with id={agent_id} not found."
        if getattr(agent, "is_public", False):
            return ("❌ 拒绝修改 public agent。public 的是共享基线，改它会影响所有人；"
                    "请先复制成私有 agent（create_agent）再改。")

        cur = dict(agent.config or {})
        before = {k: cur.get(k) for k in ("model", "temperature", "native_tools")}
        merged = {
            "system_prompt": system_prompt if system_prompt is not None else cur.get("system_prompt"),
            "native_tools": native_tools if native_tools is not None else cur.get("native_tools"),
            "skills": skills if skills is not None else cur.get("skills"),
            "model": model if model is not None else cur.get("model"),
            "temperature": temperature if temperature is not None else cur.get("temperature"),
            "subagents": subagents if subagents is not None else cur.get("subagents"),
            "middleware": (
            _merge_middleware_patch(cur.get("middleware") or [], middleware_patch)
            if middleware_patch is not None
            else (middleware if middleware is not None else cur.get("middleware"))
        ),
            "mcp_servers": mcp_servers if mcp_servers is not None else cur.get("mcp_servers"),
            "tool_params": cur.get("tool_params"),
        }
        kind = "normal" if cur.get("use_deepagents") is False else "deep"
        cfg_obj = _agent_config_payload(kind, merged)
        saved = _apply_config(agent, cfg_obj)
        if agent_docs is not None:
            agent.agent_docs = agent_docs
            saved.append("agent_docs")
        db.commit()
        db.refresh(agent)

        after = {k: (agent.config or {}).get(k) for k in ("model", "temperature", "native_tools")}
        return (
            f"✅ agent {agent_id} updated — 保存字段: {', '.join(saved)}\n"
            f"改前: {before}\n改后: {after}\n"
            f"下一步: test_agent(agent_id={agent_id}, probe=...) 复测同一批 rubric 条目。"
        )
    except Exception as e:
        db.rollback()
        return f"❌ Failed to update agent: {e}"
    finally:
        db.close()


@tool
async def test_agent(agent_id: int, probe: str = "", probes: list[str] | None = None,
                    max_seconds: int = 120) -> str:
    """Run one or more probes against an agent in ONE session and report what happened.

    The probe must target the rubric — "hi" proves nothing. Runs through the same
    HTTP chat path a user uses, so a pass here means the agent works where the user
    will use it.

    Use `probes` when a criterion needs several turns (a state machine that must
    walk stage 1 → 2 → 3, or "the user says the earlier answer was wrong" which
    only means something after two turns). Each message is sent in order in the
    same session, and each turn gets its own tool sequence.

    Args:
        agent_id: Agent to test
        probe: One message to send (write it against your rubric criteria)
        probes: Several messages, sent in order in the same session. Use this
                instead of `probe` for multi-turn criteria.
        max_seconds: Wall-clock cap for the whole run (all turns together)

    Returns: per-turn tool sequence, elapsed time and answer text, then a total.
    """
    import asyncio
    import os
    import time

    import httpx

    steps = list(probes or [])
    if not steps and probe:
        steps = [probe]
    steps = [str(m).strip() for m in steps if str(m).strip()]
    if not steps:
        return "❌ test_agent needs `probe` or `probes` — an empty probe proves nothing"

    base = os.getenv("LANGCONFIG_API_BASE", "http://127.0.0.1:8765").rstrip("/")
    started = time.time()
    sid = ""
    try:
        # Async on purpose. As a sync tool this ran in a worker thread while the
        # caller's event loop was busy with the outer run; the probe's own
        # streaming request then waited for that loop and died of a read timeout
        # (measured: three attempts, 40/90/180s, all ReadTimeout while the same
        # probe run from outside finished in 11.5s).
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=max_seconds + 30)) as client:
            started_session = await client.post(f"{base}/api/chat/start", json={"agent_id": agent_id})
            if started_session.status_code != 200:
                return (f"❌ 无法为 agent {agent_id} 开会话: HTTP {started_session.status_code} "
                        f"{started_session.text[:200]}")
            sid = started_session.json()["session_id"]

            turns: list[dict] = []
            timed_out = False
            for index, message in enumerate(steps, 1):
                tools: list[str] = []
                answer_parts: list[str] = []
                turn_started = time.time()

                async def _one_turn() -> None:
                    async with client.stream(
                        "POST", f"{base}/api/chat/message/stream",
                        json={"session_id": sid, "message": message},
                    ) as resp:
                        async for raw in resp.aiter_lines():
                            if time.time() - started > max_seconds:
                                return
                            if not raw or not raw.startswith("data: "):
                                continue
                            try:
                                import json as _json
                                event = _json.loads(raw[6:])
                            except Exception:
                                continue
                            if event.get("type") == "tool_start":
                                tools.append(event.get("tool_name") or "?")
                            elif event.get("type") == "chunk":
                                answer_parts.append(event.get("content") or "")
                            elif event.get("type") in ("complete", "stopped", "interrupt"):
                                return

                turn_note = ""
                for attempt in (1, 2):
                    try:
                        # A turn that never closes its stream used to hang the
                        # whole call until the client read-timeout fired (354s on
                        # a handoff agent). Cap each turn; retry once, because the
                        # usual cause is sending the next message while the server
                        # is still finishing the previous run.
                        await asyncio.wait_for(_one_turn(), timeout=min(max_seconds, 150))
                        break
                    except Exception as _exc:  # noqa: BLE001
                        turn_note = type(_exc).__name__
                        if attempt == 2:
                            break
                        await asyncio.sleep(2.0)
                if False:  # placeholder kept out of the async-for shape
                        if not raw or not raw.startswith("data: "):
                            continue
                turns.append({
                    "n": index, "message": message, "tools": tools,
                    "answer": "".join(answer_parts).strip(),
                    "elapsed": round(time.time() - turn_started, 1),
                    "note": turn_note,
                })
                await asyncio.sleep(1.5)  # let the server close the previous run
                if timed_out or turn_note:
                    break
    except Exception as e:
        return f"❌ test_agent failed: {type(e).__name__}: {e} (session={sid})"

    elapsed = round(time.time() - started, 1)
    verdict = "超时（未跑完）" if timed_out else "跑完"
    lines = [
        f"## test_agent(agent_id={agent_id}) — {verdict} in {elapsed}s "
        f"({len(turns)}/{len(steps)} 轮)",
        f"session: {sid}",
    ]
    for turn in turns:
        lines += [
            "",
            f"### T{turn['n']} — {turn['elapsed']}s, {len(turn['tools'])} 次工具",
            f"U: {turn['message'][:160]}",
            f"tools: {turn['tools']}",
            f"A ({len(turn['answer'])} 字): {turn['answer'][:700]}"
            + (f"\n⚠️ 本轮中断: {turn['note']}" if turn.get("note") else ""),
        ]
    lines += ["", "---", "逐条对 rubric 判 pass/fail 时引用上面这段，不要凭印象。"]
    return "\n".join(lines)


# =============================================================================
# PostgreSQL Tools (direct DB read/write)
# =============================================================================


# =============================================================================
# Cluster: postgres (moved verbatim from tools/native_tools.py)
# =============================================================================

def _get_pg_session():
    """Get a sync PostgreSQL session via SessionLocal."""
    from db.database import SessionLocal
    return SessionLocal()


@tool
def pg_list_tables(schema_name: str = "public") -> str:
    """
    List all tables and views in a PostgreSQL schema with row counts.

    Use this to discover what tables exist in the database before querying.

    Args:
        schema_name: Schema name to list (default: 'public')

    Returns:
        Formatted table list with type (table/view) and estimated row count

    Example:
        >>> pg_list_tables()
        >>> pg_list_tables(schema_name="public")
    """
    import sqlalchemy as sa
    db = _get_pg_session()
    try:
        conn = db.connection()
        # pg_stat_user_tables uses relname; fall back to information_schema for reliability
        result = conn.execute(sa.text(
            """
            SELECT
                relname AS name,
                'table' AS type,
                n_live_tup AS estimated_rows
            FROM pg_catalog.pg_stat_user_tables
            WHERE schemaname = :schema
            UNION ALL
            SELECT
                viewname AS name,
                'view' AS type,
                0 AS estimated_rows
            FROM pg_catalog.pg_views
            WHERE schemaname = :schema
            ORDER BY name
            """
        ), {"schema": schema_name})
        rows = result.fetchall()
        if not rows:
            return f"No tables found in schema '{schema_name}'."
        lines = [f"## Tables in schema '{schema_name}'", ""]
        for r in rows:
            lines.append(f"- **{r.name}** ({r.type}, ~{r.estimated_rows} rows)")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing tables: {e}"
    finally:
        db.close()


@tool
def pg_describe_table(table_name: str, schema_name: str = "public") -> str:
    """
    Show column details for a PostgreSQL table: name, type, nullable, default, constraints.

    Use this to understand a table's schema before querying or inserting data.

    Args:
        table_name: Name of the table to describe
        schema_name: Schema name (default: 'public')

    Returns:
        Formatted column list with type, nullable, default, and constraint info

    Example:
        >>> pg_describe_table("deep_agent_templates")
        >>> pg_describe_table("skills", schema_name="public")
    """
    import sqlalchemy as sa
    db = _get_pg_session()
    try:
        conn = db.connection()
        result = conn.execute(sa.text(
            """
            SELECT
                c.column_name AS name,
                c.data_type || COALESCE('(' || c.character_maximum_length::text || ')', '') AS data_type,
                c.is_nullable,
                c.column_default AS default_value,
                CASE WHEN pk.column_name IS NOT NULL THEN 'PRIMARY KEY' ELSE '' END AS constraint_type
            FROM information_schema.columns c
            LEFT JOIN (
                SELECT ku.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage ku
                    ON tc.constraint_name = ku.constraint_name
                    AND tc.table_schema = ku.table_schema
                WHERE tc.constraint_type = 'PRIMARY KEY'
                    AND tc.table_name = :table_name
                    AND tc.table_schema = :schema
            ) pk ON pk.column_name = c.column_name
            WHERE c.table_name = :table_name AND c.table_schema = :schema
            ORDER BY c.ordinal_position
            """
        ), {"table_name": table_name, "schema": schema_name})
        rows = result.fetchall()
        if not rows:
            return f"Table '{schema_name}.{table_name}' not found."
        lines = [f"## Columns of '{schema_name}.{table_name}'", ""]
        for r in rows:
            nullable = "NULL" if r.is_nullable == "YES" else "NOT NULL"
            default = f" default={r.default_value}" if r.default_value else ""
            pk = " 🔑" if r.constraint_type == "PRIMARY KEY" else ""
            lines.append(f"- **{r.name}**  `{r.data_type}`  {nullable}{default}{pk}")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error describing table: {e}"
    finally:
        db.close()


@tool
def databricks_query(sql: str, limit: int = 200) -> str:
    """用我：查 Databricks 的 SQL warehouse（只读）。适合湖仓上的大表：samples.tpch.*、自己的 catalog。
    别用我：查平台自己的库用 pg_query；查本地文件/CSV 用 sqlite_execute。

    Run a **read-only** SQL query against a Databricks SQL warehouse and return the rows as a table.

    Connection comes from the environment, never from the prompt:
    `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH`, `DATABRICKS_TOKEN` (optional
    `DATABRICKS_CATALOG`, `DATABRICKS_SCHEMA`). The token is a secret — it belongs in `.env`,
    and it must not appear in a tool argument or a chat message.

    SAFETY: only one statement, and only `SELECT` / `WITH` / `SHOW` / `DESCRIBE` / `EXPLAIN`.
    Rows are capped (`limit`, default 200, max 1000) and the reply says when it capped, so a
    `SELECT *` on a large table cannot quietly fill the context.

    Args:
        sql: The statement to run, e.g. 'SELECT * FROM samples.tpch.orders LIMIT 10'
        limit: Maximum rows to return (default 200)

    Example:
        >>> databricks_query("SELECT count(*) AS n FROM samples.tpch.orders")
        >>> databricks_query("SHOW CATALOGS")
    """
    import os as _os
    import re as _re

    host = (_os.getenv("DATABRICKS_HOST") or "").strip()
    http_path = (_os.getenv("DATABRICKS_HTTP_PATH") or "").strip()
    token = (_os.getenv("DATABRICKS_TOKEN") or "").strip()
    if not (host and http_path and token):
        missing = [n for n, v in (("DATABRICKS_HOST", host),
                                  ("DATABRICKS_HTTP_PATH", http_path),
                                  ("DATABRICKS_TOKEN", token)) if not v]
        return ("❌ Databricks is not configured: missing " + ", ".join(missing) +
                ". Settings → Databases has no entry for it yet — put them in `.env` and restart, "
                "and never paste the token into a chat message.")

    # Read-only guard, same shape as pg_query: one statement, no leading comment to hide behind.
    stripped = sql.strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].rstrip()
    if ";" in stripped:
        return "❌ Multiple statements are not allowed. Send a single read-only statement."
    head = _re.sub(r"^\s*(--[^\n]*\n|/\*.*?\*/|#.*?\n)*\s*", "", stripped, flags=_re.DOTALL).lower()
    if not head.startswith(("select", "with", "show", "describe", "desc ", "explain")):
        return ("❌ Only SELECT / WITH / SHOW / DESCRIBE / EXPLAIN are allowed. Writes go through "
                "Databricks itself, not through an agent's tool call.")
    sql = stripped

    rows_wanted = max(1, min(int(limit or 200), 1000))
    try:
        from databricks import sql as dbsql

        catalog = (_os.getenv("DATABRICKS_CATALOG") or "").strip() or None
        schema = (_os.getenv("DATABRICKS_SCHEMA") or "").strip() or None
        with dbsql.connect(server_hostname=host.replace("https://", "").rstrip("/"),
                           http_path=http_path, access_token=token,
                           catalog=catalog, schema=schema) as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                cols = [d[0] for d in (cur.description or [])]
                rows = cur.fetchmany(rows_wanted + 1)
    except Exception as e:                       # noqa: BLE001 — a warehouse error is a message, not a crash
        return f"❌ Databricks query error: {type(e).__name__}: {e}"

    if not cols:
        return "The statement returned no result set (it may have been a DDL/DML no-op)."
    capped = len(rows) > rows_wanted
    rows = rows[:rows_wanted]
    if not rows:
        return f"Query returned no rows (columns: {', '.join(cols)})."

    def cell(v):
        if v is None:
            return "NULL"
        s = str(v)
        return s[:200] + "…" if len(s) > 200 else s

    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    lines.append(f"\n*{len(rows)} row(s){' — capped at the limit, refine the query for more' if capped else ''}*")
    return "\n".join(lines)


@tool
def pg_query(sql: str) -> str:
    """
    用我：查平台自己的 PostgreSQL（只读 SELECT），例如 deep_agent_templates。
    别用我：查 SQLite / 临时表用 sqlite_execute；用自然语言问业务库用 db_query_langgraph。

    Run a read-only SQL SELECT query against PostgreSQL and return results as a table.

    SAFETY: Only SELECT statements are allowed. INSERT/UPDATE/DELETE are rejected.
    Use db_execute for write operations.

    Args:
        sql: The SELECT SQL query to run (e.g. 'SELECT * FROM deep_agent_templates LIMIT 5')

    Returns:
        Query results formatted as a markdown table

    Example:
        >>> pg_query("SELECT id, name, category FROM deep_agent_templates ORDER BY created_at DESC LIMIT 10")
        >>> pg_query("SELECT count(*) AS total FROM skills")
    """
    import sqlalchemy as sa
    import re as _re
    # Read-only guard: require a single, comment-free SELECT statement. ';' is
    # rejected so stacked multi-statements (e.g. "SELECT 1; DROP TABLE x") can't
    # slip past a naive startswith("select") check, and leading comments are
    # stripped so "/* */ DROP ..." can't dodge the keyword check either.
    stripped = sql.strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].rstrip()
    if ";" in stripped:
        return "❌ Multiple statements are not allowed. Use a single SELECT query."
    no_comments = _re.sub(r"^\s*(--[^\n]*\n|/\*.*?\*/|#.*?\n)*\s*", "", stripped,
                          flags=_re.DOTALL).lower()
    if not no_comments.startswith("select"):
        return "❌ Only SELECT queries are allowed. Use db_execute for write operations."
    sql = stripped

    db = _get_pg_session()
    try:
        conn = db.connection()
        result = conn.execute(sa.text(sql))
        rows = result.fetchall()
        if not rows:
            return "Query returned no rows."
        col_names = result.keys()
        lines = ["| " + " | ".join(col_names) + " |"]
        lines.append("| " + " | ".join("---" for _ in col_names) + " |")
        for row in rows:
            vals = []
            for v in row:
                s = str(v) if v is not None else "NULL"
                if len(s) > 200:
                    s = s[:200] + "…"
                vals.append(s)
            lines.append("| " + " | ".join(vals) + " |")
        lines.append(f"\n*{len(rows)} row(s) returned*")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Query error: {e}"
    finally:
        db.close()


@tool
def pg_list_agents(category: str | None = None) -> str:
    """
    List all DeepAgent templates from the database with name, category, and config summary.

    Use this to browse available agent configurations before selecting one.

    Args:
        category: Optional category filter (e.g. 'Research', 'Coding', 'Custom')

    Returns:
        Formatted list of agents with id, name, category, model, and tool count

    Example:
        >>> pg_list_agents()
        >>> pg_list_agents(category="Research")
    """
    from models.deep_agent import DeepAgentTemplate
    db = _get_pg_session()
    try:
        query = db.query(DeepAgentTemplate).order_by(DeepAgentTemplate.updated_at.desc())
        if category:
            query = query.filter(DeepAgentTemplate.category == category)
        agents = query.all()
        if not agents:
            return "No agents found." if not category else f"No agents found in category '{category}'."
        lines = [f"## DeepAgent Templates ({len(agents)} total)", ""]
        for a in agents:
            cfg = a.config or {}
            tools = cfg.get("native_tools", [])
            skills = cfg.get("skills", [])
            model = cfg.get("model", "not set")
            lines.append(
                f"- **{a.name}** (id={a.id})  "
                f"`{a.category}`  model=`{model}`  "
                f"tools={len(tools)}  skills={len(skills)}"
            )
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing agents: {e}"
    finally:
        db.close()


@tool
def pg_get_agent(agent_id: int) -> str:
    """
    Get the full configuration of a DeepAgent by its ID.

    Returns system prompt, tools, skills, model, temperature, subagents, and middleware config.

    Args:
        agent_id: The numeric ID of the agent (use pg_list_agents to find IDs)

    Returns:
        Complete agent configuration in a readable format

    Example:
        >>> pg_get_agent(agent_id=1)
    """
    from models.deep_agent import DeepAgentTemplate
    db = _get_pg_session()
    try:
        agent = db.query(DeepAgentTemplate).filter(DeepAgentTemplate.id == agent_id).first()
        if not agent:
            return f"❌ Agent with id={agent_id} not found."
        cfg = agent.config or {}
        lines = [
            f"## Agent: {agent.name} (id={agent.id})",
            f"**Description**: {agent.description or '(no description)'}",
            f"**Category**: {agent.category}",
            f"**Model**: {cfg.get('model', 'not set')}",
            f"**Temperature**: {cfg.get('temperature', 0.7)}",
            f"**Use DeepAgents**: {cfg.get('use_deepagents', True)}",
            "",
            "### System Prompt",
            "```",
            cfg.get("system_prompt", "(empty)")[:2000],
            "```" if len(cfg.get("system_prompt", "")) <= 2000 else "```\n*...truncated*",
            "",
            "### Tools",
            f"- Native tools: {cfg.get('native_tools', [])}",
            f"- Skills: {cfg.get('skills', [])}",
            f"- Custom tools: {cfg.get('custom_tools', [])}",
            "",
            "### Subagents",
        ]
        subagents = cfg.get("subagents", []) or agent.subagents_config or []
        if subagents:
            for s in subagents:
                name = s.get("name") if isinstance(s, dict) else getattr(s, "name", "?")
                desc = s.get("description") if isinstance(s, dict) else getattr(s, "description", "")
                lines.append(f"- **{name}**: {desc}")
        else:
            lines.append("(none)")

        # Middleware is not decoration on this platform — it *creates* tools.
        # `handoff` generates one `transfer_to_<step>` per step and swaps the
        # prompt/tools per step; `todo_list` generates write_todos/read_todos;
        # `hitl` gates calls. A reviewer that only reads `native_tools` therefore
        # concludes "no handoff, no approval" about agents that have both — which
        # is exactly what the 12-case audit did on 2026-11-01.
        lines.append("")
        lines.append("### Middleware (these add or gate tools)")
        middleware = cfg.get("middleware") or agent.middleware_config or []
        if middleware:
            for m in middleware:
                if not isinstance(m, dict):
                    continue
                mtype = m.get("type") or "?"
                conf = m.get("config") or {}
                enabled = m.get("enabled", True)
                detail = f"- **{mtype}** (enabled={enabled})"
                if mtype in ("handoff", "human_in_the_loop_recall") and isinstance(conf.get("steps"), dict):
                    bits = []
                    for step, spec in conf["steps"].items():
                        spec = spec or {}
                        to = [t.get("to") for t in (spec.get("transfers") or []) if isinstance(t, dict)]
                        prompt = (spec.get("system_prompt") or "").strip()
                        if prompt:
                            # Full text, not a prefix: update_agent replaces the
                            # whole middleware field, so a caller that wants to
                            # change one step must be able to reproduce the other
                            # two verbatim. Truncating here forced a rewrite from
                            # stale local copies (Agent Builder refused, correctly).
                            snippet = (
                                f" prompt[{len(prompt)}c]:\n      "
                                + prompt.replace("\n", "\n      ")
                            )
                        else:
                            snippet = " prompt=(empty)"
                        bits.append(
                            f"{step} → {to or '(terminal)'} tools={spec.get('tools') or []}{snippet}"
                        )
                    detail += "\n  " + "\n  ".join(bits)
                elif mtype in ("hitl", "human_in_the_loop"):
                    policy = conf.get("interrupt_on") or m.get("interrupt_on") or {}
                    detail += f" interrupt_on={sorted(policy) if isinstance(policy, dict) else policy}"
                elif conf:
                    detail += f" config={str(conf)[:200]}"
                lines.append(detail)
        else:
            lines.append("(none)")
        lines.append("")
        lines.append(f"**Version**: {agent.version} | **Public**: {agent.is_public} | **Usage**: {agent.usage_count}")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error getting agent: {e}"
    finally:
        db.close()


@tool
def pg_list_skills(limit: int = 50) -> str:
    """
    List skills in the database: id, description, tags, usage count.

    Skills are reusable capabilities an agent can load on demand; use this to
    find the id to pass to the `skill` tool. Use it when the user asks what
    skills exist — not for running a skill.

    Args:
        limit: Maximum number of skills to return (default 50, most used first).

    Returns:
        Formatted list of available skills

    Example:
        >>> pg_list_skills(limit=10)
    """
    from models.skill import Skill
    db = _get_pg_session()
    try:
        skills = (
            db.query(Skill)
            .order_by(Skill.usage_count.desc())
            .limit(max(1, int(limit or 50)))
            .all()
        )
        if not skills:
            return "No skills found in the database."
        lines = [f"## Skills ({len(skills)} total)", ""]
        for s in skills:
            tags = ", ".join(s.tags or []) if s.tags else ""
            tag_str = f"  tags=[{tags}]" if tags else ""
            lines.append(
                f"- **{s.name}** (`{s.skill_id}`){tag_str}\n"
                f"  {s.description[:120]}{'…' if len(s.description) > 120 else ''}\n"
                f"  used {s.usage_count}x | source={s.source_type.value}"
            )
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing skills: {e}"
    finally:
        db.close()


def search_skills(query: str = "") -> str:
    """
    用我：按名字 / 描述 / tags 找技能；**query 留空就是列出全部**（按使用次数排序，最多 50 条）。
    别用我：要知道某个技能怎么用，读它的 SKILL.md，不要靠这里的摘要猜。

    Search skills by name, description, or tags — with an EMPTY query, list every skill (most
    used first). Listing and searching are the same question about the same table, which is why the
    old pair (`pg_list_skills` + `search_skills`) is one tool now.

    Args:
        query: Search keyword (e.g., 'stock', 'database', 'research'). Empty lists all skills.

    Returns:
        Formatted list of matching skills

    Example:
        >>> search_skills("stock market")
    """
    from models.skill import Skill
    db = _get_pg_session()
    try:
        query_lower = (query or "").strip().lower()
        skills = db.query(Skill).order_by(Skill.usage_count.desc()).all()
        if not query_lower:
            # listing: no filter, capped the way pg_list_skills used to cap it
            skills = skills[:50]
            lines = [f"## Skills ({len(skills)} shown, most used first)", ""]
            for s_ in skills:
                lines.append(f"### {s_.name} (`{s_.skill_id}`)")
                lines.append(f"  Description: {s_.description or 'N/A'}")
                lines.append(f"  Tags: {', '.join(s_.tags or [])}")
                lines.append(f"  Used: {s_.usage_count}x")
                lines.append("")
            return "\n".join(lines)
        matches = []
        for s in skills:
            if (query_lower in s.name.lower() or
                query_lower in (s.description or "").lower() or
                any(query_lower in t.lower() for t in (s.tags or [])) or
                any(query_lower in t.lower() for t in (s.triggers or []))):
                matches.append(s)
        if not matches:
            return f"No skills found matching '{query}'."
        lines = [f"## Matching skills for '{query}' ({len(matches)} found)", ""]
        for s in matches:
            tags = ", ".join(s.tags or [])
            triggers = "; ".join((s.triggers or [])[:3])
            lines.append(f"### {s.name} (`{s.skill_id}`)")
            lines.append(f"  Description: {s.description or 'N/A'}")
            lines.append(f"  Tags: {tags}")
            lines.append(f"  Triggers: {triggers}")
            lines.append(f"  Used: {s.usage_count}x")
            lines.append("")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error searching skills: {e}"
    finally:
        db.close()


@tool
def pg_list_projects(limit: int = 50) -> str:
    """
    List projects: id, name, document count, indexing status.

    Projects group documents and workflows, and are the scope for the
    graphindex/doc_index retrieval tools. Use it to find a project id — not to
    read a project's documents.

    Args:
        limit: Maximum number of projects to return (default 50).

    Returns:
        Formatted list of projects

    Example:
        >>> pg_list_projects(limit=10)
    """
    from models.core import Project, ContextDocument
    from sqlalchemy import func
    db = _get_pg_session()
    try:
        projects = db.query(
            Project,
            func.count(ContextDocument.id).label("doc_count")
        ).outerjoin(
            ContextDocument, ContextDocument.project_id == Project.id
        ).group_by(Project.id).order_by(Project.updated_at.desc()).limit(
            max(1, int(limit or 50))
        ).all()
        if not projects:
            return "No projects found."
        lines = ["## Projects", ""]
        for proj, doc_count in projects:
            lines.append(
                f"- **{proj.name}** (id={proj.id})  "
                f"status=`{proj.status.value}`  "
                f"docs={doc_count}  "
                f"index={proj.indexing_status.value}"
            )
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing projects: {e}"
    finally:
        db.close()


@tool
def pg_list_documents(project_id: int | None = None) -> str:
    """
    List all context documents (uploaded files) with their metadata.

    Documents are the source files uploaded for RAG/GraphIndex processing.
    Each document has a file_path on disk and may be indexed in Neo4j.

    Args:
        project_id: Optional project ID to filter by

    Returns:
        Formatted list of documents with metadata

    Example:
        >>> pg_list_documents()
        >>> pg_list_documents(project_id=1)
    """
    from models.core import ContextDocument
    db = _get_pg_session()
    try:
        query = db.query(ContextDocument).order_by(ContextDocument.updated_at.desc())
        if project_id is not None:
            query = query.filter(ContextDocument.project_id == project_id)
        docs = query.all()
        if not docs:
            return "No documents found." if project_id is None else f"No documents found for project_id={project_id}."
        lines = [f"## Documents ({len(docs)} total)", ""]
        for d in docs:
            lines.append(
                f"- **{d.filename}** (id={d.id})  "
                f"type={d.document_type.value}  "
                f"size={d.file_size}B  "
                f"index={d.indexing_status.value}  "
                f"project={d.project_id}"
            )
            if d.description:
                lines.append(f"  {d.description[:150]}")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing documents: {e}"
    finally:
        db.close()


@tool
def pg_list_custom_tools(tool_type: str | None = None) -> str:
    """
    List all custom (user-created) tools with their type, description, and usage stats.

    Custom tools extend agent capabilities with API integrations, database connectors,
    image generators, and custom Python functions.

    Args:
        tool_type: Optional filter by type (api, notification, image_video, database, data_transform, python_function)

    Returns:
        Formatted list of custom tools

    Example:
        >>> pg_list_custom_tools()
        >>> pg_list_custom_tools(tool_type="database")
    """
    from models.custom_tool import CustomTool
    db = _get_pg_session()
    try:
        query = db.query(CustomTool).order_by(CustomTool.usage_count.desc())
        if tool_type:
            query = query.filter(CustomTool.tool_type == tool_type)
        tools = query.all()
        if not tools:
            return "No custom tools found." if not tool_type else f"No custom tools of type '{tool_type}' found."
        lines = [f"## Custom Tools ({len(tools)} total)", ""]
        for t in tools:
            lines.append(
                f"- **{t.name}** (`{t.tool_id}`)  "
                f"type={t.tool_type.value}  "
                f"template={t.template_type.value if t.template_type else 'custom'}  "
                f"used={t.usage_count}x"
            )
            if t.description:
                lines.append(f"  {t.description[:150]}")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing custom tools: {e}"
    finally:
        db.close()


# =============================================================================
# Neo4j Tools (Document Index metadata)
# =============================================================================


# =============================================================================
# Cluster: neo4j (moved verbatim from tools/native_tools.py)
# =============================================================================

def _get_neo4j_idx():
    """Create a Neo4jDocumentIndex from environment variables."""
    from services.neo4j_document_index import Neo4jDocumentIndex
    idx = Neo4jDocumentIndex(
        base_url=NEO4J_HTTP_URL,
        username=NEO4J_HTTP_USER,
        password=NEO4J_HTTP_PASSWORD,
    )
    idx.ensure_constraints()
    return idx


@tool
def neo4j_list_docs(project_id: int) -> str:
    """
    List all Document nodes in Neo4j for a project with their metadata.

    Neo4j stores document routing metadata (summary, supported queries, tags, file path).
    Use this to discover what documents are indexed before searching.

    Args:
        project_id: Project ID to list documents for

    Returns:
        Formatted list of documents with enriched metadata

    Example:
        >>> neo4j_list_docs(project_id=1)
    """
    try:
        idx = _get_neo4j_idx()
        docs = idx.list_documents(project_id)
        if not docs:
            return f"No documents indexed in Neo4j for project_id={project_id}."
        lines = [f"## Neo4j Documents (project {project_id}, {len(docs)} total)", ""]
        for d in docs:
            q_count = len(d.supported_queries or [])
            lines.append(
                f"- **{d.doc_name}** (`{d.name}`)  "
                f"pages={d.page_count}  "
                f"queries={q_count}"
            )
            about = d.what_this_document_is_about or d.description or ""
            if about:
                lines.append(f"  {about[:200]}")
            if d.file_path:
                lines.append(f"  path: `{d.file_path}`")
            lines.append("")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing Neo4j documents: {e}"


@tool
def neo4j_get_doc(project_id: int, name: str) -> str:
    """
    Get full metadata for one Document node from Neo4j by project_id and name.

    Returns enriched metadata: description, supported queries, file path, tags, etc.
    Use the returned file_path with read_file to get the actual document content.

    Args:
        project_id: Project ID
        name: Document name in Neo4j (use neo4j_list_docs to find names)

    Returns:
        Complete document metadata

    Example:
        >>> neo4j_get_doc(project_id=1, name="cfd711e3_report.pdf")
    """
    try:
        idx = _get_neo4j_idx()
        doc = idx.get_document(project_id, name)
        if not doc:
            return f"❌ Document '{name}' not found in Neo4j for project_id={project_id}."
        lines = [
            f"## Document: {doc.doc_name}",
            f"**Name**: `{doc.name}`",
            f"**File Path**: `{doc.file_path}`",
            f"**Context Doc ID**: {doc.context_doc_id}",
            f"**Doc Index ID**: {doc.doc_index_id or '(not set)'}",
            f"**Page Count**: {doc.page_count}",
            f"**Description**: {doc.description or '(none)'}",
            "",
            "### What this document is about",
            doc.what_this_document_is_about or "(no enrichment)",
            "",
            "### Supported Queries",
        ]
        if doc.supported_queries:
            for q in doc.supported_queries:
                lines.append(f"- {q}")
        else:
            lines.append("(none)")
        lines.append("")
        lines.append("### Tags")
        lines.append(f"{', '.join(doc.tags) if doc.tags else '(none)'}")
        lines.append("")
        lines.append("### File Path (for read_file)")
        lines.append(f"`{doc.file_path}`")
        lines.append("")
        lines.append("*Use `read_file` with the file path above to get the full document content.*")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error getting Neo4j document: {e}"


@tool
def neo4j_query(cypher: str, parameters: dict | None = None) -> str:
    """
    Run an arbitrary Cypher query against Neo4j and return results.

    Use this for custom graph queries beyond the built-in document tools.
    The query runs against the document index Neo4j database.

    Args:
        cypher: The Cypher query string (e.g. 'MATCH (d:Document {project_id: $pid}) RETURN d.name, d.page_count')
        parameters: Optional dict of query parameters (e.g. {"pid": 1})

    Returns:
        Query results as formatted text

    Example:
        >>> neo4j_query("MATCH (d:Document {project_id: $pid}) RETURN d.name, d.page_count ORDER BY d.page_count DESC LIMIT 5", {"pid": 1})
    """
    try:
        idx = _get_neo4j_idx()
        rows = idx._run_cypher(cypher, parameters or {})
        if not rows:
            return "Query returned no results."
        col_names = list(rows[0].keys())
        lines = ["## Cypher Results", ""]
        lines.append("| " + " | ".join(col_names) + " |")
        lines.append("| " + " | ".join("---" for _ in col_names) + " |")
        for row in rows:
            vals = []
            for c in col_names:
                v = row.get(c)
                s = str(v) if v is not None else "NULL"
                if len(s) > 200:
                    s = s[:200] + "…"
                vals.append(s)
            lines.append("| " + " | ".join(vals) + " |")
        lines.append(f"\n*{len(rows)} row(s) returned*")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Cypher error: {e}"


@tool
def neo4j_upsert_doc(project_id: int, name: str, file_path: str,
                     description: str = "",
                     tags: list[str] | None = None,
                     doc_name: str | None = None) -> str:
    """
    Create or update a Document node in Neo4j.

    Registers a document in the graph index so it becomes discoverable
    via graphindex_search / neo4j_list_docs. The actual file content
    should already exist on disk at file_path.

    Args:
        project_id: Project ID this document belongs to
        name: Unique document name (e.g. hash-prefixed filename)
        file_path: Absolute path to the document on disk
        description: Short description of what this document is
        tags: List of categorization tags
        doc_name: Optional display name (defaults to name)

    Returns:
        Confirmation message

    Example:
        >>> neo4j_upsert_doc(project_id=1, name="my_report.pdf", file_path="/data/my_report.pdf", description="Q3 financial analysis", tags=["finance", "quarterly"])
    """
    try:
        idx = _get_neo4j_idx()
        from services.neo4j_document_index import build_document_node_properties
        props = build_document_node_properties(
            project_id=project_id,
            context_doc_id=0,
            doc_index_id=None,
            name=name,
            file_path=file_path,
            description=description,
            tags=tags or [],
        )
        if doc_name:
            props["doc_name"] = doc_name
        idx.upsert_document(project_id, name, file_path, properties=props)
        display = doc_name or name
        return f"✅ Document '{display}' upserted in Neo4j for project {project_id}."
    except Exception as e:
        return f"❌ Error upserting document: {e}"


@tool
def neo4j_delete_doc(project_id: int, name: str) -> str:
    """
    Delete a Document node from Neo4j by project_id and name.

    Removes the document from the graph index so it no longer appears
    in search results. The actual file on disk is NOT deleted.

    Args:
        project_id: Project ID
        name: Document name in Neo4j

    Returns:
        Confirmation message

    Example:
        >>> neo4j_delete_doc(project_id=1, name="cfd711e3_report.pdf")
    """
    try:
        idx = _get_neo4j_idx()
        deleted = idx.delete_document(project_id, name)
        if deleted:
            return f"✅ Document '{name}' deleted from Neo4j (project {project_id})."
        else:
            return f"❌ Document '{name}' not found in Neo4j (project {project_id})."
    except Exception as e:
        return f"❌ Error deleting document: {e}"


# =============================================================================
# DocIndex Tools (Vectorless RAG)
# =============================================================================


# =============================================================================
# Cluster: docindex (moved verbatim from tools/native_tools.py)
# =============================================================================

_DOC_INDEX_BASE = None


def _get_doc_index_base() -> str:
    """Get the doc_index workspace base path."""
    global _DOC_INDEX_BASE
    if _DOC_INDEX_BASE is None:
        try:
            # Follow the env-configurable workspace root (WORKSPACE_BASE_DIR).
            from services.workspace_manager import get_workspace_manager
            default_base = str(get_workspace_manager().base_dir / "default")
        except Exception:
            default_base = os.path.join(
                os.path.dirname(os.path.dirname(__file__)), "outputs", "default"
            )
        _DOC_INDEX_BASE = os.environ.get("DOC_INDEX_BASE", default_base)
    return _DOC_INDEX_BASE


def _get_doc_client():
    """Get a DocIndexClient for the current workspace."""
    from services.doc_index_service import DocIndexClient
    return DocIndexClient(_get_doc_index_base())


def doc_index_list(workspace: Optional[str] = None) -> str:
    """
    用我：列出某项目里可做页级检索的文档。
    别用我：本账号上传文档用 rag_search。

    List all indexed documents with metadata.

    Uses GraphIndex-style vectorless retrieval — no embeddings, no chunking.
    Returns document names, types, and page counts.

    Args:
        workspace: Optional override for the doc_index workspace path
    """
    try:
        if workspace:
            from services.doc_index_service import DocIndexClient
            client = DocIndexClient(workspace)
        else:
            client = _get_doc_client()

        docs = client.list_all()
        if not docs:
            return "No documents indexed yet."

        lines = ["## Indexed Documents", ""]
        for doc_id, meta in docs.items():
            lines.append(f"- **{meta.get('doc_name', 'Unknown')}** ({meta.get('type', '?')})")
            lines.append(f"  ID: `{doc_id}`")
            lines.append(f"  Pages: {meta.get('page_count', 0)}")
            lines.append("")
        return "\n".join(lines)
    except Exception as e:
        return f"Error listing documents: {e}"


def doc_index_structure(doc_id: str, workspace: Optional[str] = None) -> str:
    """
    Get the table-of-contents tree structure for a document.

    Returns the document's heading hierarchy with page numbers (no body text).
    Use this to navigate to the right section before reading page content.

    Args:
        doc_id: The document ID (from doc_index_list)
        workspace: Optional override for the doc_index workspace path
    """
    try:
        if workspace:
            from services.doc_index_service import DocIndexClient
            client = DocIndexClient(workspace)
        else:
            client = _get_doc_client()

        doc_meta = client.get_document(doc_id)
        if "error" in doc_meta:
            return doc_meta["error"]

        structure = client.get_document_structure(doc_id)
        if not structure:
            return f"Document '{doc_meta.get('doc_name', doc_id)}' has no TOC structure. Use doc_index_pages to read content directly."

        def _format_tree(nodes, indent=0):
            lines = []
            for n in nodes:
                title = n.get("title", "")
                page = n.get("page", n.get("line", ""))
                prefix = "  " * indent + "- "
                page_str = f" (p.{page})" if page else ""
                lines.append(f"{prefix}**{title}**{page_str}")
                children = n.get("children", [])
                if children:
                    lines.extend(_format_tree(children, indent + 1))
            return lines

        result = [f"## Structure: {doc_meta.get('doc_name', 'Document')}"]
        result.extend(_format_tree(structure))
        return "\n".join(result)

    except Exception as e:
        return f"Error getting document structure: {e}"


def doc_index_pages(doc_id: str, pages: str, workspace: Optional[str] = None) -> str:
    """
    用我：按 doc_id 取指定页范围的内容。
    别用我：读本地文件用 read_file。

    Get the full content of specific pages from a document.

    Args:
        doc_id: The document ID (from doc_index_list)
        pages: Page numbers to retrieve. Examples: '5-7' (range), '3,8' (specific), '12' (single).
               Use '1-3' to read the first few pages (often contains the table of contents).
        workspace: Optional override for the doc_index workspace path
    """
    try:
        if workspace:
            from services.doc_index_service import DocIndexClient
            client = DocIndexClient(workspace)
        else:
            client = _get_doc_client()

        doc_meta = client.get_document(doc_id)
        if "error" in doc_meta:
            return doc_meta["error"]

        content_list = client.get_page_content(doc_id, pages)
        if not content_list:
            return f"No content found for pages: {pages}"

        result = [f"## Content: {doc_meta.get('doc_name', 'Document')} (pages {pages})", ""]
        for entry in content_list:
            page_num = entry.get("page", "?")
            text = entry.get("content", "")
            result.append(f"--- Page {page_num} ---")
            result.append(text)
            result.append("")

        return "\n".join(result)
    except Exception as e:
        return f"Error getting page content: {e}"


# Convert to StructuredTools
_doc_index_list_tool = StructuredTool.from_function(
    func=doc_index_list,
    name="doc_index_list",
    description="List all indexed documents with metadata. Uses vectorless RAG (no embeddings, no chunking). Returns document names, types, and page counts.",
)
_doc_index_structure_tool = StructuredTool.from_function(
    func=doc_index_structure,
    name="doc_index_structure",
    description="Get the table-of-contents tree structure for a document (headings with page numbers, no body text). Use this to navigate before reading pages.",
)
_doc_index_pages_tool = StructuredTool.from_function(
    func=doc_index_pages,
    name="doc_index_pages",
    description="Get the full content of specific pages from a document. Specify pages as ranges like '5-7', specific pages like '3,8', or a single page like '12'.",
)


# =============================================================================
# GraphIndex Tools (vectorless RAG for PDF Chat)
# =============================================================================

# GraphIndex tools — doc scope filter and default project_id.
# Set by the chat route before calling the agent when the user has
# selected specific docs. None = all docs visible.
# Chat-scoped doc filter for graphindex tools. Stored in ContextVars (not
# module globals) so concurrent chats/requests can't leak scope into each other
# — each request task carries its own value, and asyncio propagates the context
# into worker threads (asyncio.to_thread) automatically.
_GRAPHINDEX_DOC_SCOPE: ContextVar = ContextVar("_GRAPHINDEX_DOC_SCOPE", default=None)
_GRAPHINDEX_PROJECT_ID: ContextVar = ContextVar("_GRAPHINDEX_PROJECT_ID", default=None)


# =============================================================================
# Cluster: graphindex (moved verbatim from tools/native_tools.py)
# =============================================================================

def set_graphindex_doc_scope(scope: Optional[List[str]], project_id: Optional[int] = None) -> None:
    """Set the doc scope filter for graphindex tools. Pass None for 'all'.

    Stored per-request via ContextVar: each chat request gets its own scope,
    so concurrent requests can't cross-contaminate each other's filters.
    """
    _GRAPHINDEX_DOC_SCOPE.set(scope)
    _GRAPHINDEX_PROJECT_ID.set(project_id)


def _get_project_id() -> Optional[int]:
    """Get the current project ID from the request-scoped var (set during agent execution)."""
    pid = _GRAPHINDEX_PROJECT_ID.get()
    if pid is not None:
        return pid
    pid = os.environ.get("GRAPHINDEX_PROJECT_ID")
    if pid:
        try:
            return int(pid)
        except (ValueError, TypeError):
            return None
    return None


# Note: the demo 'print_hello' custom tool was removed (tools audit).
# See backend/create_print_hello_tool.py for how it was registered.
# The native implementation was removed to keep a single source of truth.


def graphindex_search(query: str, project_id: Optional[int] = None) -> str:
    """
    用我：在某个项目的整本文档上做结构化检索（PageIndex 树，返回上下文 id）。
    别用我：本账号上传的单个文档用 rag_search；只取某一页用 doc_index_pages。
Search project documents using GraphIndex vector matching.

    Uses the canonical Phase 9 graphindex modules (learning.phase9.graphindex):
      - Neo4jDocumentIndex.find_best_document for vector-based document matching

    Returns matching documents with name, type, domain, and supporting list.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided. Either pass project_id "
                "explicitly or set the GRAPHINDEX_PROJECT_ID env var.")

    try:
        from learning.phase9.graphindex.index_build import Neo4jDocumentIndex  # noqa: E402

        idx = Neo4jDocumentIndex(
            base_url=NEO4J_HTTP_URL,
            username=NEO4J_HTTP_USER,
            password=NEO4J_HTTP_PASSWORD,
        )
        idx.ensure_constraints()

        # Check if documents exist
        docs = idx.list_documents(project_id=project_id)
        if not docs:
            pg_result = _search_pg_fallback(query, project_id)
            if pg_result:
                return pg_result
            return f"No documents found matching '{query}' in project {project_id}."

        best = idx.find_best_document(
            project_id=project_id,
            query=query,
            scope=_GRAPHINDEX_DOC_SCOPE.get(),
        )
        if best is None:
            return (f"No documents found matching '{query}' in project {project_id}.")

        lines = [
            f"## GraphIndex Search Results for: '{query}'",
            "",
            f"_matching: vector (enrichment metadata)_",
            "",
            f"**[1] {best.name}** (BEST MATCH)",
            f"    about: {best.what_this_document_is_about[:200] if best.what_this_document_is_about else '(none)'}",
            f"    supports: {(best.supported_queries or [])[:5]}",
            "",
        ]
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error searching GraphIndex: {e}"


def graphindex_load(context_doc_id: int, max_chars: int = 10_000_000) -> str:
    """
    用我：按 graphindex_search 给的 context_doc_id 取回文档正文。
    别用我：普通文件用 read_file。
Load the full content of a document by its context_doc_id.

    Uses the canonical Phase 9 graphindex modules:
      1. Lookup ContextDocument from DB by context_doc_id
      2. Read full text via route._read_doc_text

    Args:
        context_doc_id: The document's context_doc_id (from graphindex_search results).
        max_chars: Hard cap on returned characters (default 10M = no cap).
    """
    try:
        from db.database import SessionLocal
        from models.core import ContextDocument

        db = SessionLocal()
        try:
            context_doc = db.query(ContextDocument).filter(
                ContextDocument.id == context_doc_id
            ).first()
        finally:
            db.close()

        if not context_doc:
            return f"❌ Document with context_doc_id={context_doc_id} not found in either Postgres or Neo4j."

        # Deterministic scope enforcement — refuse to load docs outside scope.
        doc_scope = _GRAPHINDEX_DOC_SCOPE.get()
        if doc_scope is not None:
            if context_doc.filename not in doc_scope:
                return (f"SCOPE_ERROR: Document '{context_doc.filename}' is not in the "
                        f"current chat scope. Only the following docs are visible to "
                        f"this chat: {', '.join(doc_scope)}. "
                        f"Search again within the selected scope, or ask the user to "
                        f"clear the scope filter.")

        from learning.phase9.graphindex.index_build import load_document_content  # noqa: E402
        full_content = load_document_content(context_doc.file_path or "")
        if not full_content:
            return (f"❌ Could not extract text from {context_doc.filename} "
                    f"(file_path={context_doc.file_path})")

        # Honor the caller's character budget — the full doc is no longer dumped
        # unconditionally (previously max_chars was a dead parameter).
        if len(full_content) > max_chars:
            full_content = full_content[:max_chars] + (
                f"\n\n[...truncated at {max_chars} chars — original length "
                f"{len(full_content):,}...]")

        return (f"## Document: {context_doc.filename}\n"
                f"Source: GraphIndex (Phase 9 read path)\n"
                f"Pages: {full_content.count('--- Page ')}\n"
                f"Total characters: {len(full_content):,}\n\n"
                f"--- Document Content ---\n"
                f"{full_content}\n--- End of Document ---\n")
    except Exception as e:
        return f"❌ Error loading document {context_doc_id}: {e}"


# ---------------------------------------------------------------------------
# PostgreSQL fallback — when Neo4j hasn't been enriched yet (upload still
# indexing), query ContextDocument directly from Postgres + read from disk.
# This lets the user chat about a just-uploaded doc while Neo4j indexing
# runs in the background.
# ---------------------------------------------------------------------------
def _list_docs_from_pg(project_id: int) -> list:
    """Query ContextDocument from PostgreSQL as a fallback catalog.

    Returns list of dicts with keys: name, about, id, file_path, filename.
    """
    try:
        from db.database import SessionLocal
        from models.core import ContextDocument

        db = SessionLocal()
        try:
            docs = db.query(ContextDocument).filter(
                ContextDocument.project_id == project_id,
            ).all()
            return [
                {
                    "name": d.filename or f"doc_{d.id}",
                    "about": d.description or "(no description yet — indexing in progress)",
                    "id": d.id,
                    "file_path": d.file_path or "",
                    "filename": d.filename or f"doc_{d.id}",
                }
                for d in docs
            ]
        finally:
            db.close()
    except Exception:
        return []


def _search_pg_fallback(query: str, project_id: int) -> str:
    """Fallback search: list ContextDocuments from PostgreSQL and match
    by filename. Returns a formatted result string the agent can use."""
    docs = _list_docs_from_pg(project_id)
    if not docs:
        return ""

    # Simple match: find docs whose filename contains query keywords
    keywords = query.lower().split()
    matched = []
    for d in docs:
        name_lower = d["name"].lower()
        score = sum(1 for kw in keywords if kw in name_lower)
        if score > 0:
            matched.append((score, d))

    matched.sort(key=lambda x: -x[0])

    # If nothing matched by keyword, return the first few docs as suggestions
    if not matched:
        lines = [
            f"No exact match for '{query}' — showing {min(len(docs), 5)}"
            f" most recently uploaded docs:",
            "",
        ]
        for d in docs[:5]:
            lines.append(f"**{d['name']}** (id={d['id']}, {d['about'][:60]})")
        lines.append("")
        lines.append("Use `graphindex_load` with the `id` to read a document.")
        return "\n".join(lines)

    lines = [
        f"## GraphIndex Search Results for: '{query}' (PostgreSQL fallback — Neo4j enrichment may still be in progress)",
        "",
    ]
    for i, (score, d) in enumerate(matched, 1):
        label = "PRIMARY" if i == 1 else "SUPPORTING"
        lines.append(f"**[{i}] {d['name']}** ({label})")
        lines.append(f"   - Context Doc ID: {d['id']}")
        lines.append(f"   - {d['about']}")
        lines.append("")

    lines.append("Use `graphindex_load(id)` to read the full content.")
    return "\n".join(lines)


# --- Phase 9 helpers -------------------------------------------------------

def graphindex_list_docs(project_id: Optional[int] = None) -> str:
    """List all documents available in the project.

    First tries Neo4j (``learning.phase9.graphindex.route.fetch_catalog``).
    If empty (indexing still in progress), falls back to PostgreSQL
    ContextDocument table.

    Args:
        project_id: Optional project ID. If not provided, uses the
            current project (from GRAPHINDEX_PROJECT_ID env var).
            Returns an error if neither is set.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided. Either pass project_id "
                "explicitly or set the GRAPHINDEX_PROJECT_ID env var.")

    try:
        from learning.phase9.graphindex.route import fetch_catalog  # noqa: E402
        from learning.phase9.graphindex.index_build import Neo4jDocumentIndex  # noqa: E402

        idx = Neo4jDocumentIndex(
            base_url=NEO4J_HTTP_URL,
            username=NEO4J_HTTP_USER,
            password=NEO4J_HTTP_PASSWORD,
        )
        idx.ensure_constraints()
        rows = fetch_catalog(idx, project_id, doc_scope=_GRAPHINDEX_DOC_SCOPE.get() or "all")

        if not rows:
            # Fallback: PostgreSQL ContextDocuments (not yet Neo4j-indexed)
            pg_docs = _list_docs_from_pg(project_id)
            if not pg_docs:
                return f"No documents in project {project_id}."
            rows = pg_docs

        lines = [f"## Documents in project {project_id} ({len(rows)} total)", ""]
        for i, r in enumerate(rows, 1):
            about = (r.get("about") or r.get("description") or "(no enrichment)")[:80]
            lines.append(f"**[{i}] {r['name']}**")
            lines.append(f"   {about}…")
            lines.append("")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error listing docs: {e}"


def graphindex_multi_doc_load(query: str, project_id: Optional[int] = None) -> str:
    """One-shot: route a query to the best document, then load its full text.

    Uses GraphIndex vector matching (find_best_document) + load_doc_context.

    The LLM is expected to call this tool with a fresh query for each
    user turn. If the loaded doc's content doesn't actually answer the
    question, the LLM should call `graphindex_search` again to re-route
    to a different in-scope document before answering.

    Args:
        query: Natural language query (e.g., "compare Nike strategy with industry trends")
        project_id: Optional project ID. Uses GRAPHINDEX_PROJECT_ID env var if not set.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided. Either pass project_id "
                "explicitly or set the GRAPHINDEX_PROJECT_ID env var.")

    try:
        from learning.phase9.graphindex.index_build import load_doc_context  # noqa: E402
        from learning.phase9.graphindex.index_build import Neo4jDocumentIndex  # noqa: E402

        idx = Neo4jDocumentIndex(
            base_url=NEO4J_HTTP_URL,
            username=NEO4J_HTTP_USER,
            password=NEO4J_HTTP_PASSWORD,
        )
        idx.ensure_constraints()
        docs = idx.list_documents(project_id=project_id)
        if not docs:
            return f"No documents in project {project_id}."

        best = idx.find_best_document(
            project_id=project_id,
            query=query,
            scope=_GRAPHINDEX_DOC_SCOPE.get(),
        )
        if best is None:
            return f"No document matched '{query}'."

        context = load_doc_context(idx, project_id, [best.name])
        header = (
            f"## Multi-doc context for: '{query}'\n"
            f"primary: {best.name}\n"
        )
        return header + context
    except Exception as e:
        return f"❌ Error in multi-doc load: {e}"


def _run_capturing_stdout(fn, *args, **kwargs):
    """Run a function and capture its stdout.

    Some cmd_* functions print reports to stdout. We redirect stdout
    into a buffer so the result shows in the agent's tool output.
    """
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args, **kwargs)
    return rc, buf.getvalue().rstrip()


def _make_neo4j_index():
    """Create a Neo4jDocumentIndex from env vars."""
    from learning.phase9.graphindex.index_build import Neo4jDocumentIndex
    idx = Neo4jDocumentIndex(
        base_url=NEO4J_HTTP_URL,
        username=NEO4J_HTTP_USER,
        password=NEO4J_HTTP_PASSWORD,
    )
    idx.ensure_constraints()
    return idx


def graphindex_rebuild_one(name: str, project_id: Optional[int] = None) -> str:
    """Re-enrich ONE existing document in the graphindex.

    Uses ``learning.phase9.graphindex.index_build.cmd_rebuild_one``.

    Args:
        name: Exact document filename (use graphindex_list_docs to find names).
        project_id: Optional project ID.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided.")

    try:
        from learning.phase9.graphindex.index_build import cmd_rebuild_one, make_llm
        idx = _make_neo4j_index()
        llm = make_llm()
        rc, captured = _run_capturing_stdout(cmd_rebuild_one, idx, llm, name, project_id=project_id)
        return captured or f"## Rebuild one: {name}\nreturn code: {rc}"
    except Exception as e:
        return f"❌ Error rebuilding {name}: {e}"


def graphindex_ingest(file_path: str, project_id: Optional[int] = None,
                      target_dir: Optional[str] = None) -> str:
    """Ingest a file into the graphindex: hash → dedup → enrich → upsert.

    Uses ``learning.phase9.graphindex.index_build.cmd_ingest``.

    Args:
        file_path: Absolute path to the file on disk.
        project_id: Optional project ID.
        target_dir: Optional override for the target directory.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided.")

    try:
        from learning.phase9.graphindex.index_build import cmd_ingest, make_llm
        idx = _make_neo4j_index()
        llm = make_llm()
        rc, captured = _run_capturing_stdout(cmd_ingest, idx, llm, file_path,
                                              target_dir=target_dir, project_id=project_id)
        return captured or f"## Ingest: {file_path}\nreturn code: {rc}"
    except Exception as e:
        return f"❌ Error ingesting {file_path}: {e}"


def graphindex_rebuild_project(project_id: Optional[int] = None) -> str:
    """Re-enrich EVERY document in the project.

    Uses ``learning.phase9.graphindex.index_build.cmd_rebuild_project``.
    WARNING: slow! ~15s per document.

    Args:
        project_id: Optional project ID.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided.")

    try:
        from learning.phase9.graphindex.index_build import cmd_rebuild_project, make_llm
        idx = _make_neo4j_index()
        llm = make_llm()
        rc, captured = _run_capturing_stdout(cmd_rebuild_project, idx, llm, project_id=project_id)
        return captured or f"## Rebuild project (project_id={project_id})\nreturn code: {rc}"
    except Exception as e:
        return f"❌ Error rebuilding project {project_id}: {e}"


def graphindex_show(name: str, project_id: Optional[int] = None) -> str:
    """Show one document's metadata from Neo4j.

    Uses ``learning.phase9.graphindex.index_build.cmd_show``.

    Args:
        name: Exact document filename.
        project_id: Optional project ID.
    """
    # Request-scoped override (set by the chat route) takes precedence over the
    # LLM-provided arg.
    pid_override = _GRAPHINDEX_PROJECT_ID.get()
    if pid_override is not None:
        project_id = pid_override
    elif not project_id:
        project_id = _get_project_id()
    if not project_id:
        return ("ERROR: no project_id provided.")

    try:
        from learning.phase9.graphindex.index_build import cmd_show
        idx = _make_neo4j_index()
        rc, captured = _run_capturing_stdout(cmd_show, idx, name, project_id=project_id)
        # cmd_show returns () → but it's used for its print output
        return captured or f"## Show: {name}\nreturn code: {rc}"
    except Exception as e:
        return f"❌ Error showing {name}: {e}"


# StructuredTool wrappers
# Note: _print_hello_tool removed — print_hello is now a custom tool (DB-backed).
# Note: _graphindex_rebuild_one_tool, _graphindex_ingest_tool,
#       _graphindex_rebuild_project_tool, _graphindex_show_tool removed —
#       these tools have been moved to custom tools (DB-backed, editable in UI).
_graphindex_search_tool = StructuredTool.from_function(
    func=graphindex_search,
    name="graphindex_search",
    description="Search project documents using GraphIndex vector matching. When a scope is active (user selected docs in sidebar), only in-scope documents are searchable and loadable. Returns matching documents with context_doc_id, name, type, page count, and supporting list. Use context_doc_id with graphindex_load to get full content.",
)
_graphindex_load_tool = StructuredTool.from_function(
    func=graphindex_load,
    name="graphindex_load",
    description="Load the full content of a document by its context_doc_id (obtained from graphindex_search). Returns the complete document text for the agent to read. Respects scope — refuses to load docs outside the current chat scope.",
)
_graphindex_list_docs_tool = StructuredTool.from_function(
    func=graphindex_list_docs,
    name="graphindex_list_docs",
    description="List all documents in the project with their about-preview. Use this to discover what docs exist before calling graphindex_search.",
)
_graphindex_multi_doc_load_tool = StructuredTool.from_function(
    func=graphindex_multi_doc_load,
    name="graphindex_multi_doc_load",
    description="One-shot: route a query to the best primary document, then load primary + 0-3 supporting documents as a combined context string. Equivalent to calling graphindex_search + multiple graphindex_load in one step.",
)

# Note: _graphindex_rebuild_one_tool, _graphindex_ingest_tool,
# _graphindex_rebuild_project_tool, _graphindex_show_tool removed —
# these are now custom tools (DB-backed, editable in Studio UI).


# =============================================================================
# TODO management tools — vendored from notebook 2.1_todo.ipynb cells 5 + 13
# =============================================================================
# Two tools that mirror the notebook's ``write_todos`` / ``read_todos`` pair
# from ``deep_agent_0530/src/deep_agents_from_scratch/todo_tools.py``. Bound as
# native tools (not via langchain's TodoListMiddleware) so the agent gets
# BOTH tools — the library's TodoListMiddleware only ships write_todos.


# =============================================================================
# Cluster: sql_data (moved verbatim from tools/native_tools.py)
# =============================================================================

import sqlite3 as _sqlite3
import csv as _csv
import io as _io
import os as _os
import re as _re

TOOL_SQLITE_EXECUTE_DESCRIPTION = """Execute a read-only SQL query on a SQLite database.

IMPORTANT: Only SELECT queries are allowed. DDL/DML statements are blocked.

Use cases:
- Validate generated SQL against mock data
- Explore database schema (.tables, PRAGMA table_info)
- Test query correctness before production use

Args:
    sql: The SELECT SQL query to execute
    db_path: Path to a SQLite database file. If ":memory:", creates a temporary
             in-memory database. To load CSV data, use the csv_to_sqlite utility first.

Returns:
    Query results as formatted text (rows + column headers), or error message.

Examples:
    sqlite_execute("SELECT * FROM sqlite_master WHERE type='table'")
    sqlite_execute("PRAGMA table_info(orders)")
    sqlite_execute("SELECT COUNT(*) FROM customers")
"""


def _validate_sqlite_db_path(db_path: str):
    """Only ':memory:' or a file inside the workspace sandbox is allowed."""
    if not db_path or db_path == ":memory:":
        return None
    _, err = _resolve_sandbox_path(db_path)
    return err


def sqlite_execute(sql: str, db_path: str = ":memory:") -> str:
    """
    用我：对 SQLite 文件或临时表跑只读 SQL（配 sqlite_load_csv 建表）。这是**本地临时数据**的路径
    （CSV 试算、一次性表格），不是数据库：真库用 `db_query_agent` / `db_describe`（任意 PostgreSQL 库），
    建库用 `db_build_from_file`。
    别用我：查平台库用 pg_query。

    Execute a read-only SQL query on a SQLite database.

    Useful for the sql-skill-generator agent to validate generated SQL queries
    against mock data before saving them as few-shot examples in a skill.

    Args:
        sql: SELECT SQL query to execute.
        db_path: Path to SQLite DB file or ":memory:" (default).

    Returns:
        Formatted query results or error message.
    """
    # Safety: block all non-SELECT statements
    sql_stripped = sql.strip().strip(";").strip()
    sql_lower = sql_stripped.lower()

    # 'pragma' used to be whitelisted out of the blocked list, which made the
    # guard below dead code for PRAGMA — it is now blocked like every other
    # write verb (PRAGMA can mutate db state, e.g. PRAGMA writable_schema=ON).
    blocked_keywords = ["insert", "update", "delete", "drop", "alter",
                        "create", "replace", "truncate", "exec", "pragma"]

    first_word = sql_lower.split()[0] if sql_lower.split() else ""
    if first_word in blocked_keywords:
        return f"❌ BLOCKED: Only SELECT queries are allowed. Got: '{sql_stripped[:100]}'"
    # Reject stacked statements (e.g. "SELECT 1; DROP TABLE x") — the sub-query
    # wrapper below would otherwise only execute the first statement silently.
    if ";" in sql_stripped:
        return "❌ BLOCKED: Multiple statements are not allowed."

    err = _validate_sqlite_db_path(db_path)
    if err:
        return err

    conn = None
    try:
        conn = _sqlite3.connect(db_path)
        conn.row_factory = _sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(f"SELECT * FROM ({sql_stripped}) LIMIT 200")
        rows = cursor.fetchall()
        col_names = [desc[0] for desc in cursor.description] if cursor.description else []

        if not rows:
            return "✅ Query executed. No rows returned (empty result)."

        # Format output as aligned table
        widths = [len(c) for c in col_names]
        for row in rows:
            for i, val in enumerate(row):
                widths[i] = max(widths[i], len(str(val)))

        header = " | ".join(c.ljust(w) for c, w in zip(col_names, widths))
        sep = "-+-".join("-" * w for w in widths)
        body = "\n".join(
            " | ".join(str(v).ljust(w) for v, w in zip(row, widths))
            for row in rows[:50]  # Max 50 rows in output
        )

        summary = f"✅ {len(rows)} row(s) returned"
        return f"{summary}\n\n{header}\n{sep}\n{body}"

    except Exception as e:
        return f"❌ SQL Error: {e}"
    finally:
        # Always release the connection — the success paths above no longer
        # close explicitly, so an error mid-formatting can't leak it.
        if conn is not None:
            conn.close()


# ── Excel/CSV → PostgreSQL, for the table-building agents ────────────────────
# The three tools below are the in-conversation form of `scripts/load_workbook_to_postgres.py`
# and `scripts/review_db_constraints.py`. They exist because `pg_query` / `pg_list_tables` /
# the platform-level tools (`pg_*`) are bound to the PLATFORM database: before this, building a new database from
# an upload meant shelling out, which not every agent has. Each tool here must be
# self-contained (the seeder bakes this source into a DB row), so the helpers are small and
# module-level, and heavy dependencies are imported inside the function that needs them.

def _profile_dsn(ontology_key: str) -> dict:
    """The connection an ontology's own profile declares (host/port/user/password/dbname).

    An ontology may read a database that is NOT on this deployment's server — measured 2026-11-26:
    `tpch` (SF0.1) lives on :5432 under role `weiping` while the platform's own database is :5433 /
    role `langconfig`. Every db tool took `host`/`port`/`user` separately, so the agent had to
    rediscover the four values per call and twice fell back to `psycopg2` in a shell (which the
    guard refuses). The profile already declares them, so the tools take `ontology_key` and read
    the declaration — one place, no guessing, no password in the transcript.
    """
    import json
    import pathlib
    import sys as _sys

    key = (ontology_key or "").strip()
    if not key:
        return {}
    repo = pathlib.Path(__file__).resolve().parents[1]
    folder = repo / "features" / "ontology" / "profiles" / key
    settings = None
    for name in (f"{key}_settings.json", "settings.json"):
        if (folder / name).is_file():
            settings = folder / name
            break
    if settings is None:
        raise ValueError(f"no profile {key!r} under features/ontology/profiles/ — check the key")
    doc = json.loads(settings.read_text(encoding="utf-8"))
    _sys.path.insert(0, str(repo / "features" / "ontology" / "compiler"))
    import dsn as _dsn                                              # noqa: PLC0415

    return _dsn.resolved({"dsn": dict(doc.get("dsn") or {})})


def _pg_conn_kwargs(host: str = "", port: int = 0, user: str = "", dbname: str = "",
                    *, password: str = "", ontology_key: str = "") -> dict:
    """Connection kwargs: the agent's own connection → explicit argument → env → platform default.

    A password is NOT a tool argument. A tool call's arguments are the transcript, the tool log and the
    build report, so accepting one here was a second, leaky way to configure a database — the agent's
    Database section (or Settings → Databases for a shared one) is the authority, and it reaches the
    shell as PGPASSWORD. This raises rather than ignoring it, because silently dropping it would look
    like "wrong password" instead of "wrong place".

    Everything else keeps its old precedence so scripts and gates that pass host/port still work.
    """
    import os

    if password not in ("", None):
        raise ValueError(
            "a database password is not a tool argument: it would be written into the transcript. "
            "Configure it on the agent (agent editor → Database) or in Settings → Databases; the "
            "connection settings arrive in the shell as PGUSER / PGPASSWORD.")

    def pick(value, env_name, fallback):
        if value not in ("", None) and value != 0:
            return value
        return os.environ.get(env_name) or fallback

    # THE AGENT'S OWN DATABASE FIRST. `config.database` used to reach only the sandbox, so every in-process
    # tool connected as the DEPLOYMENT's role and an agent's Database setting changed nothing here (measured
    # 2026-11-25: `test_db` carried a block nothing read; it worked only because the process env has
    # POSTGRES_*). The binding is scoped to the tool call (services/agent_database.bind_run_db_env), so two
    # agents running at once cannot see each other's credentials.
    try:
        from services.agent_database import current_run_db_env

        run_env = current_run_db_env()
    except Exception:                                              # noqa: BLE001
        run_env = {}

    def pick_run(key: str):
        return run_env.get(key) or None

    kwargs = {
        "host": pick(host, "POSTGRES_HOST", "localhost") if not host else host,
        "port": int(pick(port, "POSTGRES_PORT", 5432)),
        "user": pick(user, "POSTGRES_USER", "postgres") if not user else user,
        # PGPASSWORD is what the run's own database exports (services/agent_database.py); POSTGRES_PASSWORD
        # is the platform's own server.
        "password": os.environ.get("PGPASSWORD") or os.environ.get("POSTGRES_PASSWORD") or "",
    }
    if run_env:
        # host/port/user/password from the agent's Database section; `dbname` still comes from the tool
        # argument, because one agent manages many databases.
        if not host and run_env.get("PGHOST"):
            kwargs["host"] = run_env["PGHOST"]
        if not port and run_env.get("PGPORT"):
            kwargs["port"] = int(run_env["PGPORT"])
        if not user and run_env.get("PGUSER"):
            kwargs["user"] = run_env["PGUSER"]
        if run_env.get("PGPASSWORD"):
            kwargs["password"] = run_env["PGPASSWORD"]
    if ontology_key:
        # A profile-declared server is a FACT with a home; it outranks the environment fallbacks above
        # but still loses to an explicit argument (a caller who names a host means it).
        declared = _profile_dsn(ontology_key)
        if not host and declared.get("host"):
            kwargs["host"] = declared["host"]
        if not port and declared.get("port"):
            kwargs["port"] = int(declared["port"])
        if not user and declared.get("user"):
            kwargs["user"] = declared["user"]
        if declared.get("password"):
            kwargs["password"] = declared["password"]
        dbname = dbname or declared.get("dbname") or ""
    if dbname:
        kwargs["dbname"] = dbname
    return kwargs


#: Characters that cannot survive inside a quoted Postgres identifier, plus the punctuation a
#: spreadsheet header may carry. Everything else is KEPT — including CJK.
_IDENT_BAD = r"""["'`\s,;(){}[\]<>|&^%$#@!?*=+/\\:：，。、（）【】《》「」\-]+"""


def _ident(name: str, fallback: str = "c") -> str:
    """Identifier from an arbitrary header / sheet name, CJK included.

    This used to be ASCII-only (`re.sub(r"[^0-9A-Za-z]+", "_")`), which silently renamed every
    Chinese column to `c1..cN`: a 14-column client export reached the builder as c1..c14, all
    TEXT, and the agent had to report "表头没被识别到" (measured on client/team-1's meeting export).
    The SQL layer already quotes every identifier ("厂区"), so there was never a reason to drop
    them. Only characters that would break a quoted identifier are replaced.
    """
    import re
    cleaned = re.sub(_IDENT_BAD, "_", str(name or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        return fallback
    if cleaned[0].isdigit():
        cleaned = fallback + "_" + cleaned
    return cleaned[:60]


def _infer_pg_type(values: list, name: str = "") -> str:
    """Postgres type from the values, plus the two exceptions that are silent when skipped.

    A money-named column stays NUMERIC even when every value is whole (`price` = 120, 80,
    180 is still money), and booleans stay BOOLEAN — Excel hands them over as Python bools,
    which a value-only classifier files under TEXT and turns into "True"/"False" strings.
    """
    import datetime as _dt
    import json as _json
    import re as _re
    from decimal import Decimal as _Decimal

    # Money by NAME, in both languages. The Latin list alone meant the exception never fired on the
    # column names this repo actually sees: measured 2026-11-25, `金额` with values 100/250/75 was
    # classified BIGINT and only survived because those happened to be whole — 100.5 would have been
    # NUMERIC by luck, not by rule.
    money = _re.compile(r"(amount|price|total|cost|revenue|fee|balance|tax|discount|salary|budget"
                        r"|金额|单价|总价|价格|收入|营业额|销售额|成本|费用|税|折扣|工资|预算|余额|毛利|净利|客单价)")
    iso = _re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")
    vals = [v for v in values if v is not None and not (isinstance(v, str) and v.strip() == "")]
    if not vals:
        return "TEXT"
    if all(isinstance(v, bool) for v in vals):
        return "BOOLEAN"
    # A spreadsheet exported to CSV/XLSX very often carries TRUE/FALSE as TEXT. The docstring above
    # claimed booleans "stay BOOLEAN", but that only held for real Python bools — a text column of
    # TRUE/FALSE was classified TEXT, and the skill that tells agents "布尔别建成文本" then had no way
    # to be right. Postgres casts the same literals back into a boolean column on INSERT, so the
    # classifier can accept them.
    _BOOL_TEXT = {"true", "false"}
    if all(isinstance(v, str) and v.strip().lower() in _BOOL_TEXT for v in vals):
        return "BOOLEAN"
    nums = [v for v in vals if isinstance(v, (int, float, _Decimal)) and not isinstance(v, bool)]
    if len(nums) == len(vals):
        if money.search(name or ""):
            return "NUMERIC"
        whole = all(isinstance(v, int) or float(v).is_integer() for v in nums)
        return "BIGINT" if whole else "NUMERIC"
    if all(isinstance(v, _dt.datetime) for v in vals):
        return "TIMESTAMPTZ"
    if all(isinstance(v, _dt.date) for v in vals):
        return "DATE"
    # A column that is ALMOST all dates/numbers is a date/number column with some blanks written
    # as "—" or "无" (a client export does this: 完成时间 11/3562, 实际完成时间 47/3562). Calling it
    # TEXT because 1% of cells are placeholders forces every later metric to cast.
    def _dt_of(text):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return _dt.datetime.strptime(str(text).strip(), fmt)
            except (ValueError, TypeError):
                return None
        return None

    parsed_all = [_dt_of(v) for v in vals]
    hit = [d for d in parsed_all if d]
    if hit and len(hit) >= 0.95 * len(vals):
        date_only = all(d.hour == 0 and d.minute == 0 and d.second == 0 for d in hit)
        return "DATE" if date_only else "TIMESTAMPTZ"

    def _num_of(text):
        try:
            return _Decimal(str(text).strip())
        except Exception:          # InvalidOperation is not in this function's import scope
            return None

    nums_all = [_num_of(v) for v in vals]
    num_hit = [n for n in nums_all if n is not None]
    if num_hit and len(num_hit) >= 0.95 * len(vals):
        if money.search(name or ""):
            return "NUMERIC"
        whole = all(n == n.to_integral_value() for n in num_hit)
        return "BIGINT" if whole else "NUMERIC"

    if all(isinstance(v, str) for v in vals):
        if all(iso.match(v.strip()) for v in vals):
            return "TIMESTAMPTZ"
        # A .csv gives EVERY cell as a string, so "all values are str" cannot mean "TEXT": the
        # 序号 column is '1','2','3' and 日期 is '2026-01-03 00:00:00'. Without parsing, an imported
        # CSV is all-TEXT and every later metric needs a cast (measured on client/team-1's export).
        def _as_dt(text: str):
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    return _dt.datetime.strptime(text.strip(), fmt)
                except ValueError:
                    continue
            return None

        parsed = [_as_dt(v) for v in vals]
        if all(parsed):
            date_only = all(d.hour == 0 and d.minute == 0 and d.second == 0 for d in parsed)
            return "DATE" if date_only else "TIMESTAMPTZ"
        if all(_re.fullmatch(r"[+-]?\d+", v.strip() or "x") for v in vals):
            return "BIGINT"
        if all(_re.fullmatch(r"[+-]?\d*\.?\d+", v.strip() or "x") for v in vals):
            return "NUMERIC" if money.search(name or "") else "NUMERIC"
        if all(v.strip().startswith(("{", "[")) for v in vals):
            try:
                for v in vals[:50]:
                    _json.loads(v)
                return "JSONB"
            except Exception:
                return "TEXT"
    return "TEXT"


def _coerce_pg_value(value, pg_type: str):
    """Cell → value psycopg2 accepts for `pg_type`; a value that does not fit becomes NULL."""
    import datetime as _dt
    import json as _json
    from decimal import Decimal as _Decimal, InvalidOperation

    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    try:
        if pg_type == "TEXT":
            return value if isinstance(value, str) else str(value)
        if pg_type == "BOOLEAN":
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in ("true", "t", "1", "yes", "y"):
                return True
            if text in ("false", "f", "0", "no", "n"):
                return False
            return None
        if pg_type == "BIGINT":
            return int(_Decimal(str(value).strip()))
        if pg_type == "NUMERIC":
            return _Decimal(str(value).strip())
        if pg_type in ("TIMESTAMPTZ", "TIMESTAMP", "DATE"):
            if isinstance(value, _dt.datetime):
                return value
            text = str(value).strip()
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    return _dt.datetime.strptime(text, fmt)
                except ValueError:
                    continue
            return None            # "—" / "无" is a blank written by a person, not a date
        if pg_type == "JSONB":
            return value if isinstance(value, str) else _json.dumps(value, ensure_ascii=False)
        return value
    except (InvalidOperation, ValueError, TypeError):
        return None


def _column_names(headers, sheet_name: str = "") -> tuple[list, list]:
    """(cols, warnings) — the ONE naming rule for a header row.

    Planner, builder and verifier all call this. They used to each have their own copy, and the
    copies drifted: the build normalised `时长_(分钟)` to `时长_分钟` and gave empty headers the
    positional names `c2..`, while the verifier compared the file's raw header text — so a
    byte-perfect load of client/team-1's 3562-row export verified as `0/3562 一致的整行` and the
    agent had to declare a `renames=` that was not a rename. One function, one behaviour.
    """
    cols, seen = [], {}
    warnings = []
    for i, header in enumerate(headers, start=1):
        base = _ident(header, fallback=f"c{i}")
        if not str(header).strip():
            warnings.append(f"[{sheet_name}] 第 {i} 列没有表头，已命名为 {base} —— 请确认这是不是该丢的列")
        elif base.startswith("c") and base[1:].isdigit() and str(header).strip() != base:
            warnings.append(f"[{sheet_name}] 第 {i} 列表头 {header!r} 无法用作列名，已命名为 {base} —— 名字丢了，请确认")
        if base in seen:
            warnings.append(f"[{sheet_name}] 表头 {header!r} 重复，第二列起加后缀（{base}_2 …）")
        seen[base] = seen.get(base, 0) + 1
        cols.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    return cols, warnings


def _plan_from_file(path, sheets: dict) -> tuple[list, list]:
    """(tables, warnings) — what WOULD be built, in the order a human should read it."""
    tables, warnings = [], []
    for sheet_name, (headers, body) in sheets.items():
        cols, col_warnings = _column_names(headers, sheet_name)
        warnings += col_warnings
        types = [_infer_pg_type([r[i] if i < len(r) else None for r in body], name=cols[i])
                 for i in range(len(cols))]
        table = _ident(sheet_name, fallback="sheet")
        tables.append({"sheet": sheet_name, "table": table, "cols": cols, "types": types,
                       "rows": len(body), "sample": body[:2]})
        if len(body) <= 1:
            warnings.append(f"[{sheet_name}] 只有 {len(body)} 行数据 —— 是不是表头/口径搞错了？")
        for col, pg in zip(cols, types):
            if pg == "NUMERIC":
                warnings.append(f"[{sheet_name}] {col} 推断成 NUMERIC（看起来是金额/汇总额）—— 确认它确实是数值")
            if pg == "BOOLEAN":
                warnings.append(f"[{sheet_name}] {col} 推断成 BOOLEAN —— 确认它不是 0/1 编码的分类")
            if pg == "TEXT":
                filled = sum(1 for r in body for i, c in enumerate(r) if cols[i] == col and c not in (None, ""))
                if filled and filled < len(body) * 0.5:
                    warnings.append(f"[{sheet_name}] {col} 一半以上是空 —— 可能选错了列或表头错位")
    return tables, warnings


def _format_plan(path, db_name: str, tables: list, warnings: list) -> str:
    out = [f"# 方案（还没有建库）：{path.name} → {db_name}"]
    for t in tables:
        out.append(f"\n## sheet「{t['sheet']}」→ 表 {t['table']}   ({t['rows']} 行)")
        out += [f"  - {c:<22} {pg}" for c, pg in zip(t["cols"], t["types"])]
        if t["sample"]:
            out.append(f"  样例: {t['sample'][0]}")
    if warnings:
        out.append("\n## 需要你确认的点")
        out += [f"  ! {w}" for w in warnings]
    else:
        out.append("\n## 结构上没有发现问题（表头完整、列名唯一、类型明确）")
    out.append("\n确认以上映射后再建库：用同样的参数再调用一次，带 confirm=true。"
               "如果映射不对，先改文件或告诉我要跳过哪些 sheet —— 不要建了再删。")
    return "\n".join(out)


@tool
def db_rename_column(db_name: str, table: str, column: str, new_name: str, confirm: bool = False,
                     host: str = "", port: int = 0, user: str = "",
                     schema_name: str = "public") -> str:
    """
    用我：把一列改成能表达它真实含义的名字（例如 `sold_at` 其实是门店 id → `store_id`），改完再 `db_review(apply=true)`
          就能自动建出那条外键，仪表盘的维度链也会多一层。
    别用我：改名之外的结构变更（改类型、拆表）——那属于迁移，不属于这里。

    Rename a column, so a misnamed reference becomes a discoverable one. Two phases like the rest:

      * `confirm=False` → reports what the rename touches: the column's type, null count, whether
        it is part of the primary key or a foreign key, how many distinct values it holds, and
        whether the new name follows the `*_id` convention that lets `db_review` infer the FK.
      * `confirm=True` → runs `ALTER TABLE … RENAME COLUMN …` (one statement, same type, no data
        movement) and tells you to re-run `db_review(apply=true)`.

    Refuses a non-ASCII new name, a name that already exists, and a rename of a primary-key or
    foreign-key column (those are referenced elsewhere; renaming them is a migration, not a fix).

    Args:
        db_name: database
        table: table holding the column
        column: current name
        new_name: lower_snake_case ASCII target name (prefer `<target_table>_id`)
        confirm: set true only after the user agreed to the preview
        host/port/user: target server (empty = the platform's own server). A credential is NOT an argument — it arrives as PGPASSWORD from the agent's own Database configuration
        schema_name: schema (default public)
    """
    import re

    import psycopg2

    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,58}", new_name or ""):
        return f"Error: new_name {new_name!r} must be lower_snake_case ASCII"

    try:
        target = _pg_conn_kwargs(host, port, user, dbname=db_name, ontology_key=ontology_key)
    except ValueError as exc:
        return f"Error: {exc}"
    try:
        conn = psycopg2.connect(**target)
    except Exception as exc:                                   # noqa: BLE001
        return f"Error: cannot connect to {db_name}: {exc}"
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute("""select data_type, is_nullable from information_schema.columns
                        where table_schema=%s and table_name=%s and column_name=%s""",
                    (schema_name, table, column))
        row = cur.fetchone()
        if not row:
            return f"Error: {schema_name}.{table}.{column} does not exist"
        dtype, nullable = row
        cur.execute(f'select count(*) from "{schema_name}"."{table}"')
        total = cur.fetchone()[0]
        cur.execute(f'select count(*) from "{schema_name}"."{table}" where "{column}" is null')
        nulls = cur.fetchone()[0]
        cur.execute(f'select count(distinct "{column}") from "{schema_name}"."{table}"')
        distinct = cur.fetchone()[0]
        cur.execute("""select count(*) from information_schema.columns
                        where table_schema=%s and table_name=%s and column_name=%s""",
                    (schema_name, table, new_name))
        if cur.fetchone()[0]:
            return f"Error: {table}.{new_name} already exists"
        cur.execute("""select conname, contype from pg_constraint
                        where conrelid = (%s)::regclass
                          and (contype in ('p','f'))
                          and (%s) = any (
                              select a.attname from pg_attribute a
                               where a.attrelid = conrelid and a.attnum = any(conkey))""",
                    (f'"{schema_name}"."{table}"', column))
        keyed = cur.fetchall()

        preview = [
            f"改名预览：{schema_name}.{table}.{column} → {new_name}",
            f"  类型 {dtype}，可空={nullable}；{total} 行，{nulls} 行为空，{distinct} 个不同值",
            f"  新名字符合 *_id 约定：{'是' if new_name.endswith('_id') else '否（外键推不出来，建议 <目标表>_id）'}",
        ]
        if keyed:
            preview.append("  该列参与主键/外键：" + "、".join(f"{n}({t})" for n, t in keyed)
                           + " —— 改名属于迁移，这里拒绝")
            return "\n".join(preview)
        if not confirm:
            preview.append("确认后调用 db_rename_column(..., confirm=true)；然后再跑 db_review(apply=true) 建外键。")
            return "\n".join(preview)

        # DDL 只有一条路：services/db_admin。它带单语句、服务器级动词、平台库这些守卫，
        # 而这里原先直接 cur.execute，等于给 DDL 开了第二个没有守卫的门。
        from services import db_admin
        stmt = f'ALTER TABLE "{schema_name}"."{table}" RENAME COLUMN "{column}" TO "{new_name}"'
        try:
            db_admin.execute(db_name, stmt, confirm=True)
        except db_admin.DbAdminError as exc:
            return "\n".join(preview + [f"  REFUSED：{exc}"])
        preview.append(f"  已改名。下一步：db_review(db_name='{db_name}', apply=true) —— 新名字能让外键自动建上。")
        return "\n".join(preview)
    finally:
        conn.close()


@tool
def pii_curate(path: str = "", out: str = "", limit: int = 0, dry_run: bool = False) -> str:
    """跑一次**确定性清洗**并把门禁结论一起交回来。

    用它：给了一批原始语料（同一目录下的 txt/docx/pdf），要一次性掩掉姓名/证件/联系方式、剥掉照片、
    把地址与薪资降到判定粒度。它就是 `scripts/talent/curate_cv.py`，不是另一份实现 —— 清洗只有一份代码。

    别用它：只想知道"还剩什么"用 `pii_scan`；`pii_curate` 会**写文件**（masked 语料 + vault），
    而 vault 永远在工作区之外、只有 owner 能开。

    安全边界（越界直接拒绝，不是警告）：
      · `path` 必须在允许根内；`pii_vault/` 一律拒绝
      · 输出默认 `backend/data/talent/masked`；不许等于输入目录
      · vault 目录默认 `pii_vault/`（仓库根，gitignored），不许放进输出目录或原始语料里

    返回：文件数、删除/代名化/泛化/未知/含照片各几条、以及**门禁自己的结论行**（PASS/FAIL）。
    门禁由工具来跑，不由我自评 —— 否则"清洗完成"就又变成一句自我声明。
    """
    import pathlib as _pl
    import sys as _sys

    backend_dir = _pl.Path(__file__).resolve().parents[1]
    if str(backend_dir) not in _sys.path:
        _sys.path.insert(0, str(backend_dir))
    from scripts.talent.curate_cv import DEFAULT_OUT, DEFAULT_VAULT, curate_batch
    from scripts.talent.check_pii import gate

    # 原始语料在沙箱之外（刻意的：任何 agent 都不该浏览 raw）。所以这里有一个**唯一的缝**：
    # 不传 path 时，只清洗平台配置的那个语料目录（`LANGCONFIG_TALENT_RAW`，默认 work/talent/cv_text）；
    # 传了 path 就仍然走沙箱校验 —— agent 不能借这个参数把任意路径塞进来。
    import os as _os

    # 仓库根不能从 __file__ 推：这个函数也会以"工具行的代码副本"身份运行，那时 __file__ 指向别处
    # （实测：它把 agent 自己的工作区当成了语料目录，于是 curate 出 471 个文件、还带进去 skills/）。
    # 用一个**真实模块的文件**做锚点才稳。
    import importlib as _il
    backend_dir = _pl.Path(_il.import_module("db.database").__file__).resolve().parents[1]
    repo_root = backend_dir.parent
    configured_raw = _pl.Path(_os.environ.get("LANGCONFIG_TALENT_RAW")
                              or repo_root / "work" / "talent" / "cv_text")
    if not path:
        resolved = configured_raw.resolve()
        if not resolved.is_dir():
            return (f"ERROR: 配置的原始语料目录不存在：{resolved}"
                    "（设 LANGCONFIG_TALENT_RAW，或传 path 指定工作区内的目录）")
    else:
        resolved, err = _resolve_sandbox_path(path)
        if err:
            return err
    if "pii_vault" in resolved.parts:
        return "REFUSED: pii_vault 里是代号↔原文的映射，清洗工具不读它、也不写它"
    if not resolved.exists():
        return f"ERROR: 找不到 {resolved}"

    out_dir = _pl.Path(out) if out else DEFAULT_OUT
    if not out_dir.is_absolute():
        out_dir, err2 = _resolve_sandbox_path(str(out_dir))
        if err2:
            return err2
    try:
        report = curate_batch(resolved, out_dir, DEFAULT_VAULT, limit=max(0, int(limit)),
                              dry_run=dry_run, clean=not dry_run)
    except ValueError as exc:
        return f"REFUSED: {exc}"

    totals = report["totals"]
    lines = [
        f"{'DRY-RUN' if dry_run else 'CURATED'}: {report['files']} 份 · raw={report['raw']} → {report['out']}",
        f"  删除 {totals['redact']} · 代名化 {totals['pseudonymise']} · 泛化 {totals['generalise']} · "
        f"未知 {totals['unknown']} · 含照片 {totals['photos']}",
        f"  vault: {report['vault']}（工作区之外，凭 access.log 可逆）",
    ]
    if not dry_run:
        result = gate(out_dir, str(DEFAULT_VAULT))
        lines.append("  门禁：" + result["line"])
        for f in result["fails"]:
            lines.append("    " + f)
        if not result["ok"]:
            lines.append("  ⚠ 门禁没过 —— 不要用「清洗完成」这四个字汇报，先把上面几条处理掉")
    return "\n".join(lines)


def pii_scan(path: str = "", text: str = "", limit: int = 20) -> str:
    """Curator 的眼睛：扫一份已清洗的文本（或一个目录），报**还剩什么必须处理**。

    用它之前：先看清你在扫的是 `masked/` —— raw 原件与 `pii_vault/` 都不在我的可读范围里，我会拒绝。

    我不返回原文：每条命中只有规则名、值的 sha256 前缀和字符位置。这样"给它看一眼"不会把 PII 又搬一遍。

    Returns 每条命中一行，末尾一行汇总；没有命中就是"这一份干净"。
    """
    import pathlib as _pl
    import sys as _sys

    backend_dir = _pl.Path(__file__).resolve().parents[1]
    if str(backend_dir) not in _sys.path:
        _sys.path.insert(0, str(backend_dir))
    from scripts.talent.pii_mask import detect, load_policy   # 同一个策略，不另写一套

    policy = load_policy()

    def _scan_text(body: str, where: str) -> list[str]:
        hits = detect(body, policy)
        return [f"  {h['rule']:<22} ${h['before_sha'][:12]}  @{where}:{h['span'][0]}" for h in hits]

    lines: list[str] = []
    targets: list[tuple[str, str]] = []
    where_read = ""
    if text:
        targets.append(("text", text))
    if path:
        resolved, err = _resolve_sandbox_path(path)
        if err:
            return err
        if "pii_vault" in resolved.parts:
            return "REFUSED: pii_vault 是代号↔原文的映射，不在任何 agent 的读范围里"
        where_read = str(resolved)
        if not resolved.exists():
            return f"ERROR: 找不到 {resolved}（路径存在性也要报，不能算 PASS）"
        if resolved.is_dir():
            for f in sorted(resolved.rglob("*")):
                if f.is_file() and not f.name.startswith("._"):
                    body = _read_text_for_scan(f)
                    if body:
                        targets.append((str(f.name), body))
        else:
            body = _read_text_for_scan(resolved)
            if body:
                targets.append((resolved.name, body))
    if not targets:
        return "ERROR: 给 path 或 text（path 可以是文件或目录）"

    total = 0
    for where, body in targets:
        if not body:
            continue
        found = _scan_text(body, where)
        total += len(found)
        lines.extend(found[:limit])
    if not targets:
        return (f"ERROR: {where_read or '(text)'} 读不到任何文本（目录空、格式不支持或全是二进制）"
                " —— 这不算通过")
    if total == 0:
        return f"PASS: {where_read or '(text)'} · 扫了 {len(targets)} 个对象，没有发现未处理的 PII"
    head = f"FAIL: {total} 条未处理（显示前 {min(total, len(lines))} 条）"
    return "\n".join([head] + lines)


def _read_text_for_scan(path) -> str:
    """统一取文本：txt/md/yaml/json/csv/ttl 直读；docx 取段落；pdf 取文字层。"""
    suffix = path.suffix.lower()
    try:
        if suffix in (".txt", ".md", ".yaml", ".yml", ".json", ".csv", ".ttl"):
            return path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".docx":
            import docx
            d = docx.Document(str(path))
            return "\n".join(p.text for p in d.paragraphs)
        if suffix == ".pdf":
            import fitz
            doc = fitz.open(str(path))
            body = "\n".join(page.get_text() for page in doc)
            doc.close()
            return body
    except Exception:
        return ""
    return ""


def list_files(path: str = "", pattern: str = "*") -> str:
    """
    用我：看工作区里有什么——列目录（文件 + 子目录 + 大小）。找用户刚上传的文件就用它。
    别用我：找文件内容里的字符串用 grep；读文件内容用 read_file / read_any_file。

    List the files in a workspace directory, newest first.

    Why this exists: the deepagents filesystem toolset is provided by the SDK for the agent's
    backend, and an agent whose backend is `state` had no directory listing at all — asked to
    find its uploaded workbook, it answered 「我没有列目录的工具」 and guessed names for a dozen
    turns. This tool is deliberately named `list_files` (not `ls`) so the platform's
    "drop native fs tools when a disk backend is active" rule cannot remove it.

    Args:
        path: directory inside the workspace (default: the workspace root; "upload" works)
        pattern: glob filter for names, e.g. "*.xlsx" (default: everything)

    Returns:
        One line per entry (`<name>` and size, directories marked), plus the resolved directory.
    """
    import fnmatch
    from pathlib import Path as _P

    target, error = _resolve_agent_file(path or ".")
    if error:
        return error
    if not target.is_dir():
        return f"Error: {path or '.'} is not a directory (resolved to {target})"
    try:
        entries = sorted(target.iterdir(), key=lambda e: e.stat().st_mtime, reverse=True)
    except OSError as exc:
        return f"Error: cannot list {target}: {exc}"

    lines = [f"Directory: {target}"]
    shown = 0
    for entry in entries:
        if not fnmatch.fnmatch(entry.name, pattern):
            continue
        try:
            size = entry.stat().st_size
        except OSError:
            size = 0
        if entry.is_dir():
            lines.append(f"  {entry.name}/")
        else:
            lines.append(f"  {entry.name}  ({size:,} bytes)")
        shown += 1
        if shown >= 200:
            lines.append("  … (truncated at 200 entries)")
            break
    if shown == 0:
        lines.append(f"  (empty{' for pattern ' + pattern if pattern != '*' else ''})")
    return "\n".join(lines)


_BUILD_MARKER_PREFIX = "langconfig:built-from="


def _db_build_marker(conn, db_name: str) -> str:
    """The build stamp this tool writes on the databases it creates ('' when absent).

    A COMMENT on the database is the cheapest honest record of provenance: it survives a
    restart, adds no table to the user's database, and reads back in one catalog query.
    Without it a rerun cannot tell "my own earlier build" from "somebody's curated data".
    """
    try:
        with conn.cursor() as cur:
            cur.execute("select shobj_description(oid, 'pg_database') from pg_database "
                        "where datname = %s", (db_name,))
            row = cur.fetchone()
        return (row[0] or "") if row else ""
    except Exception:                                         # noqa: BLE001
        return ""


def _existing_db_matches_file(target: dict, tables, sheets) -> tuple:
    """Would building this file change anything? → (in_sync, notes).

    Compares the plan the file produces (table names, column names, row counts) with what
    the database already holds. It answers the question a rerun actually has: "is this
    database already the thing I was about to create?" — cheap, and it never writes.
    """
    import psycopg2

    notes = []
    in_sync = True
    try:
        conn = psycopg2.connect(**target)
    except Exception as exc:                                  # noqa: BLE001
        return False, [f"连不上：{exc}"]
    try:
        conn.set_session(readonly=True, autocommit=True)
        with conn.cursor() as cur:
            for plan in tables:
                table = plan["table"]
                body = sheets[plan["sheet"]][1]
                cur.execute("""select column_name from information_schema.columns
                               where table_schema='public' and table_name=%s
                               order by ordinal_position""", (table,))
                cols = [r[0] for r in cur.fetchall()]
                if not cols:
                    in_sync = False
                    notes.append(f"{table}: 表不存在")
                    continue
                if [c.lower() for c in cols] != [c.lower() for c in plan["cols"]]:
                    in_sync = False
                    notes.append(f"{table}: 列不同（库里是 {', '.join(cols)}）")
                    continue
                cur.execute('select count(*) from "' + table + '"')
                actual = cur.fetchone()[0]
                if actual != len(body):
                    in_sync = False
                    notes.append(f"{table}: 行数 {actual} vs 文件 {len(body)}")
    finally:
        conn.close()
    return in_sync, notes


@tool
def db_plan_from_file(file: str, db_name: str) -> str:
    """
    用我：建库**之前**先出方案给用户看——sheet → 表、每列的类型、行数、样例、以及只有人能拍板的问题。
    别用我：用户已经确认过映射了，就直接 db_build_from_file(confirm=true)。

    Propose the mapping for a spreadsheet, without creating anything.

    Returns sheet → table, every column with its inferred type, row counts, two sample rows,
    and the questions only a human can settle (a missing header, a duplicate header, a
    column mostly empty, a "money" guess, a 0/1 column read as boolean). Show it to the
    user; only after they agree does `db_build_from_file(confirm=true)` create anything.

    This is a separate tool from the build on purpose: the plan is read-only, and a
    guardrail that interrupts the build must not interrupt a review.
    """
    from pathlib import Path as _Path

    path, path_error = _resolve_agent_file(file)
    if path_error:
        return path_error
    sheets, error = _read_source_sheets(path)
    if error:
        return error
    tables, warnings = _plan_from_file(path, sheets)
    return _format_plan(path, db_name, tables, warnings)


@tool
def db_build_from_file(file: str, db_name: str, confirm: bool = False, host: str = "", port: int = 0,
                       user: str = "", recreate: bool = False) -> str:
    """
    用我：把一个上传的 Excel(.xlsx) 或 .csv 建成一个真的 PostgreSQL 库 —— **两段式**：先出方案，用户确认后才建。
    别用我：只想读文件内容用 read_any_file；查已有业务库用 db_query_langgraph。

    Build a PostgreSQL database from a spreadsheet. **Two phases, and phase two is not
    optional:** the first call (confirm omitted/false) inspects the workbook and returns the
    mapping it WOULD create — sheet → table, every column and its inferred type, row counts,
    two sample rows, and a list of things only a human can settle (a missing header, a
    duplicate header, a column mostly empty, a "money" guess, a 0/1 column read as boolean).
    Nothing is created. The caller shows that to the user; only after they agree does a
    second call with `confirm=true` actually create the database.

    A schema guessed wrong is expensive to undo — the rows are already loaded and the user
    has already asked questions against them — so the guess is confirmed before it exists,
    not after. Money stays NUMERIC and booleans stay BOOLEAN when built (see `_infer_pg_type`).

    Args:
        file: path to the .xlsx / .csv (inside the workspace, e.g. upload/orders.xlsx)
        db_name: target database name, lower_snake_case, e.g. "orders_xlsx"
        confirm: set true ONLY after the user has agreed to the plan from the first call
        host/port/user: target server (empty = the platform's own server). A credential is NOT an argument — it arrives as PGPASSWORD from the agent's own Database configuration
        recreate: drop and rebuild an existing target. Allowed for a database this tool
            built from a file (it carries a build stamp) or one named *_xlsx/_csv/_test;
            it is never a way to overwrite a hand-built business database

    Returns:
        Without confirm: the proposed mapping + the questions to settle.
        With confirm: per-table column types, rows loaded, and whether counts match.
    """
    import re
    from pathlib import Path

    import psycopg2
    from psycopg2.extras import execute_values

    path, path_error = _resolve_agent_file(file)
    if path_error:
        return path_error
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,60}", db_name or ""):
        return f"Error: db_name {db_name!r} must be lower_snake_case ASCII"

    sheets, error = _read_source_sheets(path)
    if error:
        return error

    tables, warnings = _plan_from_file(path, sheets)
    if not confirm:
        return ("Error: confirm=false — nothing was created. This call is the one that writes a "
                "database, so it only runs after the user agreed to a plan.\n"
                "1) db_plan_from_file(file=..., db_name=...)   ← show that to the user\n"
                "2) db_build_from_file(file=..., db_name=..., confirm=true)   ← only after they say yes")

    admin = _pg_conn_kwargs(host, port, user)
    try:
        conn = psycopg2.connect(**admin)
    except Exception as exc:
        return f"Error: cannot connect to {admin['host']}:{admin['port']} as {admin['user']}: {exc}"

    conn.autocommit = True
    try:
        target = _pg_conn_kwargs(host, port, user, dbname=db_name, ontology_key=ontology_key)
    except ValueError as exc:
        return f"Error: {exc}"
    with conn.cursor() as cur:
        cur.execute("select 1 from pg_database where datname = %s", (db_name,))
        exists = cur.fetchone() is not None

    # "already exists" used to be a dead end: the agent could not tell an earlier build of
    # its own file (carry on, nothing to do) from a stale one (rebuild), and the name rule
    # refused recreate for anything not ending _xlsx/_csv/_test — so `retail_db_export`
    # could never be rebuilt. Ask the database instead of guessing from the name.
    if exists:
        reproducible = (_db_build_marker(conn, db_name).startswith(_BUILD_MARKER_PREFIX)
                        or bool(re.search(r"_(xlsx|csv|test)$", db_name)))
        if not recreate:
            in_sync, notes = _existing_db_matches_file(target, tables, sheets)
            conn.close()
            if in_sync:
                return (f"数据库 {db_name} 已存在，且与文件完全一致"
                        f"（{len(tables)} 张表的表名、列名、行数都对得上）。\n"
                        "本次没有建库、也没有写入任何东西 —— 直接用它就行。\n"
                        f"下一步：db_verify_against_file(file=..., db_name={db_name}) 做逐值对账；"
                        f"db_review(db_name={db_name}, apply=true) 补主外键。"
                        f"要看板就交给本体流水线（Ontology Builder：登记 key → 写 dashboard.json → "
                        f"ontology_publish），不要再走 db_dashboard —— 那条路已经退役，两条生成路径会给出"
                        f"两块不一样的板。")
            return (f"Error: 数据库 {db_name!r} 已存在，但和文件对不上：{'; '.join(notes)}\n"
                    + ("这个库是本工具从文件建出来的（带建库标记），确认后可以 recreate=true 重建。"
                       if reproducible else
                       "它不是本工具建的，名字也不以 _xlsx/_csv/_test 结尾，不能重建 —— 换一个库名。"))
        if not reproducible:
            conn.close()
            return (f"Error: refusing recreate on {db_name!r} — it was not built from a file by "
                    f"this tool, and the name does not end in _xlsx/_csv/_test")

    with conn.cursor() as cur:
        if exists:
            cur.execute('DROP DATABASE "' + db_name + '" with (force)')
        cur.execute('CREATE DATABASE "' + db_name + '"')
        try:
            stamp = f"{_BUILD_MARKER_PREFIX}{path.name}|{path.stat().st_size}B"
            cur.execute('COMMENT ON DATABASE "' + db_name + '" IS %s', (stamp,))
        except Exception:                                     # noqa: BLE001
            stamp = ""
    conn.close()

    try:
        target = _pg_conn_kwargs(host, port, user, dbname=db_name, ontology_key=ontology_key)
    except ValueError as exc:
        return f"Error: {exc}"
    conn = psycopg2.connect(**target)
    conn.autocommit = False
    out = [f"Database: {db_name} @ {target['host']}:{target['port']}"]
    mismatches = []
    with conn.cursor() as cur:
        for plan in tables:
            sheet_name, table = plan["sheet"], plan["table"]
            cols, types = plan["cols"], plan["types"]
            body = sheets[sheet_name][1]
            ddl = ", ".join('"' + c + '" ' + t for c, t in zip(cols, types))
            cur.execute('DROP TABLE IF EXISTS "' + table + '"')
            cur.execute('CREATE TABLE "' + table + '" (' + ddl + ')')
            payload = [[_coerce_pg_value(r[i] if i < len(r) else None, t)
                        for i, t in enumerate(types)] for r in body]
            cols_sql = ", ".join('"' + c + '"' for c in cols)
            if payload:
                execute_values(cur, 'INSERT INTO "' + table + '" (' + cols_sql + ') VALUES %s',
                               payload, page_size=500)
            cur.execute('SELECT count(*) FROM "' + table + '"')
            actual = cur.fetchone()[0]
            if actual != len(body):
                mismatches.append(f"{table}: loaded {actual} of {len(body)}")
            out.append(f"\n[{sheet_name}] -> {table}  ({actual} rows)")
            out.extend(f"   {c:<22} {t}" for c, t in zip(cols, types))
    conn.commit()
    conn.close()

    if warnings:
        out.append("\n建库时仍带着这些待确认点：" + "；".join(warnings))
    out.append("\nRow counts " + ("MISMATCH — " + "; ".join(mismatches) if mismatches
                                  else "match the workbook."))
    if stamp:
        # The stamp is what makes a rerun safe: recreate only ever touches a database that
        # this tool produced from a file.
        out.append(f"建库标记：{stamp}（带标记的库可以直接 recreate=true 重建）")
    out.append("Next: db_verify_against_file(file=..., db_name=...) to prove every row landed, "
               "then db_review(db_name) for primary/foreign keys.")
    return "\n".join(out)


@tool
def db_review(db_name: str, host: str = "", port: int = 0, user: str = "",
              apply: bool = False, schema_name: str = "public") -> str:
    """
    用我：体检一个库（行数/空值/主键候选/外键候选），并可以把主键外键建上。
    别用我：只想看平台库的表用 pg_list_tables。

    Review a database's tables and keys, and optionally create them.

    Primary keys are chosen by name ranking (`id`, then `<table>_id`, then other `*_id`;
    money and timestamp columns last, because they are unique by accident in small tables).
    A foreign key needs BOTH a `*_id` name and values that all exist in the target's key —
    a value that merely fits another table's id range is not a reference. A column whose
    name promises a timestamp while holding small integers is reported as a naming problem
    and left unconstrained.

    Args:
        db_name: database to review
        host/port/user: target server (empty = the platform's own server). A credential is NOT an argument — it arrives as PGPASSWORD from the agent's own Database configuration
        apply: create the primary and foreign keys — only after the user agreed to the review
        schema_name: schema to inspect (default: public)

    Returns:
        The review, plus — with apply=True — the constraints created and what was skipped.
    """
    import psycopg2

    try:
        target = _pg_conn_kwargs(host, port, user, dbname=db_name, ontology_key=ontology_key)
    except ValueError as exc:
        return f"Error: {exc}"
    try:
        conn = psycopg2.connect(**target)
    except Exception as exc:
        return f"Error: cannot connect to {db_name}: {exc}"
    cur = conn.cursor()
    cur.execute("""select table_name from information_schema.tables
                    where table_schema=%s and table_type='BASE TABLE' order by 1""", (schema_name,))
    tables = [r[0] for r in cur.fetchall()]
    if not tables:
        conn.close()
        return f"No tables in {db_name}.{schema_name}"

    out = [f"# Review of {db_name}.{schema_name} — {len(tables)} tables"]
    pk_existing: dict = {}
    cur.execute("""select c.relname, a.attname from pg_index i
                     join pg_class c on c.oid=i.indrelid
                     join pg_namespace n on n.oid=c.relnamespace
                     join pg_attribute a on a.attrelid=c.oid and a.attnum = any(i.indkey)
                    where i.indisprimary and n.nspname=%s order by 1, a.attnum""", (schema_name,))
    for table, col in cur.fetchall():
        pk_existing.setdefault(table, []).append(col)

    stats: dict = {}
    pk_cands: dict = {}
    for table in tables:
        cur.execute('select count(*) from "' + schema_name + '"."' + table + '"')
        total = cur.fetchone()[0]
        cur.execute("""select column_name, data_type from information_schema.columns
                        where table_schema=%s and table_name=%s order by ordinal_position""",
                    (schema_name, table))
        rows = []
        for col, dtype in cur.fetchall():
            cur.execute('select count(*) filter (where "' + col + '" is null), count(distinct "'
                        + col + '") from "' + schema_name + '"."' + table + '"')
            nulls, distinct = cur.fetchone()
            rows.append({"column": col, "type": dtype, "nulls": nulls,
                         "distinct": distinct, "total": total})
        stats[table] = rows

        def rank(column: str) -> int:
            """Sort key for a candidate column NAME (not a stats dict — sorting names with a
            dict-keyed function raised `string indices must be integers`)."""
            name = column.lower()
            if name == "id":
                return 0
            if name == table.rstrip("s") + "_id":
                return 1
            if name.endswith("_id"):
                return 2
            if name.endswith("_at") or name.endswith("_ts") or name in ("ts", "date"):
                return 8
            if any(k in name for k in ("amount", "price", "total", "cost", "revenue", "qty")):
                return 9
            return 5

        cands = sorted([c["column"] for c in rows
                        if total > 0 and c["nulls"] == 0 and c["distinct"] == total], key=rank)
        pk_cands[table] = cands   # kept OUT of `stats`: those dicts are columns only
        out.append(f"\n## {table}  ({total} rows)")
        out.extend(f"  - {c['column']:<22} {c['type']:<24} null={c['nulls']} distinct={c['distinct']}"
                   for c in rows)
        out.append(f"  PK 候选: {', '.join(cands) if cands else '（无）'}")

    def chosen_pk(table: str):
        key = pk_existing.get(table)
        if key and len(key) == 1:
            dtype = next((c["type"] for c in stats[table] if c["column"] == key[0]), "")
            return key[0], dtype
        cands = pk_cands.get(table) or []
        if not cands:
            return None
        best = cands[0]
        dtype = next(c["type"] for c in stats[table] if c["column"] == best)
        return best, dtype

    fam = {"smallint": "int", "integer": "int", "bigint": "int", "numeric": "num",
           "text": "txt", "character varying": "txt", "timestamp with time zone": "ts",
           "boolean": "bool", "date": "date", "jsonb": "json"}
    named_fks: list = []
    hints: list = []
    out.append("\n## 外键候选")
    for table in tables:
        for c in stats[table]:
            col, dtype = c["column"], c["type"]
            if not col.lower().endswith("_id") or col.lower() == "id" or c["distinct"] == 0:
                continue
            base = col.lower()[:-3]
            targets = [t for t in tables
                       if t.lower() in (base, base + "s", base + "es") or t.lower().rstrip("s") == base]
            for ref in targets:
                if ref == table:
                    continue
                key = chosen_pk(ref)
                if not key:
                    continue
                ref_col, ref_type = key
                if fam.get(dtype) != fam.get(ref_type):
                    continue
                cur.execute('select count(*) from "' + schema_name + '"."' + table + '" t where t."'
                            + col + '" is not null and not exists (select 1 from "'
                            + schema_name + '"."' + ref + '" r where r."' + ref_col
                            + '" = t."' + col + '")')
                orphans = cur.fetchone()[0]
                if orphans == 0:
                    out.append(f"  {table}.{col} -> {ref}.{ref_col}  (0 orphans, {c['distinct']} values)")
                    named_fks.append((table, col, ref, ref_col))
                else:
                    out.append(f"  {table}.{col} -> {ref}.{ref_col}  x {orphans} orphans (not built)")
    if not named_fks:
        out.append("  （无）")

    # ── 自然键（文本/日期等非 id 列）────────────────────────────────────────
    # 表格里的引用关系常常写在文本列上（orders.客户 → 客户档案.客户）。只靠 `*_id` 命名永远看不见它，
    # 于是"把 Excel 建成关系库"这件事只做了一半：表建出来了，表与表之间的连接没有。
    # 判据只有一条能被机械验证的：非空子集 —— 子列的每个非空值都出现在父表的唯一列里。这必要但不充分，
    # 所以单独列一节、由 agent 跟人确认后才建。
    natural_fks: list = []
    out.append("\n## 自然键外键候选（按取值包含推断 —— 值能对上 ≠ 一定是外键，建之前要人确认）")
    for table in tables:
        for c in stats[table]:
            col, dtype = c["column"], c["type"]
            if col.lower().endswith("_id") or c["distinct"] == 0:
                continue
            if fam.get(dtype) not in ("txt", "date"):
                continue         # 数值列上的包含关系太弱（客流量 vs 订单号 实测就是假阳性）
            measure_like = bool(_MEASURE_NAME.search(col))
            for ref in tables:
                if ref == table:
                    continue
                # 候选父列 = 目标表的主键列 + 它的唯一列（无空值且 distinct == 行数）。
                # 只认主键会漏掉"客户名"这种 UNIQUE 但非主键的自然键；而"列名不同、数据相同"
                # （fact_order.customer -> dim_customer.customer_name）正是靠这条路才看得见。
                parents: list[str] = []
                key = chosen_pk(ref)
                if key:
                    parents.append(key[0])
                parents += [pc["column"] for pc in stats[ref]
                            if pc["column"] not in parents and not pc["nulls"]
                            and pc["total"] and pc["distinct"] == pc["total"]]
                child_pk = chosen_pk(table)
                child_is_pk = bool(child_pk) and child_pk[0] == col
                for ref_col in parents:
                    parent = next((pc for pc in stats[ref] if pc["column"] == ref_col), None)
                    if parent is None:
                        continue
                    # 方向约束：本表的**主键列**不该指向别人的非主键列。
                    # 实测 2026-11-25：`dim_customer(customer_name PK)` 与 `fact_order(customer UNIQUE)`
                    # 两侧数据完全相同时，会被同时报成两个方向的"外键"，其中"维表指向事实表"那条是反的。
                    parent_pk = chosen_pk(ref)
                    parent_is_pk = bool(parent_pk) and parent_pk[0] == ref_col
                    if child_is_pk and not parent_is_pk:
                        continue
                    if fam.get(dtype) != fam.get(parent["type"]):
                        continue     # `bigint = text` 在 Postgres 里直接报错（实测：月份 vs 订单号）
                    if c["distinct"] > parent["distinct"] or c["distinct"] < 3:
                        continue
                    # 子 → 父：有没有孤儿
                    cur.execute('select count(*) from "' + schema_name + '"."' + table + '" t where t."'
                                + col + '" is not null and not exists (select 1 from "'
                                + schema_name + '"."' + ref + '" r where r."' + ref_col
                                + '" = t."' + col + '")')
                    orphans = cur.fetchone()[0]
                    # 父 → 子：只有"集合相同"才可能异名同数据（父表有这个值、子表没有就不是引用）
                    orphans_back = None
                    if col != ref_col and orphans == 0:
                        cur.execute('select count(*) from "' + schema_name + '"."' + ref + '" r where r."'
                                    + ref_col + '" is not null and not exists (select 1 from "'
                                    + schema_name + '"."' + table + '" t where t."' + col
                                    + '" = r."' + ref_col + '")')
                        orphans_back = cur.fetchone()[0]
                    tier = _fk_tier(col == ref_col, True, c["distinct"], parent["distinct"],
                                    orphans, orphans_back or 0, measure_like)
                    if tier == 2:
                        out.append(f"  {table}.{col} -> {ref}.{ref_col}  "
                                   f"(同名, 0 orphans, {c['distinct']} values)")
                        natural_fks.append((table, col, ref, ref_col))
                        break
                    if tier == 3:
                        out.append(f"  {table}.{col} -> {ref}.{ref_col}  (异名同数据, {c['distinct']} values "
                                   f"两侧集合完全一致 —— 可能是同义列)")
                        natural_fks.append((table, col, ref, ref_col))
                        break
    if not natural_fks:
        out.append("  （无）")
    for table in tables:
        for c in stats[table]:
            name = c["column"].lower()
            if fam.get(c["type"]) == "int" and name.endswith(("_at", "_code", "_no", "_key")) \
                    and c["distinct"]:
                hints.append(f"  {table}.{c['column']} — 名字像时间/编码，取值却是小整数，可能是命名 bug"
                             f"（例如 sold_at 实际存门店 id）")

    if hints:
        out.append("\n## 命名提示（不建约束，建议改名后再建）")
        out.extend(hints)

    if not apply:
        conn.close()
        out.append("\n报告模式：没有改动数据库。要建约束请再调用一次 apply=true。")
        return "\n".join(out)

    out.append("\n## 应用约束")
    # The review's own SELECTs opened an implicit transaction on this connection, and it holds
    # ACCESS SHARE on the very tables the DDL below wants to lock. Running those ALTERs on a second
    # connection (services/db_admin) then blocks itself: "canceling statement due to statement
    # timeout". Ending the read transaction first is enough — the DDL takes its own locks.
    try:
        conn.rollback()
    except Exception:                                        # noqa: BLE001 — a closed/broken conn is fine here
        pass
    for table in tables:
        if pk_existing.get(table):
            out.append(f"  {table}: 已有主键，跳过")
            continue
        key = chosen_pk(table)
        if not key:
            out.append(f"  {table}: 无主键候选，跳过")
            continue
        # 与 db_execute / db_rename_column 同一道门（见 services/db_admin）：平台库的 DDL 在这里也会被拒。
        from services import db_admin
        try:
            db_admin.execute(db_name, 'ALTER TABLE "' + schema_name + '"."' + table
                             + '" ADD CONSTRAINT "' + table + '_pkey" PRIMARY KEY ("' + key[0] + '")',
                             confirm=True)
            out.append(f"  {table}: PK ({key[0]}) ok")
        except Exception as exc:
            out.append(f"  {table}: PK 失败 — {exc}")

    cur.execute("""select conrelid::regclass::text from pg_constraint
                    where contype='f' and connamespace=(select oid from pg_namespace where nspname=%s)""",
                (schema_name,))
    # id 约定找到的外键 + 取值包含推断的自然键，一起建（apply=True 就是"人已经确认过这份报告"）。
    for table, col, ref, ref_col in list(named_fks) + list(natural_fks):
        kind = "推定" if (table, col, ref, ref_col) in natural_fks and \
                (table, col, ref, ref_col) not in named_fks else ""
        try:
            from services import db_admin
            db_admin.execute(db_name, 'ALTER TABLE "' + schema_name + '"."' + table + '" ADD CONSTRAINT "'
                             + table + "_" + col + '_fkey" FOREIGN KEY ("' + col + '") REFERENCES "'
                             + schema_name + '"."' + ref + '" ("' + ref_col + '")', confirm=True)
            out.append(f"  {table}.{col} -> {ref}.{ref_col}: FK ok" + ("  (自然键推定)" if kind else ""))
        except Exception as exc:
            conn.rollback()
            out.append(f"  {table}.{col}: FK 失败 — {exc}")
    conn.close()
    return "\n".join(out)


#: One call may carry a batch, but a bounded one: a batch is "one step's measurements", not a
#: script. Measured on the ontology builder (2026-11-14): 1618 separate shell calls spent 6085 s
#: of wall clock — 4 s per LLM round-trip while each query ran in milliseconds. The cost is the
#: round-trip, so the fix is to make ONE call able to answer many questions at once.
_MAX_DB_QUERY_BATCH = 20
#: Hard cap on the text a batch may return. A 20-statement batch with 200 rows each is ~400k
#: characters of markdown, which costs more turns (compaction) than it saves.
_MAX_DB_QUERY_CHARS = 60_000


def _split_sql_statements(text: str) -> list[str]:
    """Split on top-level `;`, leaving string literals and comments alone.

    Not a SQL parser — it exists so a semicolon inside 'a;b', inside a `--` comment or inside a
    `/* */` block cannot be mistaken for a statement boundary and hand the executor something the
    caller did not write. Quote escaping doubles the character and is honoured.
    """
    out: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i, n = 0, len(text or "")
    while i < n:
        ch = text[i]
        if quote is None and text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            buf.append(text[i:j])
            i = j
            continue
        if quote is None and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            buf.append(text[i:j])
            i = j
            continue
        if quote is None and ch in ("'", '"'):
            quote = ch
        elif quote is not None and ch == quote:
            if i + 1 < n and text[i + 1] == quote:
                buf.append(ch)
                buf.append(ch)
                i += 2
                continue
            quote = None
        if ch == ";" and quote is None:
            statement = "".join(buf).strip()
            if statement and not _only_comments(statement):
                out.append(statement)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail and not _only_comments(tail):
        out.append(tail)
    return out


def _only_comments(statement: str) -> bool:
    """True when a chunk carries nothing but comments (so it is not worth a round-trip)."""
    stripped = []
    for line in (statement or "").splitlines():
        line = line.split("--", 1)[0].strip()
        if line:
            stripped.append(line)
    return not stripped or all(part.strip() in ("", "/*", "*/") for part in stripped)


def _render_query_rows(cols: list[str], rows: list, cap: int) -> str:
    """Markdown table for one result set, capped and with an explicit row count."""
    if not rows:
        return f"Query returned no rows (columns: {', '.join(cols)})."
    capped = len(rows) > cap
    rows = rows[:cap]

    def cell(v):
        if v is None:
            return "NULL"
        s = str(v)
        return s[:200] + "…" if len(s) > 200 else s

    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    lines.append("\n*" + str(len(rows)) + " row(s)"
                 + (" — capped, refine the query for more" if capped else "") + "*")
    return "\n".join(lines)


@tool
def db_query_agent(db_name: str, sql: str = "", limit: int = 200, host: str = "", port: int = 0,
             user: str = "", sqls: Optional[List[str]] = None, timeout_ms: int = 8000,
             ontology_key: str = "") -> str:
    """
    用我：对**任意**数据库跑只读 SELECT（包括你用 db_build_from_file 刚建的那个）。**要量很多口径时，一次调用把整批 SELECT 发过来**（`sqls` 列表，或 `sql` 里用 `;` 分隔），一条连接一次往返拿回全部结果——往返才是成本，查询本身是毫秒级。
    别用我：写操作不该发生在报表里。DDL/DML 用 **`db_execute`**（任意库，两段式 plan→confirm；它按 db_name 拒绝平台库）；
    平台库的行级改数据也用 **`db_execute`**（传平台库名，只放行 INSERT/UPDATE/DELETE，DDL 仍拒绝）；
    自然语言问库用 `db_query_langgraph`（LangGraph 固定步骤），看结构用 `db_describe`。

    Run one or MANY read-only SELECTs against a named PostgreSQL database; each returns a markdown table.

    Unlike `pg_query` (bound to the platform's own database), this takes the database name, so an
    agent that built `orders_xlsx` can query it directly. Only SELECT / WITH is allowed.

    **Batch, deliberately.** `sqls` (or several `;`-separated statements in `sql`) runs in order on
    ONE read-only connection and comes back as one result: one connection, one tool round-trip,
    N answers. This is the shape the measurements want — the ontology builder spent 1618 separate
    shell calls on queries that each ran in milliseconds, and paid 4 s of model round-trip each.
    A failing statement reports its own error and the rest of the batch still runs; nothing is
    rolled back, because every statement here is a read.

    Args:
        db_name: database to query, e.g. "orders_xlsx"
        sql: one SELECT (or WITH … SELECT); several `;`-separated SELECTs are run as a batch
        sqls: explicit batch — up to 20 SELECTs, run in order, each result labelled [k/N]
        limit: per-statement row cap (default 200, max 2000)
        timeout_ms: per-statement statement_timeout (default 8000, max 60000)
        host/port/user: target server (empty = the platform's own server). A credential is NOT an argument — it arrives as PGPASSWORD from the agent's own Database configuration

    Returns:
        One markdown table per statement, or a refusal explaining why nothing was executed.
    """
    import re

    import psycopg2

    # A model that wants a batch sometimes puts the LIST in `sql` instead of `sqls` — the schema says
    # `sql: str`, but tool arguments are not enforced at runtime, and the old code then died with
    # `AttributeError: 'list' object has no attribute 'startswith'` (a raw crash instead of an answer).
    # Accept it: the intent is unambiguous, and the batch path already exists.
    if isinstance(sql, (list, tuple)):
        sqls = list(sql) + list(sqls or [])
        sql = ""

    statements: List[str] = []
    for item in (sqls or []):
        statements.extend(_split_sql_statements(str(item or "")))
    statements.extend(_split_sql_statements(str(sql or "")))
    if not statements:
        return "Error: empty SQL — pass `sql` or `sqls`."
    if len(statements) > _MAX_DB_QUERY_BATCH:
        return (f"Error: {len(statements)} statements in one call; the batch cap is "
                f"{_MAX_DB_QUERY_BATCH}. Nothing ran. A batch is one step's measurements — split it, "
                "or drop the queries you do not need.")
    for index, statement in enumerate(statements, 1):
        if not re.match(r"(?is)^(select|with)\b", statement):
            return ("Error: only SELECT/WITH is allowed; statement "
                    f"{index}/{len(statements)} is not read-only (got {statement[:60]!r}). Nothing ran. "
                    "Use db_review or db_build_from_file for schema work, and `execute` for DDL/DML.")
    cap = max(1, min(int(limit or 200), 2000))
    timeout = max(100, min(int(timeout_ms or 8000), 60000))

    try:
        target = _pg_conn_kwargs(host, port, user, dbname=db_name, ontology_key=ontology_key)
    except ValueError as exc:
        return f"Error: {exc}"
    try:
        conn = psycopg2.connect(**target)
    except Exception as exc:
        return f"Error: cannot connect to {db_name}: {exc}"

    chunks: List[str] = []
    try:
        conn.set_session(readonly=True, autocommit=True)
        cur = conn.cursor()
        try:
            cur.execute("SET statement_timeout = " + str(timeout))
        except Exception:
            pass  # a server that refuses the GUC still runs the queries; the setting is a guard, not a gate
        for index, statement in enumerate(statements, 1):
            label = (" ".join(statement.split()))[:120]
            try:
                cur.execute("select * from (" + statement + ") q limit " + str(cap + 1))
                rows = cur.fetchall()
                cols = [d[0] for d in cur.description]
                body = _render_query_rows(cols, rows, cap)
            except Exception as exc:
                body = f"Error: {exc}"
                try:
                    conn.rollback()
                except Exception:
                    pass
            chunks.append((f"### [{index}/{len(statements)}] {label}\n" if len(statements) > 1 else "")
                          + body)
    finally:
        conn.close()

    text = "\n\n".join(chunks)
    if len(text) > _MAX_DB_QUERY_CHARS:
        text = (text[:_MAX_DB_QUERY_CHARS]
                + f"\n\n… output truncated at {_MAX_DB_QUERY_CHARS} characters "
                  f"({len(statements)} statement(s) ran; narrow the columns or add GROUP BY).")
    return text

def _resolve_agent_file(value: str):
    """(path, error) for a spreadsheet argument: sandbox-checked, and relative to the run workspace.

    Two things a plain `Path(value).resolve()` gets wrong here: a RELATIVE path resolves against
    the server's cwd (`backend/`) so an agent cannot open `upload/orders.xlsx`, and an ABSOLUTE
    path outside the sandbox (`/etc/passwd`) was accepted. The first is why the table-building
    agent could not read its own upload; the second is why that argument needed a sandbox.
    """
    if not Path(value).expanduser().is_absolute():
        for root in _sandbox_roots():
            candidate = (root / Path(value).expanduser()).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            if candidate.exists():
                return candidate, None
        looked = ", ".join(str(r) for r in _sandbox_roots()[:2])
        return None, f"Error: no such file: {value} (looked under {looked})"
    resolved, error = _resolve_sandbox_path(value)
    if error:
        return None, error
    return resolved, None


def _read_source_sheets(path):
    """(sheets, error) — {sheet: (headers, body)} from an .xlsx/.xlsm/.csv, same rules as the build.

    Shared by `db_build_from_file` and `db_verify_against_file` on purpose: a verifier that
    parses the file differently from the builder would "confirm" its own parsing bug.
    """
    sheets: dict = {}
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True, read_only=True)
        try:
            for sheet in wb.sheetnames:
                if sheet in ("00_index", "catalog"):
                    continue  # exporter metadata, not tables
                data = list(wb[sheet].iter_rows(values_only=True))
                if not data or not data[0]:
                    continue
                headers = ["" if c is None else str(c) for c in data[0]]
                body = [list(r) for r in data[1:]
                        if any(c is not None and str(c).strip() != "" for c in r)]
                if body:
                    sheets[sheet] = (headers, body)
        finally:
            wb.close()
    elif suffix == ".csv":
        import csv as _csv
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
            reader = list(_csv.reader(fh))
        if reader:
            sheets[path.stem] = (reader[0], [r for r in reader[1:] if any(str(c).strip() for c in r)])
    else:
        return {}, f"Error: unsupported file type {suffix!r} (use .xlsx / .xlsm / .csv)"
    if not sheets:
        return {}, "Error: nothing to read — every sheet was empty"
    return sheets, None


#: What counts as "a number written as text" for comparison purposes: 120, -3, 100.50, .5, 1e6.
_NUM_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def _canon(value) -> str:
    """Canonical string for comparing one cell across two representations.

    The same value arrives differently on each side: the file gives `120` (int) where the
    database returns `Decimal('120.000')`; a timestamp is a `str` in the sheet and a
    `datetime` from psql; a JSONB column comes back as a dict. Comparing `str()` on both
    sides would report thousands of "differences" that are formatting.
    """
    import datetime as _dt
    import json as _json
    from decimal import Decimal as _Decimal

    if value is None:
        # An empty cell and a NULL are the same fact: "the file has nothing here". The build
        # decides which spelling reaches Postgres (it maps an unparsable/blank value to NULL),
        # so a verifier that separates them reports every blank cell as a difference — measured
        # on client/team-1's export, where most columns are blank for most rows. A cell that
        # HAD a value and lost it still differs, because then one side is not empty.
        return ""
    if isinstance(value, bool):
        return "t" if value else "f"
    if isinstance(value, _Decimal):
        if value == value.to_integral_value():
            return str(value.to_integral_value())
        return format(value.normalize(), "f")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _canon(_Decimal(str(value)))
    if isinstance(value, _dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return _json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, str):
        text = value.strip()
        # The FILE side is always strings: `'100.50'`, `'TRUE'`, `'2026-01-05'`. The database side is
        # typed. Without these two normalisations a perfectly loaded table reports "0/4 rows match" —
        # measured 2026-11-25 on a 4-row orders CSV whose totals were already identical on both sides.
        low = text.lower()
        if low in ("true", "false"):
            return "t" if low == "true" else "f"
        if _NUM_RE.fullmatch(text):
            return _canon(_Decimal(text))
        return text
    return str(value).strip()


#: 名字像"度量"的列：它们的数值分布不可能靠包含关系证明引用关系（实测：客流量 3,1 ⊂ 订单号 1..4）。
_MEASURE_NAME = re.compile(
    r"(金额|数量|客流量|人次|计数|次数|合计|总额|总计|余额|率|占比|百分比|"
    r"amount|price|total|cost|count|qty|quantity|sum|rate|ratio|pct|percent|score|weight)", re.I)


def _fk_tier(same_name: bool, type_family_match: bool, child_distinct: int, parent_distinct: int,
             orphan_child_to_parent: int, orphan_parent_to_child: int, measure_like: bool) -> int:
    """Which tier of evidence, if any, links `child.col` to `parent.key`.

    3 tiers, weakest last — the caller reports them separately and a human confirms before any DDL:

    * **2 = 同名 + 值包含** — `orders.客户 → 客户档案.客户`.
    * **3 = 异名 + 值集合相同** — the data is identical even though the names are not
      (`orders.customer → 客户档案.客户名`). Set equality both ways is what separates this from the
      "值碰巧都在里面" trap: 客流量 {3,1} is a subset of 订单号 {1,2,3,4} but the sets differ.
    * **0 = no** — different type families, a measure-looking column, too few distinct values to mean
      anything, orphans in either direction, or a child with more distinct values than the parent.
    """
    if not type_family_match or measure_like:
        return 0
    if child_distinct <= 0 or parent_distinct <= 0 or child_distinct > parent_distinct:
        return 0
    if orphan_child_to_parent:
        return 0
    if same_name:
        return 2
    # 异名：还要求"集合相同" + 至少 3 个不同值（2 个值的表太容易碰巧一致）
    if child_distinct >= 3 and orphan_parent_to_child == 0 and child_distinct == parent_distinct:
        return 3
    return 0


def _natural_fk_ok(child_type: str, parent_type: str, child_distinct: int,
                   parent_distinct: int, orphans: int, child_nulls_ok: bool = True) -> bool:
    """Should a (child column → parent key) pair be reported as a foreign-key candidate?

    The name rule (`*_id`) only finds ids. A spreadsheet's natural keys are text: `orders.客户` →
    `客户档案.客户` is a real reference with no `id` anywhere, and the tool never saw it — measured
    2026-11-25 on a 3-sheet workbook where the agent had to build that link by hand.

    Value containment is the evidence: every non-null child value appears in the parent's unique
    column. That is necessary, not sufficient (the skill's own warning: 值能对上 ≠ 是外键), so the
    caller reports these separately from the id-convention ones and the agent must confirm with a
    human before building.
    """
    if child_type != parent_type or child_distinct <= 0:
        return False
    if parent_distinct and child_distinct > parent_distinct:
        return False
    return orphans == 0


def _multiset(rows) -> dict:
    """Row → count, so comparison survives a different physical order."""
    from collections import Counter
    return Counter(tuple(_canon(v) for v in row) for row in rows)


@tool
def db_verify_against_file(file: str, db_name: str, host: str = "", port: int = 0,
                           user: str = "", max_examples: int = 5,
                           renames: str = "") -> str:
    """
    用我：建库之后核对"库里真的是这个文件吗"——行数、列名、每一行的值、数值合计，逐 sheet 对账。
    别用我：只看结构用 db_review；只想读文件用 read_any_file。

    Cross-check a loaded database against the spreadsheet it came from.

    For every sheet in the file it finds the matching table (same naming rules the build
    used — sheet *and* column names are normalised the way the build normalises them, so
    `时长_(分钟)` in the file and `时长_分钟` in the database are the same column), then
    compares: the table exists, the row count, the **column names**, and the
    full row multiset — values normalised so that `120` from the sheet and
    `Decimal('120.000')` from Postgres count as equal, but `120` and `180` never do.
    Columns are matched BY NAME, not by position: a rename (`sold_at` → `store_id`) used to
    pass as "5 columns vs 5 columns" and the row values happened to line up, which made the
    one check that proves the load a false PASS. Numeric columns also get their SUM/MIN/MAX
    compared, because that catches "right number of rows, wrong column content" which a
    count alone cannot. Any table in the database that the file did not produce is reported
    too — a leftover from an earlier build is exactly the kind of thing a user will later
    query by accident.

    Returns PASS only when every sheet matches on all of those checks. PARTIAL means the
    counts match but values do not; FAIL names the first differences, with row indexes.

    Args:
        file: the .xlsx / .csv that was loaded (inside the workspace)
        db_name: the database to verify, e.g. "orders_xlsx"
        host/port/user: target server (empty = the platform's own server). A credential is NOT an argument — it arrives as PGPASSWORD from the agent's own Database configuration
        max_examples: how many differing rows to show per table (default 5)
        renames: a rename you made on purpose after the build, so it is not reported as a
            mismatch — "orders.sold_at=store_id,customers.status=tier"

    Returns:
        A per-table verdict table plus a final PASS / PARTIAL / FAIL line.
    """
    declared = {}
    for item in (renames or "").split(","):
        if "=" not in item:
            continue
        left, new = item.split("=", 1)
        if "." in left:
            tbl, old = left.rsplit(".", 1)
            declared[(tbl.strip().lower(), old.strip().lower())] = new.strip().lower()
    from pathlib import Path

    import psycopg2

    path, path_error = _resolve_agent_file(file)
    if path_error:
        return path_error
    sheets, error = _read_source_sheets(path)
    if error:
        return error

    try:
        target = _pg_conn_kwargs(host, port, user, dbname=db_name, ontology_key=ontology_key)
    except ValueError as exc:
        return f"Error: {exc}"
    try:
        conn = psycopg2.connect(**target)
    except Exception as exc:
        return f"Error: cannot connect to {db_name}: {exc}"
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()

    cur.execute("""select table_name from information_schema.columns
                    where table_schema='public' group by 1 order by 1""")
    db_tables = {r[0] for r in cur.fetchall()}

    out = [f"# 核对：{path.name} → {db_name} @ {target['host']}:{target['port']}"]
    failures = 0
    partials = 0
    seen = set()

    for sheet_name, (headers, body) in sheets.items():
        table = _ident(sheet_name, fallback="sheet")
        seen.add(table)
        if table not in db_tables:
            out.append(f"\n## [{sheet_name}] -> {table}: ✗ 表不存在")
            failures += 1
            continue

        cur.execute('select * from "' + table + '"')
        db_rows = cur.fetchall()
        db_cols = [d[0] for d in cur.description]

        file_rows = len(body)
        db_count = len(db_rows)

        # Names, not positions. The build names columns after the sheet's header, so a
        # column the file calls X must be a column the database calls X — unless the caller
        # declares the rename it made on purpose (`renames="orders.sold_at=store_id"`).
        # The file's headers go through `_column_names` — the same function the planner and the
        # build use — or this check lies in the safe-looking direction: a header like `时长_(分钟)`
        # is stored as `时长_分钟`, so comparing the raw header verbatim said "0/3562 rows equal"
        # about a load that was perfect (client/team-1). A `renames=` entry is still honoured
        # verbatim: it names a database column, which is already in its final spelling.
        auto_cols, _col_warnings = _column_names(headers, sheet_name)
        want = [declared.get((table, (h or "").strip().lower()), auto).lower()
                for h, auto in zip(headers, auto_cols)]
        have = [(c or "").strip().lower() for c in db_cols]
        missing_cols = [h for h in want if h not in have]
        extra_cols = [c for c in have if c not in want]
        col_ok = not missing_cols and not extra_cols and len(have) == len(want)
        reordered = False
        if col_ok and have != want:
            # Same names, different order (a rename applied, or the table was rebuilt by
            # hand): reorder the database rows to the file's order once, and every
            # positional comparison below stays meaningful.
            order = [have.index(w) for w in want]
            db_rows = [tuple(r[i] for i in order) for r in db_rows]
            db_cols = [db_cols[i] for i in order]
            reordered = True

        same_rows = 0
        diff_examples = []
        if col_ok and file_rows == db_count:
            file_ms = _multiset(body)
            db_ms = _multiset(db_rows)
            same_rows = sum((file_ms & db_ms).values())
            if same_rows != file_rows:
                for i, row in enumerate(body):
                    key = tuple(_canon(v) for v in row)
                    if db_ms.get(key, 0) == 0 and len(diff_examples) < max_examples:
                        # Pair by the first column, not by index: the database returns rows in
                        # whatever order it likes, so index-pairing showed a *different* row as
                        # the neighbour ("file row 0 vs db row 0" was two unrelated products).
                        head = _canon(row[0]) if row else None
                        db_row = next((r for r in db_rows if r and _canon(r[0]) == head), None)
                        diff_examples.append(("row", i, row, db_row if db_row is not None else "（库里没有对应行）"))

        # numeric aggregates — a count can match while every value sits in the wrong column
        agg_lines = []
        if col_ok:
            for i, col in enumerate(db_cols):
                numbers = []
                for row in body:
                    raw = row[i] if i < len(row) else None
                    try:
                        from decimal import Decimal as _D
                        if raw not in (None, ""):
                            numbers.append(_D(str(raw)))
                    except Exception:
                        numbers = []
                        break
                if not numbers or len(numbers) != file_rows:
                    continue
                cur.execute('select sum("' + col + '"), min("' + col + '"), max("' + col + '") from "'
                            + table + '"')
                dsum, dmin, dmax = cur.fetchone()
                fsum, fmin, fmax = sum(numbers), min(numbers), max(numbers)
                if dsum is None:
                    continue
                ok = (_canon(dsum) == _canon(fsum) and _canon(dmin) == _canon(fmin)
                      and _canon(dmax) == _canon(fmax))
                agg_lines.append(f"    {col}: sum {_canon(fsum)} vs {_canon(dsum)}"
                                 + ("" if ok else "  ✗"))
                if not ok:
                    diff_examples.append(("sum", col, _canon(fsum), _canon(dsum)))

        verdict = "PASS"
        problems = []
        if missing_cols or extra_cols:
            bit = []
            if missing_cols:
                bit.append("文件有库里没有：" + ", ".join(missing_cols))
            if extra_cols:
                bit.append("库里有文件没有：" + ", ".join(extra_cols))
            problems.append("列名不一致（" + "；".join(bit) + "）—— 改名/加删列后用 renames 声明")
        elif not col_ok:
            problems.append(f"列数 {len(headers)} vs {len(db_cols)}")
        if file_rows != db_count:
            problems.append(f"行数 {file_rows} vs {db_count}")
        if col_ok and file_rows == db_count and same_rows != file_rows:
            problems.append(f"{file_rows - same_rows} 行的值不一致")
        if problems:
            verdict = "FAIL" if (not col_ok or file_rows != db_count) else "PARTIAL"
            failures += 1 if verdict == "FAIL" else 0
            partials += 1 if verdict == "PARTIAL" else 0

        out.append(f"\n## [{sheet_name}] -> {table}: {verdict}")
        out.append(f"  行数 {file_rows} vs {db_count} | 列数 {len(headers)} vs {len(db_cols)} | "
                   f"一致的整行 {same_rows}/{file_rows}")
        if reordered:
            out.append("  列顺序不同（已按列名对齐后比较）")
        for problem in problems:
            out.append(f"  ✗ {problem}")
        out.extend(agg_lines[:8])
        # Both kinds of difference end up in the same list; unpacking was assuming 3 fields
        # for row diffs and 4 for aggregate diffs (`too many values to unpack`).
        for kind, where, left, right in diff_examples[:max_examples]:
            if kind == "sum":
                out.append(f"  ✗ 合计不符 {where}: 文件 {left} ≠ 库 {right}")
            else:
                out.append(f"  ✗ 第 {where} 行: 文件 {left} ≠ 库 {right}")

    extra = sorted(db_tables - seen)
    if extra:
        out.append("\n## 库里多出来的表（文件没有）")
        out.append("  " + ", ".join(extra) + "  ← 可能是上一次建库的残留")

    conn.close()
    if failures:
        out.append(f"\nFAIL — {failures} 张表对不上，别拿这个库回答业务问题。")
        return "\n".join(out)
    if partials:
        out.append(f"\nPARTIAL — 行数都对，但 {partials} 张表里有值对不上；先查清再报数。")
        return "\n".join(out)
    out.append("\nPASS — 每张表的行数、列和值都与文件一致。")
    return "\n".join(out)


@tool
def sqlite_load_csv(csv_content: str, table_name: str, db_path: str = ":memory:") -> str:
    """
    Load CSV data into a SQLite database.
    Utility function — infers column names from CSV header.

    Args:
        csv_content: CSV content as string (with header row)
        table_name: Name of the table to create
        db_path: Path to SQLite DB file or ":memory:"

    Returns:
        Status message with row count.
    """
    try:
        reader = _csv.DictReader(_io.StringIO(csv_content))
        rows = list(reader)
        if not rows:
            return "❌ CSV has no data rows."

        col_names = list(rows[0].keys())

        # Quote identifiers by doubling embedded quotes — never interpolate raw
        # CSV headers / table names into SQL unescaped.
        def _q(ident: str) -> str:
            return '"' + ident.replace('"', '""') + '"'

        if not _re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table_name):
            return ("❌ Invalid table_name: use letters, digits and underscores "
                    "only (got %r)." % table_name[:50])

        err = _validate_sqlite_db_path(db_path)
        if err:
            return err

        col_defs = ", ".join(f"{_q(c)} TEXT" for c in col_names)
        placeholders = ", ".join("?" for _ in col_names)

        conn = _sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute(f"DROP TABLE IF EXISTS {_q(table_name)}")
        cursor.execute(f'CREATE TABLE {_q(table_name)} ({col_defs})')

        for row in rows:
            values = [row.get(c, "") for c in col_names]
            col_list = ', '.join(_q(c) for c in col_names)
            cursor.execute(f'INSERT INTO {_q(table_name)} ({col_list}) VALUES ({placeholders})', values)

        conn.commit()
        conn.close()
        return f"✅ Loaded {len(rows)} rows into table '{table_name}' ({len(col_names)} columns: {', '.join(col_names)})"
    except Exception as e:
        return f"❌ CSV Load Error: {e}"


# =============================================================================
# Python Execution Tool
# =============================================================================

import sys as _sys
import subprocess as _subprocess
import tempfile as _tempfile
import textwrap as _textwrap

# Single source of truth for Neo4j HTTP connection config — read from
# the project-root .env via the centralized connection module.
from langgraph.connection import (
    NEO4J_HTTP_URL,
    NEO4J_HTTP_USER,
    NEO4J_HTTP_PASSWORD,
)


TOOL_PYTHON_EXECUTE_DESCRIPTION = """Execute Python code for data analysis and visualization.

Use with caution — code runs in an isolated subprocess (isolated mode, temporary
working directory, minimal env) but this is NOT a security sandbox. Only trusted
agents should call this tool.

Available libraries: pandas, matplotlib, numpy, json, csv, statistics, math, datetime, collections.

Use cases:
- Data analysis with pandas
- Chart generation with matplotlib
- Statistical calculations
- Data transformation

Args:
    code: Python code to execute (use print() to see output)
    timeout: Maximum execution time in seconds (default: 30)

Returns:
    stdout/stderr from the execution.

Examples:
    import pandas as pd
    import matplotlib.pyplot as plt
    data = {'x': [1,2,3], 'y': [4,5,6]}
    df = pd.DataFrame(data)
    print(df.describe())
    plt.plot(df['x'], df['y'])
    plt.savefig('/tmp/chart.png')
    print('Chart saved to /tmp/chart.png')
"""


def python_execute(code: str, timeout: int = 30) -> str:
    """
    Execute Python code and return stdout + stderr.

    **不可以用它连数据库**：解析文件、算数、生成报告、跑编译与门禁都可以；
    `psql` / `psycopg2` / `sqlalchemy` / `connect(...dbname)` 会被拒绝——
    数据只走 `db_query_agent` / `db_query_langgraph` / `db_execute` / `db_describe`。

    WARNING: Code runs in the same process. Only trusted agents should call this.

    Args:
        code: Python code to execute
        timeout: Max execution time in seconds

    Returns:
        Combined stdout and stderr output.
    """
    from core.tools.db_guard import refusal as _db_refusal

    _blocked = _db_refusal(code or "")
    if _blocked is not None:
        return _blocked
    try:
        # Wrap code to capture stdout
        wrapper_code = (
            "import sys, io, traceback\n"
            "_buffer = io.StringIO()\n"
            "sys.stdout = _buffer\n"
            "sys.stderr = _buffer\n"
            "try:\n"
            + _textwrap.indent(code, '    ') + "\n"
            "except Exception:\n"
            "    traceback.print_exc()\n"
            "finally:\n"
            "    sys.stdout = sys.__stdout__\n"
            "    sys.stderr = sys.__stderr__\n"
            "    print(_buffer.getvalue(), end='')\n"
        )
        with _tempfile.TemporaryDirectory() as tmpdir:
            result = _subprocess.run(
                # -I = isolated mode: ignores PYTHON* env vars and user
                # site-packages; cwd is a throwaway temp dir so the code can't
                # read/write repo files by relative path.
                [_sys.executable, "-I", "-c", wrapper_code],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=tmpdir,
                env={k: v for k, v in _os.environ.items() if k in ("PATH", "HOME", "TEMP", "TMPDIR")}
            )
        output = result.stdout or ""
        if result.stderr:
            output += f"\n--- stderr ---\n{result.stderr}"
        if result.returncode != 0 and not output:
            output = f"❌ Exit code: {result.returncode}"
        return output if output else "✅ Code executed (no output)"
    except _subprocess.TimeoutExpired:
        return f"❌ Timed out after {timeout}s"
    except Exception as e:
        return f"❌ Execution Error: {e}"


@tool
def db_query_langgraph(question: str, database: str = "") -> str:
    """
    用我：**用自然语言**问一个业务库（我按 LangGraph 固定步骤自己取 schema、写 SQL、自检、只读执行，再解释结论）。
    别用我：**你已经知道要跑哪条 SQL** 时用 `db_query_agent`——它直连数据库、一条往返、可批量，比我快也比我便宜；
    看结构用 `db_describe`；写数据用 `db_execute`。

    Ask a natural-language question and get an answer from a PostgreSQL database (read-only),
    through a hand-built LangGraph pipeline.

    Name says what it is: this is the LANGGRAPH one. `db_query_agent` is the direct one (you supply the
    SQL). Both reach the same server with the same role — this one just spends several model calls
    discovering tables, reading schemas, generating and checking the SQL first.

    Runs the hand-built LangGraph SQL agent: discovers tables, reads schemas,
    generates a PostgreSQL query, double-checks it, executes it read-only, and
    explains the result. Handles joins, aggregations, and multi-table questions.
    Use for questions like "how many employees are there", "which artist has
    the most albums", or "average track length per genre".

    Args:
        question: The natural-language SQL question to answer.
        database: Optional PostgreSQL database name to query. Empty uses the
            database of this agent's own Database setting, then the studio
            override / env SQL_POSTGRES_DB.

    Returns:
        The final answer text (not raw query results).

    Example:
        >>> db_query_langgraph("Which genre has the longest average track?", database="chinook")
    """
    from langgraph.tool_adapters import run_sql_agent

    # THE AGENT'S DATABASE, NOT THE DEPLOYMENT'S. `sql_setup_db` resolves its server from
    # SQL_POSTGRES_* / POSTGRES_*, i.e. the platform's own superuser; the graph would therefore
    # ignore an agent's Database setting and query as the deployment. The binding that `db_query_agent`
    # already follows (services/agent_database.bind_run_db_env) is passed here as the graph's
    # explicit per-call `connection` override, so both tools reach the same server with the same
    # role. `database` still selects WHICH database; the connection supplies the server and role.
    connection = None
    default_db = database or ""
    try:
        from services.agent_database import current_run_db_env

        run_env = current_run_db_env() or {}
        default_db = default_db or str(run_env.get("PGDATABASE") or "")
        if run_env:
            connection = {k.lower(): v for k, v in _pg_conn_kwargs(dbname=default_db).items()}
    except Exception:                                          # noqa: BLE001 — no binding: keep the graph's own defaults
        connection = None

    return run_sql_agent(question, database=default_db or None, connection=connection)


@tool
def neo4j_agent_tool(question: str, database: str = "") -> str:
    """
    Ask a natural-language question and get an answer from the Neo4j graph
    database (read-only).

    Runs the hand-built LangGraph Neo4j agent: discovers labels and
    relationships, reads schema details, generates a Cypher query,
    double-checks it, executes it read-only, and explains the result.
    Use for questions about nodes and relationships in the graph, e.g. "how
    many people have a Python skill" or "which skills are most common".

    Args:
        question: The natural-language Cypher/graph question to answer.
        database: Optional Neo4j database name to query. Empty uses the
            default (env NEO4J_DATABASE or the studio-selected database).

    Returns:
        The final answer text (not raw query results).

    Example:
        >>> neo4j_agent_tool("Which 3 skills are most common?", database="neo4j")
    """
    from langgraph.tool_adapters import run_neo4j_agent
    return run_neo4j_agent(question, database=database or None)


@tool
def neo4j_agent_advanced_tool(question: str, database: str = "") -> str:
    """
    Ask a natural-language question and get an answer from the connected
    Neo4j graph database (read-only), with automatic planning for complex
    questions.

    Runs the planner-based LangGraph Neo4j agent: it analyzes the question
    against the graph schema first — simple questions are answered with one
    Cypher query, while multi-hop / analytical questions are decomposed into
    a step-by-step plan, each step executed and monitored, then synthesized
    into the final answer. Works against ANY connected graph: node labels,
    relationship types and properties are discovered from the schema at
    runtime.

    Args:
        question: The natural-language graph question to answer.
        database: Optional Neo4j database name to query. Empty uses the
            default (env NEO4J_DATABASE or the studio-selected database).

    Returns:
        The final answer text (not raw query results).

    Example:
        >>> neo4j_agent_advanced_tool(
        ...     "Which nodes are most connected, and which relationships "
        ...     "connect them to the rest of the graph?")
    """
    from langgraph.tool_adapters import run_neo4j_agent_advanced
    return run_neo4j_agent_advanced(question, database=database or None)

# ───────────────────────────────────────────────────────────── ontology gate doc
#: Which gate families each build STAGE actually runs. Kept next to the tool (not in a doc) and
#: asserted against `features/ontology/stage_checks.py` by tests/test_context_cost_guards.py, so a
#: stage that starts running another gate cannot leave this answer stale.
STAGE_GATES = {
    "structure": ["check_structure"],
    "metrics": ["check_samples", "check_ontology_generic"],
    "board": ["check_dashboard", "check_ontology_generic"],
    "publish": [],          # the families come from the profile's gates.json declaration
    "build": [],            # a database stage: row counts, not a gate
    "plan": [],             # a plan document stage: no gate
}


def ontology_gate_doc(gate: str = "", profile: str = "", stage: str = "") -> str:
    """What a gate actually checks — read from the gate's own source, not from a summary.

    Use me instead of `sed`-ing a 800-line gate script: one call returns the gate's purpose
    (its module docstring) and every check label it prints, in order. That is the list a
    builder needs to make a declaration pass, and it costs one tool result instead of twenty
    shell results in the context.

    Arguments:
      gate     a gate id (`check_structure`, `check_samples`, `check_dashboard`,
               `check_ontology_generic`, `check_nl`, `check_metrics`, ...). Empty = list them.
      profile  optional profile settings path; when given, the profile's own declared gate
               families (`gates.json`) are printed too, so the list is "what THIS ontology is
               held to", not "every gate in the repo".
    """
    import json
    import pathlib
    import re as _re

    repo = pathlib.Path(__file__).resolve().parents[1]
    feature = repo / "features" / "ontology"
    dirs = [feature / "gates", repo / "scripts"]
    found = {}
    for d in dirs:
        if d.is_dir():
            for f in sorted(d.glob("check_*.py")):
                found[f.stem] = f

    if stage.strip():
        stage_key = stage.strip()
        families = STAGE_GATES.get(stage_key)
        if families is None:
            return ("no stage %r. Known stages: %s" % (stage_key, ", ".join(STAGE_GATES)))
        out = [f"stage: {stage_key}", ""]
        if not families:
            out.append("this stage runs no gate script — it is judged by files/rows, not by a gate")
            if stage_key == "publish":
                out.append("publish runs whatever `features/ontology/gates.json` declares for the key")
            return "\n".join(out)
        out.append(f"gates this stage runs ({len(families)}): {', '.join(families)}")
        for fam in families:
            path = found.get(fam)
            if path is None:
                out.append(f"  {fam}: (gate script missing)")
                continue
            text = path.read_text(encoding="utf-8")
            labels = []
            for m in _re.finditer(r'check(?:_true)?\(\s*[fr]?["\'](.+?)["\']', text):
                if m.group(1) not in labels:
                    labels.append(m.group(1))
            out.append("")
            out.append(f"  {fam} — {len(labels)} checks:")
            for label in labels:
                out.append(f"    - {label}")
        if profile.strip():
            try:
                from services import ontology_publish as _op
                key = pathlib.Path(profile).expanduser().parent.name
                out += ["", f"declared families for {key}: {_op.declared_families(key)}"]
            except Exception as exc:                                # noqa: BLE001
                out.append(f"(could not read the profile's gate declaration: {exc})")
        return "\n".join(out)

    if not gate.strip():
        lines = [f"{len(found)} gates (id → first line of its docstring):"]
        for name, f in sorted(found.items()):
            try:
                text = f.read_text(encoding="utf-8")
            except OSError:
                continue
            doc = _re.search(r'"""(.+?)(?:\n\n|""")', text, _re.S)
            first = " ".join((doc.group(1) if doc else "").split())[:150]
            lines.append(f"  {name:26} {first}")
        if profile.strip():
            try:
                from services import ontology_publish as _op
                p = json.loads(pathlib.Path(profile).expanduser().read_text(encoding="utf-8"))
                key = pathlib.Path(profile).expanduser().parent.name
                lines.append("")
                lines.append(f"declared families for {key}: {_op.declared_families(key)}")
            except Exception as exc:                                # noqa: BLE001
                lines.append(f"(could not read the profile's gate declaration: {exc})")
        return "\n".join(lines)

    name = gate.strip()
    path = found.get(name) or found.get(name if name.startswith("check_") else f"check_{name}")
    if path is None:
        return ("no gate %r. Known: %s" % (name, ", ".join(sorted(found))))
    text = path.read_text(encoding="utf-8")
    doc = _re.search(r'"""(.+?)"""', text, _re.S)
    purpose = " ".join((doc.group(1) if doc else "").split())
    labels = []
    for m in _re.finditer(r'check(?:_true)?\(\s*[fr]?["\'](.+?)["\']', text):
        label = m.group(1)
        if label not in labels:
            labels.append(label)
    out = [f"gate: {path.name}", "", "purpose:", purpose or "(no docstring)", ""]
    out.append(f"checks printed ({len(labels)}):")
    for label in labels:
        out.append(f"  - {label}")
    if profile.strip():
        try:
            from services import ontology_publish as _op
            key = pathlib.Path(profile).expanduser().parent.name
            out += ["", f"declared families for {key}: {_op.declared_families(key)}"]
        except Exception as exc:                                    # noqa: BLE001
            out.append(f"(could not read the profile's gate declaration: {exc})")
    out += ["", "Run it with:", f"  cd backend && .venv/bin/python features/ontology/gates/{path.name} --profile <profile settings.json>"]
    return "\n".join(out)

# ─────────────────────────────────────────────────────── ontology start pack
def ontology_start_pack(ontology_key: str) -> str:
    """Everything a build needs to START, derived from the profile — nothing case-specific baked in.

    Use me as the first call of a ticket: one answer replaces "ls the tree, grep for the gates,
    find another profile to copy, rediscover the connection". Measured 2026-11-26: the first ~40
    tool calls of a build were exactly that exploration, and every fact it found was already
    declared somewhere in the profile.

    Arguments:
      ontology_key  the key under features/ontology/profiles/ (e.g. "<name>_v<N>").
    """
    import json as _json
    import pathlib as _pl

    key = (ontology_key or "").strip()
    if not key:
        return "Error: ontology_key is required (e.g. the key ontology_register returned)."
    root = _pl.Path(__file__).resolve().parents[1]                 # backend/
    folder = root / "features" / "ontology" / "profiles" / key
    if not folder.is_dir():
        return (f"Error: no profile {key!r} under features/ontology/profiles/. "
                f"Registered keys are listed by `ls` on that directory; ask the manager which key is yours.")
    settings = None
    for name in (f"{key}_settings.json", "settings.json"):
        if (folder / name).is_file():
            settings = folder / name
            break
    if settings is None:
        return f"Error: {folder} has no *_settings.json — it is not an ontology profile."

    doc = _json.loads(settings.read_text(encoding="utf-8"))
    onto_dir = (folder / (doc.get("ontology_dir") or ".")).resolve()
    lines = [f"start pack for {key}", ""]

    lines.append("## profile")
    lines.append(f"  settings     {settings}")
    lines.append(f"  declarations {onto_dir}")
    lines.append(f"  overlay      {folder / (doc.get('overlay') or 'metrics_ext.ttl')}")
    lines.append(f"  namespace    {doc.get('ns')}")

    lines.append("")
    lines.append("## the database this ontology reads (declared, not guessed)")
    dsn = doc.get("dsn") or {}
    lines.append(f"  host/port    {dsn.get('host')}:{dsn.get('port')}   dbname={dsn.get('dbname')}")
    lines.append(f"  role         {dsn.get('user')}")
    if dsn.get("port") in (None, "", "5432") and str(dsn.get("host", "")).startswith("${"):
        lines.append("  → this DSN uses ${VAR:-default}; the deployment's variables decide the real server.")
    lines.append("  read it with: db_query_agent(db_name=<dbname>, ontology_key=<key>, sqls=[…])")
    lines.append("                db_describe(db_name=<dbname>, ontology_key=<key>)")
    lines.append("  never  with: shell psql / python psycopg2 (refused, and not in the usage ledger)")

    lines.append("")
    lines.append("## what the gates will demand (ask per stage, do not read the source)")
    lines.append('  ontology_gate_doc(stage="structure") · (stage="metrics") · (stage="board")')
    lines.append("  ontology_gate_doc() lists every gate id; ontology_gate_doc(gate=<id>) prints its checks")

    lines.append("")
    lines.append("## read once, then stop searching")
    docs = root.parent / "docs" / "system-architecture"
    for name, why in (("ontology-dsl.md", "the four minimal TTL shapes"),
                      ("platform-facts.md", "path bases, profile keys, remote databases"),
                      ("ontology-metrics-shapes.md", "metric/sample field shapes + refusal wording")):
        state = "" if (docs / name).is_file() else "   (missing — say so instead of grepping for it)"
        lines.append(f"  {docs / name}  — {why}{state}")

    lines.append("")
    lines.append("## do not search for these")
    lines.append(f"  · another ontology's TTL as an example (the DSL doc is the example)")
    lines.append(f"  · retired keys (registry: {root / 'features' / 'ontology' / 'profiles' / '_versions.json'}"
                 f" — anything marked retired is history)")
    lines.append(f"  · .archive/ and .staging/ trees (never the answer)")
    lines.append(f"  · the gate implementations (gate_doc answers the question; read a gate only if a")
    lines.append(f"    specific check's JUDGEMENT is what you need, and then only that function)")
    lines.append("")
    lines.append("## the four path bases")
    lines.append("  file tools (read_file/…)  → agent workspace root:  work/<key>/…   (= /work/<key>/…)")
    lines.append("  shell (execute)           → backend/               features/ontology/…")
    lines.append("  docs                      → repo root              ../docs/system-architecture/…  (from backend)")
    lines.append("  profile                   → features/ontology/profiles/<key>/")
    return "\n".join(lines)

