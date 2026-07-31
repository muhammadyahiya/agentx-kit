"""Built-in tools usable by agents: keyless web search, safe URL fetch,
a sandboxed calculator, and a keyless weather lookup.

* ``web_search`` uses ``ddgs`` (DuckDuckGo) when available.
* ``fetch_url`` performs a safe GET with a size cap and HTML strip.
* ``calculate`` evaluates arithmetic via a whitelisted ``ast`` walk (no ``eval``).
* ``get_weather`` uses Open-Meteo's free, keyless geocoding + forecast APIs.

``web_search``/``fetch_url`` are used by ``AutonomousAgent`` and ``ResearchAgent``
— extracted here to keep the implementation in one place.
"""
from __future__ import annotations

import ast
import json
import logging
import math
import operator
import re
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)


def fetch_url(url: str, max_chars: int = 8000, timeout: int = 15) -> str:
    """Fetch ``url`` and return a plain-text (HTML-stripped) snippet.

    Args:
        url: HTTP/HTTPS URL to fetch.
        max_chars: Truncate the returned string to this many characters.
        timeout: Socket timeout in seconds.

    Only ``http://`` and ``https://`` URLs are honoured — attempts to use
    ``file://`` or other schemes are rejected.  Returns a diagnostic string on
    error rather than raising, so LLM tool-callers can recover gracefully.
    """
    if not url or not isinstance(url, str):
        return "fetch_url error: url must be a non-empty string"
    scheme = url.split(":", 1)[0].lower()
    if scheme not in ("http", "https"):
        return f"fetch_url error: only http/https URLs are allowed (got {scheme!r})"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "agentx-bot/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(65536).decode("utf-8", errors="replace")
        text = re.sub(r"<[^>]+>", " ", raw)
        text = re.sub(r"\s{2,}", " ", text).strip()
        return text[:max_chars]
    except urllib.error.HTTPError as exc:
        return f"fetch_url HTTP error: {exc.code} {exc.reason}"
    except urllib.error.URLError as exc:
        return f"fetch_url URL error: {exc.reason}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("fetch_url unexpected error for %s: %s", url, exc)
        return f"fetch_url error: {exc}"


def web_search(query: str, max_results: int = 5) -> str:
    """Run a DuckDuckGo text search and return a formatted string."""
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS  # older package name
        except ImportError:
            return "Web search unavailable (install `ddgs`)."
    try:
        lines = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                title = r.get("title", "")
                body = r.get("body", "")
                url = r.get("href", r.get("url", ""))
                lines.append(f"- {title}\n  {body}\n  {url}")
        return "\n".join(lines) if lines else f"No results for '{query}'."
    except Exception as exc:  # noqa: BLE001
        logger.warning("web_search failed: %s", exc)
        return f"Web search error: {exc!r}"


def make_web_search_tool():
    """Return ``web_search`` wrapped as a LangChain ``@tool`` (lazy import)."""
    from langchain_core.tools import tool

    @tool
    def web_search_tool(query: str) -> str:
        """Search the public web for up-to-date information. Input a concise query."""
        return web_search(query)

    return web_search_tool


# ──────────────────────────────────────────────────────────────────────────────
# Calculator — safe arithmetic via a whitelisted ``ast`` walk (no ``eval``)
# ──────────────────────────────────────────────────────────────────────────────

_ALLOWED_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_ALLOWED_UNARYOPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_ALLOWED_FUNCS = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos,
    "log": math.log, "pow": math.pow, "abs": abs,
}
_MAX_POW_MAGNITUDE = 1000  # reject `x ** y` if |x| or |y| exceeds this (blocks e.g. 2**2**2**2**2)


def _eval_calc_node(node: ast.AST):
    """Recursively evaluate an `ast` node, rejecting anything not explicitly allowed.

    This is a whitelist walk (fail-closed on unrecognized node types), not a
    blacklist, so it stays safe even as `ast` gains new node types across
    Python versions — there is no path here to attribute access, subscripting,
    name lookup, or calling anything but the few `math` functions below.
    """
    if isinstance(node, ast.Expression):
        return _eval_calc_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"unsupported constant: {node.value!r}")
        return node.value
    if isinstance(node, ast.BinOp):
        op_func = _ALLOWED_BINOPS.get(type(node.op))
        if op_func is None:
            raise ValueError(f"unsupported operator: {type(node.op).__name__}")
        left = _eval_calc_node(node.left)
        right = _eval_calc_node(node.right)
        if isinstance(node.op, ast.Pow) and (abs(left) > _MAX_POW_MAGNITUDE or abs(right) > _MAX_POW_MAGNITUDE):
            raise ValueError("exponent or base too large")
        return op_func(left, right)
    if isinstance(node, ast.UnaryOp):
        op_func = _ALLOWED_UNARYOPS.get(type(node.op))
        if op_func is None:
            raise ValueError(f"unsupported unary operator: {type(node.op).__name__}")
        return op_func(_eval_calc_node(node.operand))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            raise ValueError("only sqrt/sin/cos/log/pow/abs may be called")
        if node.keywords:
            raise ValueError("keyword arguments are not supported")
        args = [_eval_calc_node(a) for a in node.args]
        return _ALLOWED_FUNCS[node.func.id](*args)
    raise ValueError(f"unsupported expression: {type(node).__name__}")


def calculate(expression: str) -> dict:
    """Safely evaluate an arithmetic expression.

    Supports ``+ - * / // % **`` and ``sqrt/sin/cos/log/pow/abs`` — nothing
    else. Parsed and walked as an `ast` whitelist rather than `eval`/`exec`, so
    there is no path to attribute access, name lookup, imports, or arbitrary
    calls. Returns ``{"ok": False, "error": ...}`` instead of raising on bad
    input.
    """
    if not expression or not isinstance(expression, str):
        return {"ok": False, "error": "expression must be a non-empty string"}
    try:
        tree = ast.parse(expression, mode="eval")
        result = _eval_calc_node(tree)
    except ZeroDivisionError:
        return {"ok": False, "error": "division by zero"}
    except (ValueError, SyntaxError, TypeError, OverflowError) as exc:
        return {"ok": False, "error": f"invalid expression: {exc}"}
    return {"ok": True, "result": result}


# ──────────────────────────────────────────────────────────────────────────────
# Weather — keyless lookup via Open-Meteo (geocoding + forecast)
# ──────────────────────────────────────────────────────────────────────────────

def get_weather(location: str, timeout: int = 10) -> dict:
    """Look up current weather for ``location`` using Open-Meteo's free, keyless API.

    Geocodes ``location`` to lat/lon, then fetches current conditions. Returns a
    diagnostic dict (``{"ok": False, "error": ...}``) instead of raising on any
    network error or unknown location.
    """
    if not location or not isinstance(location, str):
        return {"ok": False, "error": "location must be a non-empty string"}
    try:
        geo_url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": location, "count": 1}
        )
        with urllib.request.urlopen(geo_url, timeout=timeout) as resp:
            geo = json.loads(resp.read().decode("utf-8"))
        results = geo.get("results") or []
        if not results:
            return {"ok": False, "error": f"no location found for {location!r}"}
        place = results[0]
        lat, lon = place["latitude"], place["longitude"]

        forecast_url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(
            {"latitude": lat, "longitude": lon, "current_weather": "true"}
        )
        with urllib.request.urlopen(forecast_url, timeout=timeout) as resp:
            forecast = json.loads(resp.read().decode("utf-8"))
        current = forecast.get("current_weather")
        if not current:
            return {"ok": False, "error": "forecast API returned no current_weather"}

        return {
            "ok": True,
            "location": place.get("name", location),
            "country": place.get("country", ""),
            "latitude": lat,
            "longitude": lon,
            "temperature_c": current.get("temperature"),
            "windspeed_kmh": current.get("windspeed"),
            "weather_code": current.get("weathercode"),
            "observed_at": current.get("time"),
        }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"weather HTTP error: {exc.code} {exc.reason}"}
    except urllib.error.URLError as exc:
        return {"ok": False, "error": f"weather URL error: {exc.reason}"}
    except (KeyError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"unexpected weather API response: {exc}"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("get_weather unexpected error for %s: %s", location, exc)
        return {"ok": False, "error": f"get_weather error: {exc}"}
