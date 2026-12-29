#!/usr/bin/env python3
"""Turn two official update APIs into Atom feeds for FreshRSS.

Mojang publishes Java Edition release notes as JSON and PaperMC publishes
stable Paper builds as JSON; neither has an RSS/Atom feed. This small server
fetches those JSON documents, filters out previews (snapshots and alpha/beta
builds), and serves one Atom feed per source. Responses are cached so a feed
reader polling every half hour does not hit the upstream APIs per request.
"""

from __future__ import annotations

import html
import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr

MOJANG_PATCH_NOTES_URL = "https://launchercontent.mojang.com/v2/javaPatchNotes.json"
MOJANG_CONTENT_ROOT = "https://launchercontent.mojang.com/v2/"
MINECRAFT_ARTICLE_ROOT = "https://www.minecraft.net/en-us/article/minecraft-java-edition-"
PAPER_PROJECT_URL = "https://fill.papermc.io/v3/projects/paper"
PAPER_BUILDS_URL = "https://fill.papermc.io/v3/projects/paper/versions/{version}/builds"
PAPER_DOWNLOADS_URL = "https://papermc.io/downloads/paper"

USER_AGENT = "homelab-feed-bridge/1.0 (+https://github.com/vyrtualsynthese/homelab)"
FEED_TTL = int(os.environ.get("FEED_CACHE_SECONDS", "900"))
MAX_ITEMS = int(os.environ.get("FEED_MAX_ITEMS", "10"))
PAPER_VERSION_WINDOW = int(os.environ.get("PAPER_VERSION_WINDOW", "4"))
DETAIL_TTL = 86400

_JSON_CACHE = {}
_FEED_CACHE = {}
_LOCK = threading.Lock()
_BUILD_LOCK = threading.Lock()


def log():
    return logging.getLogger("feed-bridge")


def fetch_json(url, ttl=FEED_TTL):
    """Fetch one JSON document, serving the stale copy if upstream fails."""
    now = time.monotonic()
    with _LOCK:
        cached = _JSON_CACHE.get(url)
        if cached and cached[0] > now:
            return cached[1]
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.load(response)
    except Exception:
        with _LOCK:
            cached = _JSON_CACHE.get(url)
        if cached:
            log().warning("serving stale JSON for %s", url)
            return cached[1]
        raise
    with _LOCK:
        _JSON_CACHE[url] = (time.monotonic() + ttl, data)
    return data


def iso_date(value):
    """Normalize an ISO timestamp to RFC 3339 UTC, or now when absent."""
    if value:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def absolute_mojang_url(url):
    if not url:
        return ""
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return "https://launchercontent.mojang.com" + ("" if url.startswith("/") else "/") + url


def minecraft_items():
    """Java Edition releases only: snapshots and release candidates are out."""
    index = fetch_json(MOJANG_PATCH_NOTES_URL)
    releases = [
        entry for entry in index.get("entries", []) if entry.get("type") == "release"
    ]
    releases.sort(key=lambda entry: iso_date(entry.get("date")), reverse=True)
    items = []
    for entry in releases[:MAX_ITEMS]:
        version = entry.get("version") or entry.get("id") or "unknown"
        content_path = str(entry.get("contentPath") or "").lstrip("/")
        detail = {}
        if content_path:
            detail = fetch_json(MOJANG_CONTENT_ROOT + content_path, ttl=DETAIL_TTL)
        title = detail.get("title") or entry.get("title") or f"Minecraft: Java Edition {version}"
        image = detail.get("image") or entry.get("image") or {}
        image_url = absolute_mojang_url(image.get("url") if isinstance(image, dict) else "")
        body = detail.get("body") or entry.get("shortText") or ""
        content = ""
        if image_url:
            content += (
                f'<p><img src="{html.escape(image_url, quote=True)}" alt=""></p>'
            )
        content += body
        article_id = entry.get("id") or version
        items.append(
            {
                "id": f"urn:minecraft:java-edition:release:{version}",
                "title": title,
                "link": MINECRAFT_ARTICLE_ROOT + str(article_id),
                "updated": iso_date(detail.get("date") or entry.get("date")),
                "author": "Mojang Studios",
                "content": content,
            }
        )
    return items


def stable_paper_versions(project):
    versions = []
    groups = project.get("versions") or {}
    if isinstance(groups, dict):
        for group in groups.values():
            versions.extend(group)
    else:
        versions = list(groups)
    stable = []
    for version in versions:
        lowered = str(version).lower()
        if any(tag in lowered for tag in ("-rc", "-pre", "-snapshot", "-experimental")):
            continue
        if version not in stable:
            stable.append(version)
        if len(stable) >= PAPER_VERSION_WINDOW:
            break
    return stable


def paper_items():
    """Stable Paper builds only: ALPHA and BETA channels are dev builds."""
    project = fetch_json(PAPER_PROJECT_URL)
    builds = []
    for version in stable_paper_versions(project):
        url = PAPER_BUILDS_URL.format(
            version=urllib.parse.quote(str(version), safe="")
        )
        for build in fetch_json(url):
            if build.get("channel") == "STABLE":
                builds.append((version, build))
    builds.sort(key=lambda pair: iso_date(pair[1].get("time")), reverse=True)
    items = []
    for version, build in builds[:MAX_ITEMS]:
        build_id = build.get("id")
        released = iso_date(build.get("time"))
        commits = build.get("commits") or []
        parts = [
            f"<h1>Paper {html.escape(str(version))} build {html.escape(str(build_id))}</h1>",
            f"<p>Stable channel build released {html.escape(released)}.</p>",
        ]
        if commits:
            parts.append("<ul>")
            for commit in commits:
                sha = str(commit.get("sha") or "")
                message = str(commit.get("message") or "").strip()
                body = html.escape(message).replace("\n", "<br>")
                if sha:
                    href = (
                        "https://github.com/PaperMC/Paper/commit/"
                        + urllib.parse.quote(sha, safe="")
                    )
                    parts.append(
                        f'<li><a href="{html.escape(href, quote=True)}">'
                        f"{html.escape(sha[:7])}</a> {body}</li>"
                    )
                else:
                    parts.append(f"<li>{body}</li>")
            parts.append("</ul>")
        else:
            parts.append("<p>No commit list was published for this build.</p>")
        default_download = (build.get("downloads") or {}).get("server:default") or {}
        if default_download.get("url"):
            download_url = html.escape(default_download["url"], quote=True)
            name = html.escape(str(default_download.get("name") or "paper.jar"))
            parts.append(f'<p><a href="{download_url}">Download {name}</a></p>')
        items.append(
            {
                "id": f"urn:papermc:paper:{version}:build:{build_id}",
                "title": f"Paper {version} build {build_id}",
                "link": PAPER_DOWNLOADS_URL,
                "updated": released,
                "author": "PaperMC",
                "content": "".join(parts),
            }
        )
    return items


def build_atom(feed_id, title, link, items):
    updated = items[0]["updated"] if items else iso_date(None)
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"  <id>{xml_escape(feed_id)}</id>",
        f"  <title>{xml_escape(title)}</title>",
        f"  <updated>{xml_escape(updated)}</updated>",
        f"  <link rel=\"alternate\" href={quoteattr(link)}/>",
        "  <author><name>feed-bridge</name></author>",
    ]
    for item in items:
        lines.extend(
            [
                "  <entry>",
                f"    <id>{xml_escape(item['id'])}</id>",
                f"    <title>{xml_escape(item['title'])}</title>",
                f"    <link rel=\"alternate\" href={quoteattr(item['link'])}/>",
                f"    <updated>{xml_escape(item['updated'])}</updated>",
                f"    <author><name>{xml_escape(item['author'])}</name></author>",
                f"    <content type=\"html\">{xml_escape(item['content'])}</content>",
                "  </entry>",
            ]
        )
    lines.append("</feed>")
    return "\n".join(lines) + "\n"


def minecraft_feed():
    return build_atom(
        "urn:homelab:feed:minecraft-java-releases",
        "Minecraft: Java Edition releases",
        "https://www.minecraft.net/en-us/article",
        minecraft_items(),
    )


def paper_feed():
    return build_atom(
        "urn:homelab:feed:papermc-paper-stable",
        "PaperMC stable builds",
        PAPER_DOWNLOADS_URL,
        paper_items(),
    )


FEEDS = {
    "/minecraft.xml": ("minecraft", minecraft_feed),
    "/paper.xml": ("paper", paper_feed),
}


def get_feed(path):
    name, builder = FEEDS[path]
    now = time.monotonic()
    with _LOCK:
        cached = _FEED_CACHE.get(name)
        if cached and cached[0] > now:
            return cached[1]
    with _BUILD_LOCK:
        with _LOCK:
            cached = _FEED_CACHE.get(name)
            if cached and cached[0] > time.monotonic():
                return cached[1]
        try:
            document = builder()
        except Exception:
            log().exception("could not build %s feed", name)
            if cached:
                log().warning("serving stale %s feed", name)
                return cached[1]
            raise
        with _LOCK:
            _FEED_CACHE[name] = (time.monotonic() + FEED_TTL, document)
        return document


class Handler(BaseHTTPRequestHandler):
    server_version = "feed-bridge/1.0"

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            self.respond(200, "text/plain; charset=utf-8", "ok\n")
            return
        if path == "/readyz":
            self.respond(200, "text/plain; charset=utf-8", "ready\n")
            return
        if path not in FEEDS:
            self.respond(404, "text/plain; charset=utf-8", "not found\n")
            return
        try:
            document = get_feed(path)
        except Exception:
            self.respond(503, "text/plain; charset=utf-8", "feed unavailable\n")
            return
        self.respond(200, "application/atom+xml; charset=utf-8", document)

    def respond(self, code, content_type, body):
        payload = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        return


def main():
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("", port), Handler)
    log().warning("feed-bridge listening on port %s", port)
    server.serve_forever()


if __name__ == "__main__":
    main()
