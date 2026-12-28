"""Research without paid Gemini: free web search, then a free model writes the research JSON (KB_RESEARCH=free).

The paid research step used Gemini with Google Search. Its prepaid credits ran out on 23.11.2026 (HTTP 402) and the
owner chose to run without paid search (D-20261116-SYNTHESIS-CEILING, GEMINI_SPEND_20261123). Here a search provider
returns up to five pages per event (Exa first, Tavily when Exa gives nothing), and a free model turns the news, our
archive and those pages into the same RESEARCH_SCHEMA the paid route produced. Nothing is trusted from the model:
the pilot fetches every cited page and build_facts keeps only rows the pages support.

A search failure never stops the run: the event is researched from the news and the archive alone.
"""
import json
import os
import re
import threading
import urllib.error
import urllib.request
from datetime import date, timedelta

from .prompts import RESEARCH_SCHEMA

EXA_URL = "https://api.exa.ai/search"
TAVILY_URL = "https://api.tavily.com/search"
FIRECRAWL_URL = "https://api.firecrawl.dev/v2/search"
LINKUP_URL = "https://api.linkup.so/v1/search"
RESULTS = 5
SNIPPET = 3000            # 08.12: with 1200 characters a page gave the model ~2 dated steps on average
DEFAULT_CAP = 20          # topics per run, with fallback between providers (D2RC-01)
TERMINAL_HTTP = {
    "exa": {401, 402},
    "tavily": {401, 402, 432},
    "firecrawl": {401, 402, 403, 429},  # do not retry an anonymous access or IP quota refusal in this run
    "linkup": {401, 402, 403, 429},  # 429 is also returned when the prepaid balance runs out
}

FREE_RESEARCH_SYSTEM = """You are the research desk of a defence-industry analysis service (BD, procurement, supply
chain readers). For one news event you build the background an analyst needs: the event is placed in its programme,
its topic chronology with the status of money, the policy behind it, and the supply chain under it.

You do not search the web yourself. You receive the news, items from our own archive, and numbered web sources found
for this event (url, title, text). Use ONLY these; do not answer from memory. Prefer primary sources (governments,
parliaments, the EU, NATO, procurement and export notices, company press releases) over media.

Timeline: list EVERY earlier dated step of the same programme or topic that any source states - contracts,
orders, approvals, budgets, tenders, selections, deliveries, tests, launches - from the web sources, our archive
and the news itself, oldest first, up to 15. Each step is one row with the date its source gives. Three or more
dated steps are needed for an analysis; do not stop at one or two when the sources state more.

Rules:
- Every timeline, supply_chain and restrictions row and every document must name where it comes from: source_url is
  exactly the url of one listed web source or of one news item, or archive_id is the id of one archive item.
- Write a row only when its source states it. If the sources say nothing about the history or the supply chain,
  return empty lists. An empty list is correct; an invented row is an error.
- Dates as YYYY-MM-DD (use -01 for an unknown day or month and set precision). Amounts only as the source gives them.
- primary_source is the original announcement of THIS event among the sources, otherwise the first news item."""


def http_post(url, headers, body, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers=dict({"Content-Type": "application/json", "User-Agent": "bohun-kb/1"}, **headers))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def exa(key, query, transport=http_post, before=None):
    body = {"query": query, "type": "auto", "numResults": RESULTS, "contents": {"text": {"maxCharacters": SNIPPET}}}
    if before:  # only pages published before the event: its earlier steps, not re-reports of the news itself
        body["endPublishedDate"] = before + "T00:00:00.000Z"
    data = transport(EXA_URL, {"x-api-key": key}, body)
    return [{"uri": r.get("url"), "title": r.get("title") or "", "text": (r.get("text") or "")[:SNIPPET]}
            for r in (data or {}).get("results") or [] if isinstance(r, dict) and r.get("url")]


def tavily(key, query, transport=http_post, before=None):  # no date filter: the fallback stays as proven
    data = transport(TAVILY_URL, {"Authorization": "Bearer " + key},
                     {"query": query, "search_depth": "basic", "max_results": RESULTS, "topic": "general"})
    return [{"uri": r.get("url"), "title": r.get("title") or "", "text": (r.get("content") or "")[:SNIPPET]}
            for r in (data or {}).get("results") or [] if isinstance(r, dict) and r.get("url")]


def firecrawl(query, transport=http_post, before=None):
    """Keyless Instant Search, returning snippets without requesting page scraping."""
    body = {"query": query, "sources": ["web"], "limit": RESULTS, "lane": "instant"}
    if before:
        body["date"] = {"to": (date.fromisoformat(before) - timedelta(days=1)).isoformat()}
    response = transport(FIRECRAWL_URL, {}, body)
    if not isinstance(response, dict) or response.get("success") is not True:
        raise ValueError("invalid Firecrawl response")
    return search_sources((response.get("data") or {}).get("web") or [], "title", "description")


def linkup(key, query, transport=http_post, before=None):
    """Standard search against the prepaid credit balance, at $0.005 per successful request."""
    body = {"q": query, "depth": "standard", "outputType": "searchResults", "maxResults": RESULTS,
            "includeImages": False}
    if before:
        body["toDate"] = (date.fromisoformat(before) - timedelta(days=1)).isoformat()
    response = transport(LINKUP_URL, {"Authorization": "Bearer " + key}, body)
    if not isinstance(response, dict) or not isinstance(response.get("results"), list):
        raise ValueError("invalid Linkup response")
    return search_sources(response["results"], "name", "content")


def search_sources(results, title_field, text_field):
    sources = []
    for row in results:
        if not isinstance(row, dict):
            continue
        url = row.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            continue
        title, description = row.get(title_field), row.get(text_field)
        sources.append({"uri": url, "title": title if isinstance(title, str) else "",
                        "text": description[:SNIPPET] if isinstance(description, str) else ""})
        if len(sources) == RESULTS:
            break
    return sources


def key_line(text):
    """The key out of a secret that may carry a label and notes (19.11: EXA_API_KEY was set from the whole key file;
    05.12: 20 of 20 Exa calls per run failed with ValueError before HTTP). Same rule as A1SD providers.key_line: the
    one line of 20+ letters, digits, dots, dashes or underscores. A value that still is not one header-safe line gives
    "" (provider skipped) instead of a request that can only fail."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    keys = [l for l in lines if re.fullmatch(r"[\w.-]{20,}", l)]
    if len(keys) == 1:
        return keys[0]
    return lines[0] if len(lines) == 1 and re.fullmatch(r"[\x21-\x7e]+", lines[0]) else ""


class FreeSearch:
    """Search up to `cap` topics per run, trying the available providers in order."""

    def __init__(self, providers, cap=DEFAULT_CAP, provider_caps=None):
        self.providers, self.cap = providers, cap
        self.used, self.lock = 0, threading.Lock()
        self.disabled = {}
        self.stats = {"queries": 0, "skipped_cap": 0, "skipped_unavailable": 0,
                      "attempts": {}, "by_provider": {}, "errors": {}, "disabled": self.disabled,
                      "provider_caps": dict(provider_caps or {})}

    @classmethod
    def from_env(cls, env=os.environ, transport=http_post):
        providers = []
        for name, fn, var in (("exa", exa, "EXA_API_KEY"), ("tavily", tavily, "TAVILY_API_KEY")):
            key = key_line(env.get(var) or "")
            if key:
                providers.append((name, lambda q, before=None, fn=fn, key=key: fn(key, q, transport, before)))
        firecrawl_cap = int(env.get("KB_FIRECRAWL_SEARCH_CAP") or 0)
        provider_caps = {}
        if firecrawl_cap > 0:
            providers.append(("firecrawl", lambda q, before=None: firecrawl(q, transport, before)))
            provider_caps["firecrawl"] = firecrawl_cap
        linkup_key = key_line(env.get("LINKUP_API_KEY") or "")
        if linkup_key:
            providers.append(("linkup", lambda q, before=None: linkup(linkup_key, q, transport, before)))
        return cls(providers, int(env.get("KB_FREE_SEARCH_CAP") or DEFAULT_CAP), provider_caps)

    def _note(self, bucket, key):
        self.stats[bucket][key] = self.stats[bucket].get(key, 0) + 1

    def _available(self, name):
        limit = self.stats["provider_caps"].get(name)
        return name not in self.disabled and (limit is None or self.stats["attempts"].get(name, 0) < limit)

    def __call__(self, query, before=None):
        with self.lock:
            if not any(self._available(name) for name, _ in self.providers):
                self.stats["skipped_unavailable"] += 1
                return []
            if self.used >= self.cap:
                self.stats["skipped_cap"] += 1
                return []
            self.used += 1
            self.stats["queries"] += 1
        for name, call in self.providers:
            with self.lock:
                if not self._available(name):
                    continue
                self._note("attempts", name)
            try:
                rows = call(query, before=before)
            except urllib.error.HTTPError as exc:
                with self.lock:
                    self._note("errors", "%s_http_%d" % (name, exc.code))
                    if exc.code in TERMINAL_HTTP.get(name, ()):
                        self.disabled[name] = exc.code
                continue
            except Exception as exc:
                with self.lock:
                    self._note("errors", "%s_%s" % (name, type(exc).__name__))
                continue
            if rows:
                with self.lock:
                    self._note("by_provider", name)
                return rows
        return []


# Names the grouping gives when there is no programme (05.12: "core defence" for 20 of 69 groups); a query on them
# finds nothing about the event.
GENERIC_PROGRAMMES = {"", "core defence", "defence", "defense", "other", "none", "n/a", "unknown"}


def query_for(ev):
    """A query for the history behind the event, not for the event itself (05.12: the headline as the query found
    the same news, its re-reports or essays, and 47 of 50 held events had 0-2 dated steps). The subject is the
    programme, else the main organisation, else the headline; the group's distinctive terms narrow it."""
    items, group = ev["items"], ev["group"]
    head = items[0]["title"]
    programme = (group.get("programme") or "").strip()
    if programme.lower().replace("-", " ") in GENERIC_PROGRAMMES:
        programme = ""
    subject = programme or next(
        (o.strip() for o in group.get("organisations") or [] if isinstance(o, str) and o.strip()), "") or head
    terms = [t.strip() for t in group.get("terms") or [] if isinstance(t, str) and t.strip()
             and t.strip().lower() not in subject.lower()][:3]
    return ("%s %s: earlier contracts, decisions, deliveries and milestones"
            % (subject, " ".join(terms))).replace("  ", " ")[:300]


def before_for(ev):
    """The event day (earliest item): the search keeps pages published before it."""
    days = sorted(it["published"][:10] for it in ev["items"] if it.get("published"))
    return days[0] if days else None


def request(cheap, ev, sources):
    """A FreeModel request returning RESEARCH_SCHEMA for one event from news, archive and found web sources."""
    packet = {"news": [{"url": it["url"], "title": it["title"], "outlet": it["outlet"], "date": it["published"][:10],
                        "text": it["text"][:6000]} for it in ev["items"]],
              "programme_hint": ev["group"].get("programme"), "topic": ev["topic"],
              "web_sources": [{"n": k + 1, "url": s["uri"], "title": s["title"], "text": s["text"]}
                              for k, s in enumerate(sources)],
              "our_archive": [{"archive_id": a["archive_id"], "date": a["date"], "title": a["title"],
                               "url": a["url"], "text": a["text"][:600]} for a in ev["archive"]],
              "dossier_known": [{"date": e["row"].get("date"), "what": e["row"].get("what") or e["row"].get("lower")}
                                for e in ev["dossier"]]}
    task = ("Event: %s (%s). Build the research JSON for this event from the material below only."
            % (ev["items"][0]["title"], ev["items"][0]["published"][:10]))
    return cheap.request(FREE_RESEARCH_SYSTEM, packet, RESEARCH_SCHEMA, max_output=8000, task=task, step="research")


def info(sources, searched):
    """The rinfo the pilot expects from the paid route: the found pages stand in for Google's grounding chunks."""
    return {"search_queries": 1 if searched else 0, "supports": [], "cost_micro_usd": 0,
            "grounding_chunks": [{"uri": s["uri"], "title": s["title"]} for s in sources]}
