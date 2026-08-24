"""L1 — market headlines via MarketWatch's RSS feed, ported unchanged from
jarvis.py's `fetch_top_headlines()` (a markets-focused feed, not
MarketWatch's general "top stories", which is mostly unrelated personal-
finance content)."""

from __future__ import annotations

import logging
import ssl
import urllib.request
import xml.etree.ElementTree as ET

import certifi

log = logging.getLogger("jarvis.capabilities.tools.headlines")

MARKETWATCH_RSS_URL = "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain"
NEWS_HEADLINE_COUNT = 3
NEWS_FETCH_TIMEOUT_S = 6

_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


def fetch_top_headlines(count: int = NEWS_HEADLINE_COUNT) -> list[str]:
    try:
        req = urllib.request.Request(MARKETWATCH_RSS_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=NEWS_FETCH_TIMEOUT_S, context=_SSL_CONTEXT) as resp:
            raw = resp.read()
        root = ET.fromstring(raw)
        titles = [(item.findtext("title") or "").strip() for item in root.iter("item")]
        return [t for t in titles if t][:count]
    except Exception as e:
        log.warning("Could not fetch headlines: %s", e)
        return []
