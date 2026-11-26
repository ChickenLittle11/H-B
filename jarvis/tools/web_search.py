from __future__ import annotations

import html
import ipaddress
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlparse

import httpx

from jarvis.tools.context import ToolContext, ToolFunction

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.DOTALL | re.IGNORECASE)
_DDG_LINK_RE = re.compile(
    r'<a[^>]*class="result__a"[^>]*href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_DDG_SNIPPET_RE = re.compile(
    r'<a[^>]*class="result__snippet"[^>]*>(?P<snippet>.*?)</a>|<div[^>]*class="result__snippet"[^>]*>(?P<snippet2>.*?)</div>',
    re.DOTALL | re.IGNORECASE,
)


def _strip_html(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", raw))).strip()


def _is_safe_public_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except ValueError:
        pass
    return True


def _fetch_article_text(url: str, max_chars: int = 6000) -> dict[str, Any]:
    if not _is_safe_public_url(url):
        return {"ok": False, "errore": "URL non valido o non pubblico."}
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
    }
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
            resp = client.get(url.strip())
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "").lower()
            if "html" not in ctype and "text" not in ctype:
                return {"ok": False, "errore": f"Contenuto non testuale ({ctype})."}
            raw_html = resp.text[:250_000]
    except Exception as exc:
        return {"ok": False, "errore": f"Impossibile aprire il link: {exc}"}

    title_match = _TITLE_RE.search(raw_html)
    title = _strip_html(title_match.group(1)) if title_match else ""
    cleaned_html = _SCRIPT_STYLE_RE.sub(" ", raw_html)
    text = _strip_html(cleaned_html)
    if not text:
        return {"ok": False, "errore": "Pagina vuota o protetta da JavaScript."}
    return {"ok": True, "url": url.strip(), "titolo": title[:200], "testo": text[:max_chars]}


def _search_tavily(query: str, api_key: str, max_results: int = 5) -> dict[str, Any] | None:
    """Tavily AI Search (1.000 ricerche/mese gratis — risultati web reali ottimizzati per AI)."""
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": api_key,
                "query": query,
                "search_depth": "basic",
                "include_answer": True,
                "max_results": max_results,
            },
        )
        resp.raise_for_status()
        data = resp.json()
    results = [
        {
            "titolo": str(item.get("title", "")),
            "estratto": str(item.get("content", ""))[:400],
            "url": str(item.get("url", "")),
        }
        for item in (data.get("results") or [])[:max_results]
    ]
    if not results and not data.get("answer"):
        return None
    return {
        "ok": True,
        "fonte": "tavily",
        "query": query,
        "risposta_diretta": str(data.get("answer") or ""),
        "risultati": results,
    }


def _search_serper(query: str, api_key: str, max_results: int = 5) -> dict[str, Any] | None:
    """Serper.dev Google Search (2.500 ricerche Google VERE gratis)."""
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            json={"q": query, "gl": "it", "hl": "it", "num": max_results},
        )
        resp.raise_for_status()
        data = resp.json()

    direct = ""
    answer_box = data.get("answerBox") or {}
    if answer_box:
        direct = str(answer_box.get("answer") or answer_box.get("snippet") or "")
    elif data.get("knowledgeGraph"):
        kg = data["knowledgeGraph"]
        direct = f"{kg.get('title', '')}: {kg.get('description', '')}".strip(": ")

    results = [
        {
            "titolo": str(item.get("title", "")),
            "estratto": str(item.get("snippet", ""))[:350],
            "url": str(item.get("link", "")),
        }
        for item in (data.get("organic") or [])[:max_results]
    ]
    if not results and not direct:
        return None
    return {
        "ok": True,
        "fonte": "google_serper",
        "query": query,
        "risposta_diretta": direct,
        "risultati": results,
    }


def _search_duckduckgo(query: str, max_results: int = 5) -> list[dict[str, str]]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
    }
    with httpx.Client(timeout=8.0, follow_redirects=True, headers=headers) as client:
        resp = client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query, "kl": "it-it"},
        )
        resp.raise_for_status()
        body = resp.text

    titles = list(_DDG_LINK_RE.finditer(body))
    snippets = list(_DDG_SNIPPET_RE.finditer(body))
    results: list[dict[str, str]] = []
    for idx, match in enumerate(titles[:max_results]):
        title = _strip_html(match.group("title"))
        snippet_raw = ""
        if idx < len(snippets):
            snippet_raw = snippets[idx].group("snippet") or snippets[idx].group("snippet2") or ""
        snippet = _strip_html(snippet_raw)
        if title:
            results.append({"titolo": title, "estratto": snippet[:300]})
    return results


def _search_google_news_it(query: str, max_results: int = 5) -> list[dict[str, str]]:
    """Google News Italia RSS (0€, zero blocchi da cloud, notizie fresche di oggi!)."""
    with httpx.Client(timeout=8.0, follow_redirects=True) as client:
        resp = client.get(
            "https://news.google.com/rss/search",
            params={"q": query, "hl": "it", "gl": "IT", "ceid": "IT:it"},
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.text)

    results: list[dict[str, str]] = []
    for item in root.findall(".//item")[:max_results]:
        title = (item.findtext("title") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        source = (item.findtext("source") or "").strip()
        if title:
            results.append(
                {
                    "titolo": title,
                    "estratto": f"Fonte: {source} ({pub_date})" if source else pub_date,
                }
            )
    return results


def _search_wikipedia_it(query: str, max_results: int = 3) -> list[dict[str, str]]:
    headers = {"User-Agent": "JarvisPersonalAssistant/3.0 (https://github.com)"}
    with httpx.Client(timeout=8.0, headers=headers) as client:
        resp = client.get(
            "https://it.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": max_results,
                "format": "json",
            },
        )
        resp.raise_for_status()
        items = resp.json().get("query", {}).get("search", [])
    return [
        {"titolo": str(item.get("title", "")), "estratto": _strip_html(str(item.get("snippet", "")))}
        for item in items
    ]


def build_web_search_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Ricerca Web live & Lettura/Riassunto Link (Tavily / Serper Google / Google News / DuckDuckGo)."""

    def cerca_sul_web(query: str) -> dict[str, Any]:
        """Cerca informazioni aggiornate su internet (notizie, risultati sportivi, orari, prezzi, fatti recenti).

        Args:
            query: Frase di ricerca chiara in italiano (es. "risultato Inter ieri", "notizie oggi Italia").
        """
        q = query.strip()
        if not q:
            return {"ok": False, "errore": "Inserisci qualcosa da cercare."}

        # 1. Tavily AI Search (qualità top per agenti AI, 1000/mese gratis)
        if ctx.settings.tavily_api_key:
            try:
                res = _search_tavily(q, ctx.settings.tavily_api_key)
                if res:
                    return res
            except Exception:
                pass

        # 2. Serper.dev Google Search vero (2500 ricerche Google gratis)
        if ctx.settings.serper_api_key:
            try:
                res = _search_serper(q, ctx.settings.serper_api_key)
                if res:
                    return res
            except Exception:
                pass

        # 3. DuckDuckGo Web (gratis senza chiave)
        ddg_results: list[dict[str, str]] = []
        try:
            ddg_results = _search_duckduckgo(q)
        except Exception:
            ddg_results = []
        if ddg_results:
            return {"ok": True, "fonte": "duckduckgo", "query": q, "risultati": ddg_results}

        # 4. Google News Italia RSS (gratis, zero blocchi su Render, ottimo per notizie/sport/attualità!)
        news_results: list[dict[str, str]] = []
        try:
            news_results = _search_google_news_it(q)
        except Exception:
            news_results = []
        if news_results:
            return {"ok": True, "fonte": "google_news_it", "query": q, "risultati": news_results}

        # 5. Wikipedia Italia solo come ultima spiaggia enciclopedica
        try:
            wiki_results = _search_wikipedia_it(q)
            if wiki_results:
                return {"ok": True, "fonte": "wikipedia", "query": q, "risultati": wiki_results}
        except Exception as exc:
            return {"ok": False, "errore": f"Ricerca web temporaneamente non disponibile: {exc}"}

        return {"ok": False, "errore": f"Nessun risultato trovato per '{q}'."}

    def leggi_link(url: str) -> dict[str, Any]:
        """Scarica e legge il testo di un articolo o pagina web per riassumerlo all'utente (ottimo anche da ascoltare in auto).

        Args:
            url: Indirizzo web completo che inizia con http:// o https://.
        """
        return _fetch_article_text(url)

    return [cerca_sul_web, leggi_link]
