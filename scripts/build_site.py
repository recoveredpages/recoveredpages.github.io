#!/usr/bin/env python3
"""
Deterministic static site generator for Recovered Pages.
Reads data/books.json and generates:
  - index.html
  - books/<slug>.html (all books)
  - search.html (full-text search of every book)
  - about.html
  - 404.html
  - sitemap.xml
  - feed.xml (Atom 1.0)
  - opds.xml (OPDS 1.2 acquisition catalog)
  - read.html (web reader)
  - pagefind/ (full-text search index, rebuilt from the books' EPUBs when they are available)
  - reader/ (web reader chapters, rebuilt from the books' EPUBs when they or the generator change)
  - images/og/<slug>.jpg (1200x630 link-preview cards; missing ones are generated,
    all are regenerated with --og)

Usage:
  python3 scripts/build_site.py            build pages/feeds and any missing OG images
  python3 scripts/build_site.py --og       also regenerate every OG image
  python3 scripts/build_site.py --og-slug smith [--og-slug gladstone]
                                           also regenerate the named OG image(s)
"""

import argparse

import html
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import quote_plus
from xml.sax.saxutils import escape as xml_escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "books.json")
TOC_PATH = os.path.join(ROOT, "data", "toc.json")

FLEURON_SVG = (
    '<svg class="fleuron" viewBox="0 0 40 18" width="32" height="14" aria-hidden="true">'
    '<path fill="none" stroke="currentColor" stroke-width="0.9" stroke-linecap="round" d="M1.5 9h9.2M29.3 9h9.2"/>'
    '<path fill="currentColor" d="M20 1.1c-1.7 3.3-4.6 5.3-8.2 5.7 3.6.3 6.3 2.3 8.2 6 1.9-3.7 4.6-5.7 8.2-6C24.6 6.4 21.7 4.4 20 1.1z"/>'
    '<circle cx="20" cy="7.15" r="1.05" fill="currentColor"/></svg>'
)

KOFI_SVG = (
    '<svg viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M4 5h13v8.5A3.5 3.5 0 0 1 13.5 17h-5A3.5 3.5 0 0 1 5 13.5V6H4a1 1 0 0 1 0-2h14.5'
    'A3.5 3.5 0 0 1 22 7.5c0 1.7-1.2 3.1-2.8 3.4-.2 1.9-1.4 3.5-3.2 4.3V17a2 2 0 0 1-2 2H8'
    'a2 2 0 0 1-2-2v-1.3C4.2 14.7 3 12.6 3 10.2V5zm15 2.5c0-.83-.67-1.5-1.5-1.5H17v3h.5c.83 0 1.5-.67 1.5-1.5z"/>'
    '</svg>'
)


# B3 shield printer's mark (images/logo.svg), drawn inline with currentColor so it
# follows the theme accent (burgundy in light mode, warm gilt in dark mode).
LOGO_BODY = """<path d="M100 8 C112 20 132 26 162 26 L172 26 L172 112 C172 150 146 178 100 192 C54 178 28 150 28 112 L28 26 L38 26 C68 26 88 20 100 8 Z" fill="none" stroke="currentColor" stroke-width="5" stroke-linejoin="round"/>
<path d="M100 18 C112 28 130 33 162 33 L165 33 L165 111 C165 145 142 170 100 184 C58 170 35 145 35 111 L35 33 L38 33 C70 33 88 28 100 18 Z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
<g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
  <path stroke-width="6" d="M100 82 C88 73 72 69 52 73 L52 128 C72 124 88 128 100 137 C112 128 128 124 148 128 L148 73 C128 69 112 73 100 82 Z"/>
  <path stroke-width="4" d="M52 135 C72 131 88 135 100 144 C112 135 128 131 148 135"/>
  <path stroke-width="4" d="M100 82 L100 137"/>
  <g stroke-width="3.6">
    <path d="M64 92 C74 89 84 90 92 94"/>
    <path d="M64 108 C74 105 84 106 92 110"/>
    <path d="M108 94 C116 90 126 89 136 92"/>
    <path d="M108 110 C116 106 126 105 136 108"/>
  </g>
</g>
<g transform="translate(100 52)" fill="currentColor"><path d="M0 -10 C-2 -4.2 -4.2 -2 -10 0 C-4.2 2 -2 4.2 0 10 C2 4.2 4.2 2 10 0 C4.2 -2 2 -4.2 0 -10 Z"/></g>"""


def logo_svg(cls="brand-mark"):
    return (
        f'<svg class="{cls}" viewBox="0 0 200 200" width="200" height="200" aria-hidden="true" focusable="false">'
        + LOGO_BODY.replace("\n", "") + "</svg>"
    )


def brand_lockup(title_html, href="index.html"):
    return (
        f'<div class="brand-lockup">'
        f'<a class="brand-mark-link" href="{esc(href)}" aria-label="Recovered Pages — Home">{logo_svg()}</a>'
        f'{title_html}</div>'
    )


THEME_INIT_SCRIPT = """  <script>
    /* Runs before first paint: stored choice, else the system preference. No flash of the wrong theme. */
    (function () {
      var t = null;
      try { t = localStorage.getItem("rp-theme"); } catch (e) {}
      if (t !== "dark" && t !== "light") {
        t = (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) ? "dark" : "light";
      }
      document.documentElement.setAttribute("data-theme", t);
    })();
  </script>"""

THEME_TOGGLE = (
    '<button type="button" class="theme-toggle" aria-label="Switch to dark mode" title="Switch to dark mode">'
    '<svg class="icon-moon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">'
    '<path fill="currentColor" d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'
    '<svg class="icon-sun" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">'
    '<circle cx="12" cy="12" r="4.2" fill="currentColor"/>'
    '<g stroke="currentColor" stroke-width="1.8" stroke-linecap="round">'
    '<path d="M12 2.4v2.3M12 19.3v2.3M2.4 12h2.3M19.3 12h2.3M5.2 5.2l1.6 1.6M17.2 17.2l1.6 1.6M5.2 18.8l1.6-1.6M17.2 6.8l1.6-1.6"/>'
    '</g></svg></button>'
)


def head_theme_and_icons(prefix=""):
    return (
        '  <meta name="color-scheme" content="light dark">\n'
        '  <meta name="theme-color" content="#f3ead8" media="(prefers-color-scheme: light)">\n'
        '  <meta name="theme-color" content="#16120e" media="(prefers-color-scheme: dark)">\n'
        f'  <link rel="manifest" href="{prefix}manifest.webmanifest">\n'
        + THEME_INIT_SCRIPT + "\n"
        f'  <link rel="icon" href="{prefix}images/favicon.svg" type="image/svg+xml">\n'
        f'  <link rel="icon" href="{prefix}images/favicon-32.png" type="image/png" sizes="32x32">\n'
        f'  <link rel="apple-touch-icon" href="{prefix}images/apple-touch-icon.png" sizes="180x180">'
    )


SHARE_ICON_SVG = (
    '<svg class="share-icon" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">'
    '<circle cx="18" cy="5" r="2.6" fill="none" stroke="currentColor" stroke-width="1.8"/>'
    '<circle cx="6" cy="12" r="2.6" fill="none" stroke="currentColor" stroke-width="1.8"/>'
    '<circle cx="18" cy="19" r="2.6" fill="none" stroke="currentColor" stroke-width="1.8"/>'
    '<path d="M8.3 10.7l7.4-4.3M8.3 13.3l7.4 4.3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
    '</svg>'
)


HEADPHONES_SVG = (
    '<svg class="hp-icon" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">'
    '<path d="M4.5 14.5v-2.7a7.5 7.5 0 0 1 15 0v2.7" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>'
    '<rect x="3" y="13.2" width="4.2" height="6.6" rx="1.6" fill="currentColor"/>'
    '<rect x="16.8" y="13.2" width="4.2" height="6.6" rx="1.6" fill="currentColor"/>'
    '</svg>'
)


def cover_audio_badge(b):
    """Headphones pill for the top-right corner of an audiobook cover (decorative: the card text names the audiobook)."""
    if not b.get("audio"):
        return ""
    return f'<span class="cover-audio-badge" aria-hidden="true" title="Audiobook available">{HEADPHONES_SVG}</span>'


def esc(s):
    return html.escape(str(s or ""), quote=True)


def strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(s or ""))).strip()


def feed_links_head(site_url):
    return (
        f'  <link rel="alternate" type="application/atom+xml" title="Recovered Pages — New Books (Atom)" href="{site_url}/feed.xml">\n'
        f'  <link rel="alternate" type="application/atom+xml;profile=opds-catalog;kind=acquisition" title="Recovered Pages — OPDS Catalog" href="{site_url}/opds.xml">'
    )


def render_donate(kofi_url):
    return f"""  <section class="donate" id="donate" aria-labelledby="donate-heading">
    <div class="wrap">
      <h2 id="donate-heading">Support this work</h2>
      <p>Every book here is free to download. If the library is useful to you, a small gift helps keep the typesetting going.</p>
      <a class="kofi-btn" href="{esc(kofi_url)}">
        {KOFI_SVG}
        Support this work
      </a>
    </div>
  </section>"""


def render_footer(prefix=""):
    return f"""  <footer class="site-footer">
    <div class="wrap">
      <p>Recovered Pages</p>
      <nav class="footer-nav" aria-label="Footer">
        <a href="{prefix}index.html">Library</a>
        <a href="{prefix}search.html">Search</a>
        <a href="{prefix}about.html">About</a>
        <a href="{prefix}index.html#feedback">Feedback</a>
        <a href="{prefix}feed.xml">RSS</a>
        <a href="{prefix}opds.xml">OPDS</a>
      </nav>
      <p>The original texts on this site are in the public domain.</p>
      <p class="small">Freshly typeset editions in book-style 6×9 PDF and EPUB.</p>
      <img class="visually-hidden" src="https://librecounter.org/hidden.svg" referrerpolicy="unsafe-url" width="0" height="0" alt="" aria-hidden="true">
    </div>
  </footer>"""


def newest_first(books):
    # Preserve deterministic order matching dateAdded desc, then original order for ties
    indexed = list(enumerate(books))
    indexed.sort(key=lambda pair: (pair[1]["dateAdded"], -pair[0]), reverse=True)
    return [b for _, b in indexed]


def search_topics(b, coll_map):
    """Concise topic text for homepage search: category, collection names and curated topics."""
    parts = [b.get("categoryLabel", "")]
    parts += [coll_map[c] for c in b.get("collections", []) if c in coll_map]
    if b.get("audio"):
        parts.append("Audiobook")
    topics = b.get("topics") or ""
    if isinstance(topics, list):
        topics = "; ".join(topics)
    parts.append(topics)
    return "; ".join(p.strip() for p in parts if p and p.strip())


# Books shown under "American History" on about.html (slugs, in display order).
AMERICAN_HISTORY_SLUGS = ["lowery", "lowery2", "bourne", "baird", "thornton", "dorchester", "smith", "higginson", "fairbanks"]


def american_history_html(books):
    by_slug = {b["slug"]: b for b in books}
    items = [by_slug[s] for s in AMERICAN_HISTORY_SLUGS if s in by_slug]
    if not items:
        return ""
    lis = []
    for b in items:
        lis.append(
            f'        <li><a href="books/{esc(b["slug"])}.html">{esc(b["title"])}</a> — '
            f'{esc(b["author"])} ({esc(b["year"])})</li>'
        )
    noun = "book" if len(items) == 1 else "books"
    return (
        '      <h3 class="summary-heading" id="american-history">American History</h3>\n'
        f'      <p>{len(items)} {noun} on the history of America and the United States, '
        'from the Spanish explorers and colonial settlements to the Revolution, the Civil War and Reconstruction:</p>\n'
        '      <ul class="about-collections">\n' + "\n".join(lis) + "\n      </ul>"
    )


# "Start here" curated reading paths on the homepage: (id, name, orientation note, [slugs in reading order]).
# Every slug is checked against data/books.json at build time (validate_reading_paths).
READING_PATHS = [
    (
        "reformation",
        "The Reformation",
        "The Reformation beyond Germany and Switzerland, the age of Philip II, and the Protestant faith compared with Rome.",
        ["mcrie", "watsonphilip2", "schaff"],
    ),
    (
        "spanish-conquest",
        "Spanish Conquest & the Americas",
        "Follow the conquest in order: Mexico in an eyewitness account, De Soto in Florida, the early settlements, and Florida’s later history.",
        ["bernal1", "bourne", "lowery", "fairbanks"],
    ),
    (
        "american-history",
        "American History",
        "From the sermons of the Revolution to political histories that carry the story through the nineteenth century.",
        ["thornton", "smith", "higginson"],
    ),
    (
        "church-history",
        "Church History & Christian Classics",
        "Three approachable entry points: a short classic of Christian evidences, the early church, and a general church history.",
        ["alexander", "hopkins", "guericke"],
    ),
]


def validate_reading_paths(books):
    """Fail the build if a reading path names a slug that is not in data/books.json."""
    known = {b["slug"] for b in books}
    problems = []
    if len(READING_PATHS) != 4:
        problems.append(f"expected 4 reading paths, found {len(READING_PATHS)}")
    for pid, name, _note, slugs in READING_PATHS:
        if not 3 <= len(slugs) <= 4:
            problems.append(f"path {pid!r} has {len(slugs)} books (expected 3-4)")
        for s in slugs:
            if s not in known:
                problems.append(f"path {pid!r} ({name}) names unknown slug {s!r}")
            elif not os.path.isfile(os.path.join(ROOT, "books", f"{s}.html")):
                problems.append(f"path {pid!r} slug {s!r} has no books/{s}.html")
    if problems:
        raise SystemExit("Reading paths check failed:\n  " + "\n  ".join(problems))


def start_here_html(books):
    by_slug = {b["slug"]: b for b in books}
    cards = []
    for i, (pid, name, note, slugs) in enumerate(READING_PATHS, 1):
        lis = []
        for s in slugs:
            b = by_slug[s]
            lis.append(
                f'          <li><a href="books/{esc(s)}.html">{esc(b["title"])}</a>'
                + (f'<span class="path-audio" role="img" aria-label="Audiobook available" title="Audiobook available">{HEADPHONES_SVG}</span>' if b.get("audio") else "")
                + f'<span class="path-meta">{esc(b["author"])} · {esc(b["year"])}</span></li>'
            )
        cards.append(
            f'      <li class="path-card">\n'
            f'        <h3 class="path-title" id="path-{esc(pid)}"><span class="path-num" aria-hidden="true">{i}</span>{esc(name)}</h3>\n'
            f'        <p class="path-note">{esc(note)}</p>\n'
            f'        <ol class="path-books" aria-labelledby="path-{esc(pid)}">\n'
            + "\n".join(lis) + "\n"
            f'        </ol>\n'
            f'      </li>'
        )
    return (
        '  <section class="start-here wrap" id="start-here" aria-labelledby="start-here-heading">\n'
        '    <details class="start-here-box">\n'
        '      <summary class="start-here-summary">\n'
        '        <span class="start-here-title" id="start-here-heading">Start here</span>\n'
        f'        <span class="start-here-sub">{len(READING_PATHS)} reading paths for newcomers</span>\n'
        '        <span class="start-here-cue" aria-hidden="true"></span>\n'
        '      </summary>\n'
        '      <ol class="path-grid">\n'
        + "\n".join(cards) + "\n"
        '      </ol>\n'
        '    </details>\n'
        '  </section>'
    )


def century_of(b):
    """Century of a book's edition year: 1685 -> 17, 1792 -> 18, 1900 -> 19."""
    y = int(str(b["year"]).strip())
    return (y - 1) // 100 + 1


def ordinal(n):
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def centuries_present(books):
    """[(century, count)] for the centuries that have at least one book, ascending."""
    counts = {}
    for b in books:
        c = century_of(b)
        counts[c] = counts.get(c, 0) + 1
    return sorted(counts.items())


def build_index(data):
    site = data["site"]
    books = data["books"]
    collections = data["collections"]
    coll_map = {c["slug"]: c["name"] for c in collections}
    audio_count = sum(1 for b in books if b.get("audio"))

    recent = newest_first(books)[:8]
    recent_items = []
    for b in recent:
        recent_items.append(
            f'        <li class="recent-item">\n'
            f'          <a href="books/{esc(b["slug"])}.html">\n'
            f'            <span class="cover-badge-wrap"><img src="{esc(b["cover"]["path"])}" alt="" width="{b["cover"]["width"]}" height="{b["cover"]["height"]}" loading="lazy">{cover_audio_badge(b)}</span>\n'
            f'            <span class="recent-title">{esc(b["title"])}</span>\n'
            f'            <span class="recent-author">{esc(b["author"])}</span>\n'
            f'          </a>\n'
            f'        </li>'
        )
    recent_html = "\n".join(recent_items)

    coll_chips = ['        <a class="collection-chip is-active" href="./" data-collection="">All collections</a>']
    coll_opts = ['        <option value="">All collections</option>']
    for c in collections:
        coll_chips.append(
            f'        <a class="collection-chip" href="?collection={esc(c["slug"])}" data-collection="{esc(c["slug"])}">{esc(c["name"])}</a>'
        )
        coll_opts.append(f'        <option value="{esc(c["slug"])}">{esc(c["name"])}</option>')

    cards_html = []
    for idx, b in enumerate(books):
        lazy = ' loading="lazy"' if idx >= 2 else ""
        has_audio = "true" if b.get("audio") else "false"
        audio_badge = ' <span class="audio-badge">Audiobook</span>' if b.get("audio") else ""
        colls_attr = " ".join(b.get("collections", []))
        title_esc = esc(b["title"])

        # Sources line
        src_links = []
        for s in b.get("sources", []):
            src_links.append(
                f'<a href="{esc(s["url"])}" target="_blank" rel="noopener noreferrer">{esc(s["label"])}'
                f'<span class="visually-hidden"> source for {title_esc}</span>'
                f'<span class="visually-hidden"> (opens in a new tab)</span></a>'
            )
        sources_inner = f'<span>Source: {" · ".join(src_links)}</span>' if src_links else ""
        if b.get("kindleUrl"):
            sources_inner += (
                f'\n            <a class="kindle-link" href="{esc(b["kindleUrl"])}" target="_blank" rel="noopener noreferrer">'
                f'Buy on Kindle<span class="visually-hidden"> for {title_esc}</span>'
                f'<span class="visually-hidden"> (opens in a new tab)</span></a>'
            )

        cards_html.append(
            f'      <article class="card" data-added="{esc(b["dateAdded"])}" data-category="{esc(b["category"])}" '
            f'data-author="{esc(b["authorSort"])}" data-work="{esc(b["workSort"])}" data-volume="{b["volume"]}" '
            f'data-collections="{esc(colls_attr)}" data-year="{esc(b["year"])}" data-century="{century_of(b)}" data-audiobook="{has_audio}"'
            f' data-topics="{esc(search_topics(b, coll_map))}">\n'
            f'        <a class="cover-link" href="books/{esc(b["slug"])}.html" tabindex="-1" aria-hidden="true">'
            f'<img src="{esc(b["cover"]["path"])}" alt="" width="{b["cover"]["width"]}" height="{b["cover"]["height"]}"{lazy}>{cover_audio_badge(b)}</a>\n'
            f'        <div class="card-body">\n'
            f'          <h2 class="card-title"><a href="books/{esc(b["slug"])}.html">{title_esc}</a></h2>\n'
            f'          <p class="card-author">{esc(b["author"])}</p>\n'
            f'          <p class="card-meta">{esc(b["categoryLabel"])} · {esc(b["year"])}{audio_badge}</p>\n'
            f'          <p class="card-sources">{sources_inner}</p>\n'
            f'          <p class="card-desc">{b["cardDescriptionHtml"]}</p>\n'
            f'          <div class="downloads">\n'
            f'            <a class="btn btn-pdf" href="{esc(b["pdf"]["url"])}" aria-label="Download {title_esc} as PDF {esc(b["pdf"]["size"])}">PDF <span class="file-size">{esc(b["pdf"]["size"])}</span></a>\n'
            f'            <a class="btn btn-epub" href="{esc(b["epub"]["url"])}" aria-label="Download {title_esc} as EPUB {esc(b["epub"]["size"])}">EPUB <span class="file-size">{esc(b["epub"]["size"])}</span></a>\n'
            f'          </div>\n'
            f'          <p class="card-summary"><a href="books/{esc(b["slug"])}.html">Read summary<span class="visually-hidden"> of {title_esc}</span></a></p>\n'
            f'          <p class="card-feedback"><a href="?book={esc(b["slug"])}#feedback">Report a typo or send feedback<span class="visually-hidden"> on {title_esc}</span></a></p>\n'
            f'        </div>\n'
            f'      </article>'
        )

    fb_opts = ['          <option value="suggest">Suggest a new book</option>']
    for b in sorted(books, key=lambda x: (x["authorSort"].lower(), x["workSort"].lower(), x["volume"])):
        fb_opts.append(
            f'            <option value="{esc(b["slug"])}">{esc(b["title"])} ({esc(b["author"])}, {esc(b["year"])})</option>'
        )

    coll_names_json = json.dumps(coll_map, ensure_ascii=False)
    total_books = len(books)

    era_list = centuries_present(books)
    era_chips = [
        f'        <button class="era-chip is-active" type="button" data-century="" aria-pressed="true">'
        f'All eras <span class="era-count">({total_books})</span></button>'
    ]
    for c, n in era_list:
        era_chips.append(
            f'        <button class="era-chip" type="button" data-century="{c}" aria-pressed="false">'
            f'{ordinal(c)} c. <span class="era-count">({n})</span>'
            f'<span class="visually-hidden">, {n} {"book" if n == 1 else "books"}</span></button>'
        )
    era_names_json = json.dumps({str(c): f"{ordinal(c)} century" for c, _ in era_list})

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
{head_theme_and_icons("")}
  <meta name="description" content="{esc(site['description'])}">
  <link rel="canonical" href="{site['url']}/">
{feed_links_head(site['url'])}
  <meta property="og:title" content="{esc(site['name'])} — {esc(site['tagline'])}">
  <meta property="og:description" content="{esc(site['description'])}">
  <meta property="og:image" content="{site['url']}/images/og-image.jpg">
  <meta property="og:url" content="{site['url']}/">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{esc(site['name'])}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{esc(site['name'])} — {esc(site['tagline'])}">
  <meta name="twitter:description" content="{esc(site['description'])}">
  <meta name="twitter:image" content="{site['url']}/images/og-image.jpg">
  <title>{esc(site['name'])} — {esc(site['tagline'])}</title>
  <link rel="stylesheet" href="css/style.css">
  <link rel="stylesheet" href="css/prototype.css">
  <link rel="stylesheet" href="css/prototype-b.css">
  <link rel="stylesheet" href="css/dark.css">
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header">
    <div class="wrap">
      <p class="eyebrow">A free library</p>
      {brand_lockup('<h1 class="site-title"><a href="index.html" style="color:inherit;text-decoration:none;">Recovered Pages</a></h1>', href="index.html")}
      <div class="ornament" aria-hidden="true">{FLEURON_SVG}</div>
      <p class="mission">{esc(site['tagline'])}</p>
      <nav class="site-nav" aria-label="Site">
        <a href="index.html" class="is-current" aria-current="page">Library</a>
        <a href="search.html">Search</a>
        <a href="about.html">About</a>
        <a href="#updates">Email updates</a>
        {THEME_TOGGLE}
      </nav>
    </div>
  </header>

  <form class="library-search hero-search wrap" role="search" id="library-search" action="./" method="get">
    <label for="book-search">Search by title, author, or topic</label>
    <input type="search" id="book-search" name="q" autocomplete="off" placeholder="Wherry, Spain, Inquisition">
    <p class="hero-hint">Search {total_books} books by title, author, or topic. Press <kbd>/</kbd> to search from anywhere on the page.</p>
  </form>

  <section class="recent wrap" id="recently-added" aria-labelledby="recent-heading">
    <h2 class="recent-heading" id="recent-heading">Recently added</h2>
    <ul class="recent-row">
{recent_html}
    </ul>
  </section>

  <div class="library-tools wrap">
    <nav class="filters" aria-label="Filter by category">
      <button class="filter-btn is-active" type="button" data-filter="all" aria-pressed="true">All</button>
      <button class="filter-btn" type="button" data-filter="theology" aria-pressed="false">Theology</button>
      <button class="filter-btn" type="button" data-filter="church-history" aria-pressed="false">Church History</button>
      <button class="filter-btn" type="button" data-filter="history" aria-pressed="false">History</button>
      <button class="filter-btn" type="button" data-filter="fiction" aria-pressed="false">Fiction</button>
      <button class="filter-btn" type="button" data-filter="audiobooks" aria-pressed="false"><span class="filter-audio-icon" aria-hidden="true">{HEADPHONES_SVG}</span>Audiobooks ({audio_count})</button>
    </nav>
    <div class="sort" role="region" aria-label="Sort books">
      <label for="sort-books">Sort by</label>
      <select id="sort-books">
        <option value="author">Author (A–Z)</option>
        <option value="title">Title (A–Z)</option>
        <option value="added-desc" selected>Recently added (newest first)</option>
        <option value="added-asc">Oldest added first</option>
      </select>
      <button class="surprise-btn" type="button" id="surprise-me" aria-label="Surprise me: open a random book from the current results">Surprise me</button>
    </div>
  </div>

  <nav class="collections wrap" aria-labelledby="collections-label">
    <p class="collections-label" id="collections-label">Browse by collection</p>
    <div class="collection-chips">
{chr(10).join(coll_chips)}
    </div>
    <div class="collection-select-row">
      <label class="visually-hidden" for="collection-select">Browse by collection</label>
      <select id="collection-select">
{chr(10).join(coll_opts)}
      </select>
    </div>
    <div class="eras" role="group" aria-labelledby="eras-label">
      <p class="collections-label eras-label" id="eras-label">Browse by century</p>
      <div class="era-chips">
{chr(10).join(era_chips)}
      </div>
    </div>
    <p class="collections-signup"><a href="#updates">Get an email when a new book is added</a></p>
    <p class="collection-status" id="collection-status" role="status" aria-live="polite"></p>
    <noscript><p class="collection-status">Choosing a collection needs JavaScript; every book is listed below.</p></noscript>
  </nav>

{start_here_html(books)}

  <main id="main" tabindex="-1" class="library wrap">
    <div class="book-grid">
{chr(10).join(cards_html)}
    </div>
    <div class="empty-state" id="empty-state" hidden>
      <p class="empty-state-title">No books found</p>
      <p class="empty-state-text">No books match the current search and filters.</p>
      <button class="filter-btn empty-clear" type="button" id="clear-filters">Clear filters</button>
    </div>
  </main>

  <section class="updates" id="updates" aria-labelledby="updates-heading">
    <div class="wrap">
      <div class="updates-box">
        <h2 id="updates-heading">Email updates</h2>
        <p>One email when a new book is added. Unsubscribe anytime.</p>
        <form class="updates-email" action="{esc(site['buttondownAction'])}" method="post" target="popupwindow">
          <label for="updates-email">Email <span class="required-note">(required)</span></label>
          <div class="updates-email-row">
            <input id="updates-email" type="email" name="email" autocomplete="email" required>
            <button class="btn btn-pdf" type="submit">Subscribe</button>
          </div>
        </form>
        <p class="form-status" role="status" aria-live="polite"></p>
      </div>
    </div>
  </section>

  <section class="feedback" id="feedback" aria-labelledby="feedback-heading">
    <div class="wrap feedback-inner">
      <h2 id="feedback-heading">Feedback and suggestions</h2>
      <p class="feedback-lede">Report a typo, comment on a book, or suggest a title to typeset.</p>
      <form class="feedback-form" action="https://formspree.io/f/maeozjko" method="POST">
        <input type="hidden" name="_subject" value="Recovered Pages feedback">
        <label for="fb-name">Name <span class="optional">(optional)</span></label>
        <input id="fb-name" type="text" name="name" autocomplete="name">

        <label for="feedback-book">About <span class="required-note">(required)</span></label>
        <select id="feedback-book" name="book" required>
{chr(10).join(fb_opts)}
        </select>

        <label for="fb-message">Message <span class="required-note">(required)</span></label>
        <textarea id="fb-message" name="message" rows="6" required placeholder="A typo, a comment, or a book to typeset"></textarea>

        <button class="btn-submit" type="submit">Send feedback</button>
      </form>
      <p class="form-status" id="feedback-status" role="status" aria-live="polite" tabindex="-1"></p>
    </div>
  </section>

{render_donate(site['kofiUrl'])}

{render_footer("")}

  <script src="js/site.js" defer></script>
  <script>
    (function () {{
      var buttons = document.querySelectorAll(".filters .filter-btn");
      var grid = document.querySelector(".book-grid");
      var sortSel = document.getElementById("sort-books");
      var activeFilter = "all";

      function cards() {{
        return Array.prototype.slice.call(grid.querySelectorAll(".card"));
      }}

      function cmpStr(a, b) {{
        return a.localeCompare(b, "en", {{ sensitivity: "base", numeric: true }});
      }}

      function vol(card) {{
        return parseInt(card.getAttribute("data-volume") || "0", 10) || 0;
      }}

      function added(card) {{
        return card.getAttribute("data-added") || "";
      }}

      function author(card) {{
        return card.getAttribute("data-author") || "";
      }}

      function work(card) {{
        return card.getAttribute("data-work") || "";
      }}

      function sortCards() {{
        var mode = sortSel ? sortSel.value : "author";
        var list = cards();
        list.sort(function (a, b) {{
          var byVol = vol(a) - vol(b);
          var byWork = cmpStr(work(a), work(b));
          var byAuthor = cmpStr(author(a), author(b));
          var byAdded = cmpStr(added(a), added(b));
          if (mode === "title") return byWork || byVol || byAuthor;
          if (mode === "added-asc") return byAdded || byAuthor || byWork || byVol;
          if (mode === "added-desc") return -byAdded || byAuthor || byWork || byVol;
          return byAuthor || byWork || byVol;
        }});
        list.forEach(function (card) {{ grid.appendChild(card); }});
      }}

      var chips = document.querySelectorAll(".collection-chip");
      var status = document.getElementById("collection-status");
      var collectionNames = {coll_names_json};
      var activeCollection = "";
      var collectionAliases = {{ "church-history": "church-history-and-the-papacy" }};
      var announceCount = false;
      var eraButtons = document.querySelectorAll(".era-chip");
      var eraNames = {era_names_json};
      var activeCentury = "";
      var categoryNames = {{ all: "All", theology: "Theology", "church-history": "Church History", history: "History", fiction: "Fiction", audiobooks: "Audiobooks" }};

      function readCategory() {{
        var c = new URLSearchParams(window.location.search).get("category") || "";
        return (c !== "all" && Object.prototype.hasOwnProperty.call(categoryNames, c)) ? c : "all";
      }}

      function setCategoryUI(cat) {{
        activeFilter = cat;
        buttons.forEach(function (b) {{
          var on = b.getAttribute("data-filter") === cat;
          b.classList.toggle("is-active", on);
          b.setAttribute("aria-pressed", on ? "true" : "false");
        }});
      }}

      function writeCategoryToUrl() {{
        if (!(window.history && history.pushState)) return;
        var url = new URL(window.location.href);
        if (activeFilter !== "all") url.searchParams.set("category", activeFilter); else url.searchParams.delete("category");
        history.pushState({{ collection: activeCollection, category: activeFilter }}, "", url.pathname + url.search + url.hash);
      }}

      function readCollection() {{
        var c = new URLSearchParams(window.location.search).get("collection") || "";
        if (Object.prototype.hasOwnProperty.call(collectionAliases, c)) c = collectionAliases[c];
        return Object.prototype.hasOwnProperty.call(collectionNames, c) ? c : "";
      }}

      function readCentury() {{
        var c = new URLSearchParams(window.location.search).get("century") || "";
        return Object.prototype.hasOwnProperty.call(eraNames, c) ? c : "";
      }}

      function setCenturyUI(c) {{
        activeCentury = c;
        eraButtons.forEach(function (btn) {{
          var on = (btn.getAttribute("data-century") || "") === c;
          btn.classList.toggle("is-active", on);
          btn.setAttribute("aria-pressed", on ? "true" : "false");
        }});
      }}

      function matchesCentury(card) {{
        return !activeCentury || (card.getAttribute("data-century") || "") === activeCentury;
      }}

      function inCollection(card, slug) {{
        if (!slug) return true;
        var list = (card.getAttribute("data-collections") || "").split(/\\s+/);
        return list.indexOf(slug) !== -1;
      }}

      function foldText(t) {{
        t = String(t || "").toLowerCase();
        if (t.normalize) t = t.normalize("NFD").replace(/[\\u0300-\\u036f]/g, "");
        return t.replace(/[\\u2018\\u2019\\u02bc]/g, "'");
      }}

      function cardSearchText(card) {{
        if (!card.__searchText) {{
          var t = card.querySelector(".card-title");
          var a = card.querySelector(".card-author");
          var m = card.querySelector(".card-meta");
          var d = card.querySelector(".card-desc");
          card.__searchText = foldText((t ? t.textContent : "") + " " + (a ? a.textContent : "") + " " + author(card) + " " + work(card) +
            " " + (m ? m.textContent : "") + " " + (d ? d.textContent : "") + " " + (card.getAttribute("data-topics") || ""));
        }}
        return card.__searchText;
      }}

      var searchForm = document.getElementById("library-search");
      var searchInput = document.getElementById("book-search");
      var searchQuery = "";
      var searchWords = [];

      function readQuery() {{
        return (new URLSearchParams(window.location.search).get("q") || "").trim();
      }}

      function setSearch(q, push) {{
        searchQuery = String(q || "").trim();
        var folded = foldText(searchQuery);
        searchWords = folded ? folded.split(/\\s+/) : [];
        if (searchInput && searchInput.value !== searchQuery) searchInput.value = searchQuery;
        if (push && window.history && history.replaceState) {{
          var url = new URL(window.location.href);
          if (searchQuery) url.searchParams.set("q", searchQuery); else url.searchParams.delete("q");
          history.replaceState({{ collection: activeCollection, category: activeFilter }}, "", url.pathname + url.search + url.hash);
        }}
      }}

      function matchesSearch(card) {{
        if (!searchWords.length) return true;
        var text = cardSearchText(card);
        for (var i = 0; i < searchWords.length; i++) {{
          if (text.indexOf(searchWords[i]) === -1) return false;
        }}
        return true;
      }}

      function matchesCategory(card) {{
        if (activeFilter === "all") return true;
        if (activeFilter === "audiobooks") return card.getAttribute("data-audiobook") === "true";
        return card.getAttribute("data-category") === activeFilter;
      }}

      function applyFilter() {{
        var shown = 0;
        cards().forEach(function (card) {{
          var show = matchesCategory(card) && inCollection(card, activeCollection) && matchesCentury(card) && matchesSearch(card);
          card.style.display = show ? "" : "none";
          if (show) shown++;
        }});
        chips.forEach(function (chip) {{
          var on = (chip.getAttribute("data-collection") || "") === activeCollection;
          chip.classList.toggle("is-active", on);
          if (on) chip.setAttribute("aria-current", "true"); else chip.removeAttribute("aria-current");
        }});
        if (collectionSelect) collectionSelect.value = activeCollection;
        if (emptyState) emptyState.hidden = shown !== 0;
        updateRecent();
        if (status && searchWords.length) {{
          var nounS = shown === 1 ? " book" : " books";
          status.textContent = shown + nounS + (shown === 1 ? " matches \u201c" : " match \u201c") + searchQuery + "\u201d" +
            (activeCollection ? " in " + collectionNames[activeCollection] : "") +
            (activeFilter !== "all" ? " in " + categoryNames[activeFilter] : "") +
            (activeCentury ? " from the " + eraNames[activeCentury] : "");
        }} else if (status) {{
          var noun = shown === 1 ? " book" : " books";
          if (activeCollection) {{
            status.textContent = "Collection: " + collectionNames[activeCollection] + " \u2014 " + shown + noun +
              (activeFilter !== "all" ? " in " + categoryNames[activeFilter] : "") +
              (activeCentury ? " from the " + eraNames[activeCentury] : "");
          }} else if (announceCount || activeCentury) {{
            var lead = activeFilter !== "all" ? categoryNames[activeFilter] : "";
            if (activeCentury) lead = lead ? lead + ", " + eraNames[activeCentury] : eraNames[activeCentury];
            status.textContent = (lead ? lead + " \u2014 " : "") +
              shown + noun + " shown";
          }} else {{
            status.textContent = "";
          }}
        }}
      }}

      function setCentury(c, push) {{
        setCenturyUI(c);
        if (push && window.history && history.pushState) {{
          var url = new URL(window.location.href);
          if (c) url.searchParams.set("century", c); else url.searchParams.delete("century");
          history.pushState({{ collection: activeCollection, category: activeFilter, century: c }}, "", url.pathname + url.search + url.hash);
        }}
        applyFilter();
      }}

      eraButtons.forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          announceCount = true;
          setCentury(btn.getAttribute("data-century") || "", true);
        }});
      }});

      function setCollection(slug, push) {{
        activeCollection = slug;
        if (push && window.history && history.pushState) {{
          var url = new URL(window.location.href);
          if (slug) url.searchParams.set("collection", slug); else url.searchParams.delete("collection");
          if (searchQuery) url.searchParams.set("q", searchQuery); else url.searchParams.delete("q");
          history.pushState({{ collection: slug }}, "", url.pathname + url.search + url.hash);
        }}
        applyFilter();
      }}

      chips.forEach(function (chip) {{
        chip.addEventListener("click", function (ev) {{
          if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || ev.button !== 0) return;
          ev.preventDefault();
          announceCount = true;
          setCollection(chip.getAttribute("data-collection") || "", true);
        }});
      }});

      var collectionSelect = document.getElementById("collection-select");
      if (collectionSelect) {{
        collectionSelect.addEventListener("change", function () {{
          announceCount = true;
          setCollection(collectionSelect.value || "", true);
        }});
      }}

      window.addEventListener("popstate", function () {{
        activeCollection = readCollection();
        setSearch(readQuery(), false);
        setCategoryUI(readCategory());
        setCenturyUI(readCentury());
        if (activeFilter !== "all") announceCount = true;
        applyFilter();
      }});

      var recentSection = document.getElementById("recently-added");
      var startHereSection = document.getElementById("start-here");
      function updateRecent() {{
        var filtering = !!(searchWords.length || activeFilter !== "all" || activeCollection || activeCentury);
        if (recentSection) recentSection.hidden = filtering;
        if (startHereSection) startHereSection.hidden = filtering;
      }}

      var emptyState = document.getElementById("empty-state");
      var clearBtn = document.getElementById("clear-filters");
      if (clearBtn) {{
        clearBtn.addEventListener("click", function () {{
          activeFilter = "all";
          buttons.forEach(function (b) {{
            var on = b.getAttribute("data-filter") === "all";
            b.classList.toggle("is-active", on);
            b.setAttribute("aria-pressed", on ? "true" : "false");
          }});
          activeCollection = "";
          setCenturyUI("");
          setSearch("", false);
          if (window.history && history.pushState) {{
            var url = new URL(window.location.href);
            url.searchParams.delete("collection");
            url.searchParams.delete("century");
            url.searchParams.delete("category");
            url.searchParams.delete("q");
            history.pushState({{}}, "", url.pathname + url.search + url.hash);
          }}
          announceCount = true;
          applyFilter();
        }});
      }}

      if (searchForm) {{
        searchForm.addEventListener("submit", function (ev) {{
          ev.preventDefault();
          setSearch(searchInput ? searchInput.value : "", true);
          announceCount = true;
          applyFilter();
        }});
      }}
      if (searchInput) {{
        searchInput.addEventListener("input", function () {{
          setSearch(searchInput.value, true);
          announceCount = true;
          applyFilter();
        }});
      }}

      activeCollection = readCollection();
      setSearch(readQuery(), false);
      setCategoryUI(readCategory());
      setCenturyUI(readCentury());
      if (activeFilter !== "all" || activeCollection || searchWords.length) announceCount = true;
      applyFilter();

      buttons.forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          activeFilter = btn.getAttribute("data-filter");
          buttons.forEach(function (b) {{
            var on = b === btn;
            b.classList.toggle("is-active", on);
            b.setAttribute("aria-pressed", on ? "true" : "false");
          }});
          announceCount = true;
          writeCategoryToUrl();
          applyFilter();
        }});
      }});

      if (sortSel) {{
        sortSel.addEventListener("change", sortCards);
        sortCards();
      }}

      var LIB_KEY = "rp-library-state";
      function saveLibraryState() {{
        try {{
          sessionStorage.setItem(LIB_KEY, JSON.stringify({{
            search: window.location.search || "",
            hash: window.location.hash || "",
            y: Math.round(window.scrollY || window.pageYOffset || 0)
          }}));
        }} catch (e) {{}}
      }}
      document.addEventListener("click", function (ev) {{
        var a = ev.target.closest && ev.target.closest("a[href]");
        if (!a) return;
        var href = a.getAttribute("href") || "";
        if (/^books\\/[^?#]+\\.html/.test(href)) saveLibraryState();
      }}, true);

      function restoreLibraryScroll() {{
        var y = null;
        try {{
          var raw = sessionStorage.getItem("rp-library-restore");
          if (raw !== null) {{
            sessionStorage.removeItem("rp-library-restore");
            y = parseInt(raw, 10);
          }}
        }} catch (e) {{}}
        if (y === null || isNaN(y)) return;
        if ("scrollRestoration" in history) history.scrollRestoration = "manual";
        var go = function () {{ window.scrollTo(0, y); }};
        go();
        window.addEventListener("load", function () {{ go(); setTimeout(go, 60); }});
        setTimeout(go, 250);
      }}
      restoreLibraryScroll();

      var sel = document.getElementById("feedback-book");
      var params = new URLSearchParams(window.location.search);
      var book = params.get("book");
      if (sel && book) {{
        var opt = sel.querySelector('option[value="' + book + '"]');
        if (opt) sel.value = book;
      }}
    }})();
  </script>
  <script src="js/prototype.js" defer></script>
</body>
</html>
"""


def _series_id(b):
    return (b.get("series") or {}).get("id")


def _topic_words(b):
    stop = {"the", "and", "of", "in", "a", "to", "on"}
    words = set()
    for t in str(b.get("topics") or "").split(";"):
        for w in re.findall(r"[a-z]+", t.lower()):
            if w not in stop and len(w) > 2:
                words.add(w)
    return words


def _topic_phrases(b):
    return {t.strip().lower() for t in str(b.get("topics") or "").split(";") if t.strip()}


def related_books(b, books, limit=4):
    """Deterministic "Related books" for a book page.

    Returns ("Related books", [books]). Every other book is scored by how
    closely it matches b:
      + 4 for each shared topic phrase (the ";"-separated topics)
      + 1 for each shared topic word
      + 3 for each shared collection
      + 2 if it is in the same category
      + 3 if it is by the same author
    The book itself and the other volumes of its own multi-volume set (already
    linked in the "In this series" strip) are never shown. At most one volume of
    any other multi-volume set is shown, so the row is not filled with one set.
    Ties keep catalog order. If fewer than 3 books score above zero, the row is
    topped up with books from the same category in catalog order.
    """
    slug = b["slug"]
    sid = _series_id(b)
    colls = set(b.get("collections") or [])
    phrases = _topic_phrases(b)
    words = _topic_words(b)
    order = {x["slug"]: i for i, x in enumerate(books)}

    def eligible(x):
        if x["slug"] == slug:
            return False
        if sid and _series_id(x) == sid:
            return False
        return True

    pool = [x for x in books if eligible(x)]
    scored = []
    for x in pool:
        score = (
            4 * len(phrases & _topic_phrases(x))
            + len(words & _topic_words(x))
            + 3 * len(colls & set(x.get("collections") or []))
            + (2 if x.get("category") == b.get("category") else 0)
            + (3 if x.get("authorSort") and x.get("authorSort") == b.get("authorSort") else 0)
        )
        if score > 0:
            scored.append((-score, order[x["slug"]], x))
    scored.sort(key=lambda t: (t[0], t[1]))

    chosen = []
    seen_series = set()
    for _, _, x in scored:
        xs = _series_id(x)
        if xs:
            if xs in seen_series:
                continue
            seen_series.add(xs)
        chosen.append(x)
        if len(chosen) >= limit:
            break
    if len(chosen) < 3:
        taken = {x["slug"] for x in chosen}
        for x in pool:
            if len(chosen) >= 3:
                break
            if x["slug"] in taken or x.get("category") != b.get("category"):
                continue
            xs = _series_id(x)
            if xs and xs in seen_series:
                continue
            if xs:
                seen_series.add(xs)
            chosen.append(x)
    return "Related books", chosen[:limit]


def preview_pages(b):
    """Preview images: the two listed in data, plus images/previews/<slug>-3.jpg when it exists."""
    slug = b["slug"]
    pages = list(b["previews"][:2])
    third = f"images/previews/{slug}-3.jpg"
    if third not in pages and os.path.exists(os.path.join(ROOT, third)):
        pages.append(third)
    return pages


PREVIEW_THIRD_LABELS = {
    "higginson": "Map of North America, 1750",
    "bancroft1": "Engravings of a Spanish galeaza and galleon",
    "bancroft2": "Historical map of Belize",
    "bancroft3": "Historical map of south-western Nicaragua",
    "bernal1": "Illustration: the mask of Tezcatlipoca",
    "bernal2": "Map of the Valley of Mexico, about 1560",
    "bourne": "Map of Florida with the march of Hernando de Soto",
    "lowery2": "Historical map of Florida, 1591",
    "dorchester": "Map of the French, English, Dutch, Swedish and Spanish provinces",
}


def split_authors(author):
    """Author strings joining several authors with ' and ' become separate Person entries."""
    parts = [p.strip() for p in re.split(r"\s+and\s+", author or "") if p.strip()]
    if len(parts) > 1:
        return [{"@type": "Person", "name": p} for p in parts]
    return {"@type": "Person", "name": author}



WORDS_PER_MINUTE = 250


def format_words(n):
    """Approximate word count: 16190 -> '~16k', 572327 -> '~572k'."""
    if n < 1000:
        return f"~{n}"
    if n < 10000:
        return "~" + f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return f"~{round(n / 1000)}k"


def format_reading_time(n, wpm=WORDS_PER_MINUTE):
    """Estimated reading time at wpm words per minute, rounded to 5 minutes."""
    minutes = int(round(n / wpm / 5.0)) * 5
    if minutes < 60:
        return "< 1 hr"
    hours, mins = divmod(minutes, 60)
    unit = "hr" if hours == 1 else "hrs"
    return f"~{hours} {unit}" + (f" {mins} min" if mins else "")


def _end_sentence(s):
    s = s.strip()
    return s if s.endswith((".", "!", "?")) else s + "."


def citation_text(b, page_url):
    """Plain citation: Author. Title. Original Year. Recovered Pages edition, Year. URL"""
    edition_year = str(b.get("dateAdded") or "")[:4]
    return (
        f'{_end_sentence(b["author"])} {_end_sentence(b["title"])} {_end_sentence(str(b["year"]))}'
        f' Recovered Pages edition, {edition_year}. {page_url}'
    )


def bibtex_escape(s):
    return (str(s).replace("\\", "\\textbackslash{}").replace("&", "\\&").replace("%", "\\%")
            .replace("$", "\\$").replace("#", "\\#").replace("_", "\\_"))


def bibtex_text(b, page_url):
    title = str(b["title"]).strip()
    if "{" in title or "}" in title:
        title_field = bibtex_escape(title)
    else:
        # Extra braces keep the title's capitalization.
        title_field = "{" + bibtex_escape(title) + "}"
    return (
        f'@book{{recoveredpages_{b["slug"]},\n'
        f'  author    = {{{bibtex_escape(b["author"].strip())}}},\n'
        f'  title     = {{{title_field}}},\n'
        f'  year      = {{{bibtex_escape(str(b["year"]).strip())}}},\n'
        f'  publisher = {{Recovered Pages}},\n'
        f'  url       = {{{page_url}}}\n'
        f'}}'
    )


def library_search_href(query):
    """Link to the library pre-filtered by its search box (?q= is read on load)."""
    return f"../index.html?q={esc(quote_plus(query))}"


def author_links_html(author):
    """Author line with each author linked to a library search for that author.

    Strings that split_authors() splits on ' and ' get one link per author, and so do
    ', with ' and ', completed by ' credits. Trailing role/degree suffixes such as
    ', editor' or ', D.D.' stay in the link text; the query drops them so the search
    finds every book by that author.
    """
    split = split_authors(author)
    names = [p["name"] for p in split] if isinstance(split, list) else [author]

    def query_for(name):
        return re.sub(
            r",\s+(editor|translator|compiler|D\.D\.|LL\.D\.|Ph\.D\.|Esq\.|Q\.C\.)(?=,|$)",
            "", name,
        ).strip().rstrip(",")

    def link(name):
        return (
            f'<a class="author-link" href="{library_search_href(query_for(name))}">{esc(name)}'
            f'<span class="visually-hidden"> (see all books by this author)</span></a>'
        )

    if len(names) > 1:
        return " and ".join(link(n) for n in names)
    for joiner in (", completed by ", ", with "):
        if joiner in author:
            first, second = author.split(joiner, 1)
            return link(first.strip()) + joiner + link(second.strip())
    return link(author)


def topic_list(b):
    topics = b.get("topics") or ""
    if isinstance(topics, str):
        topics = topics.split(";")
    return [t.strip() for t in topics if t and t.strip()]


def topics_html(b):
    topics = topic_list(b)
    if not topics:
        return ""
    items = "\n".join(
        f'          <li><a class="topic-pill" href="{library_search_href(t)}">{esc(t)}</a></li>'
        for t in topics
    )
    slug = esc(b["slug"])
    return (
        f'\n      <nav class="book-topics" aria-labelledby="topics-heading-{slug}">\n'
        f'        <h2 class="book-topics-label" id="topics-heading-{slug}">Topics</h2>\n'
        f'        <ul class="topic-pills">\n{items}\n        </ul>\n'
        f'      </nav>'
    )


def toc_html(b, toc):
    """Collapsed <details> listing the book's contents from data/toc.json."""
    items = toc.get(b["slug"]) or []
    if not items:
        return ""
    def kid_count(c):
        return 1 + len(c.get("children") or []) if isinstance(c, dict) else 1
    n = sum(1 + sum(kid_count(c) for c in (i.get("children") or [])) for i in items)
    count = f"{n} entries" if n != 1 else "1 entry"
    rows = []
    for i in items:
        kids = i.get("children") or []
        if kids:
            sub_rows = []
            for c in kids:
                if isinstance(c, dict) and c.get("children"):
                    # Third level: indented with the same .book-toc-sub style as level 2.
                    gsub = "\n".join(f"                  <li>{esc(g)}</li>" for g in c["children"])
                    sub_rows.append(
                        f'              <li>{esc(c["label"])}\n'
                        f'                <ul class="book-toc-sub">\n{gsub}\n                </ul>\n'
                        f'              </li>'
                    )
                else:
                    label = c["label"] if isinstance(c, dict) else c
                    sub_rows.append(f"              <li>{esc(label)}</li>")
            sub = "\n".join(sub_rows)
            rows.append(
                f'          <li class="book-toc-group">{esc(i["label"])}\n'
                f'            <ul class="book-toc-sub">\n{sub}\n            </ul>\n'
                f'          </li>'
            )
        else:
            rows.append(f'          <li>{esc(i["label"])}</li>')
    nested = " book-toc-nested" if any(i.get("children") for i in items) else ""
    return (
        f'\n      <details class="book-toc{nested}">\n'
        f'        <summary class="book-toc-summary">Table of contents '
        f'<span class="book-toc-count">({count})</span></summary>\n'
        f'        <nav aria-label="Table of contents of {esc(b["title"])}">\n'
        f'        <ul class="book-toc-list">\n'
        + "\n".join(rows)
        + '\n        </ul>\n        </nav>\n'
        f'      </details>'
    )


def build_book_page(b, data, series_groups, toc=None):
    site = data["site"]
    coll_map = {c["slug"]: c["name"] for c in data["collections"]}
    slug = b["slug"]
    title = b["title"]
    author = b["author"]
    page_url = f"{site['url']}/books/{slug}.html"
    og_image = f"{site['url']}/{b['cover']['ogPath']}"
    cover_url = f"{site['url']}/{b['cover']['path']}"

    pages_match = re.search(r"\d[\d,]*", str(b.get("length") or ""))
    json_ld = {
        "@context": "https://schema.org",
        "@type": "Book",
        "name": title,
        "author": split_authors(author),
        "publisher": {"@type": "Organization", "name": site["name"], "url": site["url"] + "/"},
        "image": cover_url,
        "inLanguage": "en",
        "url": page_url,
        "description": b["metaDescription"],
        "datePublished": b["year"],
        "isAccessibleForFree": True,
    }
    if pages_match:
        json_ld["numberOfPages"] = int(pages_match.group(0).replace(",", ""))
    json_ld["workExample"] = [
        {
            "@type": "Book",
            "name": title,
            "bookFormat": book_format,
            "isAccessibleForFree": True,
            "potentialAction": {"@type": "ReadAction", "target": b[fmt]["url"]},
            "encoding": {"@type": "MediaObject", "encodingFormat": mime, "contentUrl": b[fmt]["url"]},
        }
        for fmt, mime, book_format in (
            ("pdf", "application/pdf", "https://schema.org/EBook"),
            ("epub", "application/epub+zip", "https://schema.org/EBook"),
        )
        if b.get(fmt)
    ]
    # "</" is written "<\/" so text can never close the script element; still valid JSON.
    json_ld_str = json.dumps(json_ld, ensure_ascii=False, indent=2).replace("</", "<\\/")

    # Meta-table rows
    meta_rows = [
        f'        <dt>Category</dt><dd><a href="../index.html?category={esc(b["category"])}">'
        f'{esc(b["categoryLabel"])}</a></dd>',
        f'        <dt>Published</dt><dd>{esc(b["published"])}</dd>',
    ]
    if b.get("length"):
        meta_rows.append(f'        <dt>Length</dt><dd>{esc(b["length"])}</dd>')
    words = b.get("words")
    if isinstance(words, int) and not isinstance(words, bool) and words > 0:
        meta_rows.append(
            f'        <dt>Reading</dt><dd class="reading-stat">{esc(format_words(words))} words'
            f' <span class="reading-sep" aria-hidden="true">&middot;</span> '
            f'{esc(format_reading_time(words))} reading'
            f'<span class="visually-hidden"> at about {WORDS_PER_MINUTE} words per minute</span></dd>'
        )
    if b.get("collections"):
        coll_links = [
            f'<a href="../index.html?collection={esc(cs)}">{esc(coll_map[cs])}</a>'
            for cs in b["collections"] if cs in coll_map
        ]
        if coll_links:
            meta_rows.append(f'        <dt>Collection</dt><dd>{", ".join(coll_links)}</dd>')
    if b.get("sourceDetailHtml"):
        meta_rows.append(f'        <dt>Source</dt><dd>{b["sourceDetailHtml"]}</dd>')

    # Downloads
    dl_links = [
        f'        <a class="btn btn-read" href="../read.html?book={esc(slug)}">Read online</a>',
        f'        <a class="btn btn-pdf" href="{esc(b["pdf"]["url"])}">Download PDF <span class="file-size">{esc(b["pdf"]["size"])}</span></a>',
        f'        <a class="btn btn-epub" href="{esc(b["epub"]["url"])}">Download EPUB <span class="file-size">{esc(b["epub"]["size"])}</span></a>',
    ]
    audio_html = ""
    if b.get("audio"):
        aud = b["audio"]
        dl_links.append(
            f'        <a class="btn btn-audio" href="{esc(aud["zipUrl"])}">Download audiobook (MP3 ZIP) <span class="file-size">{esc(aud["zipSize"])}</span></a>'
        )
        audio_html = (
            f'\n      <section class="detail-audio" aria-labelledby="audio-heading-{esc(slug)}">\n'
            f'        <h2 id="audio-heading-{esc(slug)}">Listen in your podcast app</h2>\n'
            f'        <p>{esc(aud["description"])}</p>\n'
            f'        <p class="feed-url"><a href="{esc(aud["feedUrl"])}">{esc(aud["feedUrl"])}</a></p>\n'
            f'      </section>'
        )

    # Multi-volume set navigation
    series_html = ""
    if b.get("series"):
        sid = b["series"]["id"]
        vols = series_groups[sid]
        cur_i = next(i for i, v in enumerate(vols) if v["slug"] == slug)
        pills = []
        for v in vols:
            lbl = esc(v["series"]["label"])
            if v["slug"] == slug:
                pills.append(f'          <li><span class="series-pill" aria-current="page">{lbl}</span></li>')
            else:
                pills.append(f'          <li><a class="series-pill" href="{esc(v["slug"])}.html">{lbl}</a></li>')
        prev_link = ""
        next_link = ""
        if cur_i > 0:
            pv = vols[cur_i - 1]
            prev_link = f'<a href="{esc(pv["slug"])}.html">← Previous: {esc(pv["series"]["label"])}</a>'
        if cur_i < len(vols) - 1:
            nv = vols[cur_i + 1]
            next_link = f'<a href="{esc(nv["slug"])}.html">Next: {esc(nv["series"]["label"])} →</a>'
        prevnext_html = ""
        if prev_link or next_link:
            prevnext_html = (
                f'\n        <div class="series-prevnext">'
                f'<span>{prev_link}</span><span>{next_link}</span></div>'
            )
        series_html = (
            f'\n      <nav class="series-nav" aria-labelledby="series-heading-{esc(slug)}">\n'
            f'        <h2 class="series-nav-heading" id="series-heading-{esc(slug)}">In this series</h2>\n'
            f'        <p class="series-nav-title">{esc(b["series"]["name"])}</p>\n'
            f'        <ul class="series-pills">\n'
            f'{chr(10).join(pills)}\n'
            f'        </ul>{prevnext_html}\n'
            f'      </nav>'
        )

    # Related books (every book page)
    related_html = ""
    heading, chosen = related_books(b, data["books"])
    if chosen:
        rel_items = []
        for r in chosen:
            rel_items.append(
                f'          <li class="recent-item">\n'
                f'            <a href="{esc(r["slug"])}.html">\n'
                f'              <span class="cover-badge-wrap"><img src="../{esc(r["cover"]["path"])}" alt="" width="{r["cover"]["width"]}" height="{r["cover"]["height"]}" loading="lazy">{cover_audio_badge(r)}</span>\n'
                f'              <span class="recent-title">{esc(r["title"])}</span>\n'
                f'              <span class="recent-author">{esc(r["author"])}</span>\n'
                f'              <span class="recent-year">{esc(r["year"])}</span>\n'
                f'            </a>\n'
                f'          </li>'
            )
        related_html = (
            f'\n      <section class="more-collection" aria-labelledby="more-collection-heading">\n'
            f'        <h2 class="recent-heading" id="more-collection-heading">{esc(heading)}</h2>\n'
            f'        <ul class="recent-row more-row">\n'
            f'{chr(10).join(rel_items)}\n'
            f'        </ul>\n'
            f'      </section>'
        )

    cover_credit = esc(b["cover"].get("credit") or "New Recovered Pages cover design.")
    previews = preview_pages(b)
    n_prev = len(previews)
    preview_labels = ["Title page", "Opening page"]
    if n_prev > 2:
        preview_labels.append(PREVIEW_THIRD_LABELS.get(slug, "Historical map / illustration"))
    preview_alts = ["Sample title page", "Sample opening page", "Sample page with a historical map or illustration"]
    slide_html = []
    for i, pv in enumerate(previews):
        slide_html.append(
            f'        <img src="../{esc(pv)}" alt="{esc(preview_alts[i])} from {esc(title)}" width="720" height="1080" '
            f'loading="lazy" data-preview-slide data-preview-label="{esc(preview_labels[i])}"' + ("" if i == 0 else " hidden") + ">"
        )
    look_label = f"Look inside ({n_prev} sample pages)"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
{head_theme_and_icons("../")}
  <meta name="description" content="{esc(b['metaDescription'])}">
  <link rel="canonical" href="{page_url}">
{feed_links_head(site['url'])}
  <meta property="og:title" content="{esc(title)} — {esc(author)} — {esc(site['name'])}">
  <meta property="og:description" content="{esc(b['metaDescription'])}">
  <meta property="og:image" content="{og_image}">
  <meta property="og:image:width" content="1200">
  <meta property="og:image:height" content="630">
  <meta property="og:url" content="{page_url}">
  <meta property="og:type" content="book">
  <meta property="og:site_name" content="{esc(site['name'])}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{esc(title)} — {esc(author)} — {esc(site['name'])}">
  <meta name="twitter:description" content="{esc(b['metaDescription'])}">
  <meta name="twitter:image" content="{og_image}">
  <script type="application/ld+json">
{json_ld_str}
  </script>
  <title>{esc(title)} — {esc(author)} — {esc(site['name'])}</title>
  <link rel="stylesheet" href="../css/style.css">
  <link rel="stylesheet" href="../css/prototype.css">
  <link rel="stylesheet" href="../css/prototype-b.css">
  <link rel="stylesheet" href="../css/dark.css">
  <link rel="stylesheet" href="../css/reader.css">
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header detail-header">
    <div class="wrap">
      <p class="eyebrow">A free library</p>
      {brand_lockup('<p class="site-title" style="font-size:clamp(1.2rem,3vw,1.6rem);letter-spacing:0.14em;"><a href="../index.html" style="color:inherit;text-decoration:none;">Recovered Pages</a></p>', href="../index.html")}
      <div class="ornament" aria-hidden="true">{FLEURON_SVG}</div>
      <nav class="site-nav" aria-label="Site">
        <a href="../index.html">Library</a>
        <a href="../search.html">Search</a>
        <a href="../about.html">About</a>
        <a href="../index.html#updates">Email updates</a>
        {THEME_TOGGLE}
      </nav>
    </div>
  </header>

  <nav class="wrap back-nav" aria-label="Back to the library">
    <a class="back-link" href="../index.html"><span class="back-arrow" aria-hidden="true"></span> Back to the library</a>
  </nav>

  <main id="main" tabindex="-1" class="book-detail wrap">
    <div class="detail-cover">
      <img src="../{esc(b['cover']['path'])}" alt="Cover of {esc(title)}" width="{b['cover']['width']}" height="{b['cover']['height']}">
      <p class="cover-credit">{cover_credit}</p>
      <button class="btn-preview" type="button" data-open-preview="0">{look_label}</button>
    </div>
    <div class="detail-main">
      <h1 class="detail-title">{esc(title)}</h1>
      <p class="detail-author">{author_links_html(author)}</p>
      <dl class="meta-table">
{chr(10).join(meta_rows)}
      </dl>{topics_html(b)}
      <div class="detail-downloads">
{chr(10).join(dl_links)}
        <button class="btn btn-share" type="button" data-share data-share-title="{esc(title)}" data-share-author="{esc(author)}" data-share-url="{esc(page_url)}" hidden>{SHARE_ICON_SVG}<span class="share-label">Share</span><span class="visually-hidden"> {esc(title)}</span></button>
        <span class="share-status" role="status" aria-live="polite"></span>
      </div>
      <details class="cite-box">
        <summary class="cite-summary">Cite this book</summary>
        <div class="cite-body">
          <p class="cite-label" id="cite-plain-label-{esc(slug)}">Citation</p>
          <p class="cite-text" id="cite-plain-{esc(slug)}">{esc(citation_text(b, page_url))}</p>
          <p class="cite-label" id="cite-bibtex-label-{esc(slug)}">BibTeX</p>
          <pre class="cite-bibtex" id="cite-bibtex-{esc(slug)}"><code>{esc(bibtex_text(b, page_url))}</code></pre>
          <div class="cite-actions">
            <button class="btn btn-cite" type="button" data-copy-target="cite-plain-{esc(slug)}" data-copy-name="citation" hidden>Copy citation</button>
            <button class="btn btn-cite" type="button" data-copy-target="cite-bibtex-{esc(slug)}" data-copy-name="BibTeX" hidden>Copy BibTeX</button>
            <span class="cite-status" role="status" aria-live="polite"></span>
          </div>
        </div>
      </details>{toc_html(b, toc or {})}{audio_html}{series_html}
      <p class="detail-feedback"><a href="../index.html?book={esc(slug)}#feedback">Report a typo or send feedback</a></p>
      <div class="prose">
        {b['proseHtml']}
      </div>{related_html}
      <a class="back-link back-link-bottom" href="../index.html"><span class="back-arrow" aria-hidden="true"></span> Back to the library</a>
    </div>
  </main>

  <div class="preview-modal" id="preview-modal" role="dialog" aria-modal="true" aria-labelledby="preview-modal-title" hidden>
    <div class="preview-dialog">
      <div class="preview-header">
        <h2 class="preview-title" id="preview-modal-title">Look inside — {esc(title)}</h2>
        <button class="preview-close" type="button" data-preview-close aria-label="Close preview">&times;</button>
      </div>
      <div class="preview-stage">
{chr(10).join(slide_html)}
      </div>
      <div class="preview-footer">
        <p class="preview-caption" data-preview-caption aria-live="polite">Page 1 of {n_prev} — Title page</p>
        <div class="preview-controls">
          <button class="preview-nav-btn" type="button" data-preview-prev disabled>Previous</button>
          <button class="preview-nav-btn" type="button" data-preview-next>Next</button>
        </div>
      </div>
    </div>
  </div>

{render_donate(site['kofiUrl'])}

{render_footer("../")}
  <script src="../js/site.js" defer></script>
  <script src="../js/prototype.js" defer></script>
</body>
</html>
"""


def build_about(data):
    site = data["site"]
    books = data["books"]
    collections = data["collections"]
    total = len(books)

    cat_counts = defaultdict(int)
    for b in books:
        cat_counts[b["category"]] += 1

    coll_counts = defaultdict(int)
    for b in books:
        for c in b.get("collections", []):
            coll_counts[c] += 1

    coll_sorted = sorted(collections, key=lambda c: (-coll_counts[c["slug"]], c["name"]))
    coll_lis = []
    for c in coll_sorted:
        cnt = coll_counts[c["slug"]]
        noun = "book" if cnt == 1 else "books"
        coll_lis.append(
            f'        <li><a href="index.html?collection={esc(c["slug"])}">{esc(c["name"])}</a> ({cnt} {noun})</li>'
        )

    recent4 = newest_first(books)[:4]
    recent_parts = []
    for b in recent4:
        recent_parts.append(f'{esc(b["author"])}’s <a href="books/{esc(b["slug"])}.html">{esc(b["title"])}</a>')
    recent_prose = ", ".join(recent_parts[:-1]) + " and " + recent_parts[-1]

    kindle_count = sum(1 for b in books if b.get("kindleUrl"))
    audio_count = sum(1 for b in books if b.get("audio"))
    num_words = {1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten", 11: "Eleven", 12: "Twelve", 13: "Thirteen", 14: "Fourteen", 15: "Fifteen", 16: "Sixteen", 17: "Seventeen", 18: "Eighteen", 19: "Nineteen", 20: "Twenty"}
    kindle_word = num_words.get(kindle_count, str(kindle_count))
    audio_word = num_words.get(audio_count, str(audio_count))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
{head_theme_and_icons("")}
  <meta name="description" content="Why Recovered Pages exists: public-domain books, newly typeset and given away free as PDF and EPUB.">
  <link rel="canonical" href="{site['url']}/about.html">
{feed_links_head(site['url'])}
  <meta property="og:title" content="About — Recovered Pages">
  <meta property="og:description" content="Why Recovered Pages exists: public-domain books, newly typeset and given away free as PDF and EPUB.">
  <meta property="og:image" content="{site['url']}/images/og-image.jpg">
  <meta property="og:url" content="{site['url']}/about.html">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="Recovered Pages">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="About — Recovered Pages">
  <meta name="twitter:description" content="Why Recovered Pages exists: public-domain books, newly typeset and given away free as PDF and EPUB.">
  <meta name="twitter:image" content="{site['url']}/images/og-image.jpg">
  <title>About — Recovered Pages</title>
  <link rel="stylesheet" href="css/style.css">
  <link rel="stylesheet" href="css/prototype.css">
  <link rel="stylesheet" href="css/prototype-b.css">
  <link rel="stylesheet" href="css/dark.css">
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header">
    <div class="wrap">
      <p class="eyebrow">A free library</p>
      {brand_lockup('<p class="site-title"><a href="index.html" style="color:inherit;text-decoration:none;">Recovered Pages</a></p>', href="index.html")}
      <div class="ornament" aria-hidden="true">{FLEURON_SVG}</div>
      <p class="mission">{esc(site['tagline'])}</p>
      <nav class="site-nav" aria-label="Site">
        <a href="index.html">Library</a>
        <a href="search.html">Search</a>
        <a href="about.html" class="is-current" aria-current="page">About</a>
        <a href="#updates">Email updates</a>
        {THEME_TOGGLE}
      </nav>
    </div>
  </header>

  <main id="main" tabindex="-1" class="about-page wrap">
    <h1>About the library</h1>
    <div class="prose">
      <p>These books were written to be read, not left to fade in old scans. Recovered Pages gathers public-domain works, chiefly nineteenth-century Reformed and Protestant theology, church history, missionary narratives, the history of Spain, Islam and the Qurán, and American history. It sets them again as books you can sit down with: newly typeset, carefully proofed, and free to download as PDF and EPUB.</p>

      <h2 class="summary-heading">What the library holds</h2>
      <p>The library now has {total} books. They are grouped into four categories: Church History ({cat_counts['church-history']}), Theology ({cat_counts['theology']}), History ({cat_counts['history']}) and Fiction ({cat_counts['fiction']}). {num_words.get(len(collections), str(len(collections))).capitalize()} collections gather books by subject:</p>
      <ul class="about-collections">
{chr(10).join(coll_lis)}
      </ul>
      <p>Among them are Bernal Díaz del Castillo’s <a href="books/bernal1.html">True History of the Conquest of New Spain</a>, Henry Charles Lea’s four-volume <a href="books/lea1.html">History of the Inquisition of Spain</a>, Rufus Anderson’s <a href="books/anderson.html">Missions to the Oriental Churches</a>, E. M. Wherry’s <a href="books/wherry1.html">Comprehensive Commentary on the Qurán</a>, and Archibald Alexander’s <a href="books/alexander.html">Evidences of the Christian Religion</a>.</p>
      <p>The library began with 38 books on 28 November 2026 and has grown since. The most recent additions are {recent_prose}.</p>

      <h2 class="summary-heading">How the books are prepared</h2>
      <p>The texts are taken from scans on the Internet Archive, and each book’s page links to the scan it was set from. The authors’ wording is kept as they printed it; what is new is the setting, the correction of typographic errors, and, in some editions, notes or translations that help a present-day reader. Each book’s page also has an overview, sample pages via “Look inside,” and many include chapter summaries, so you can see what a book covers before you download it.</p>
      <p><strong>AI disclosure:</strong> AI tools are used in preparing these editions — cleaning OCR text from historical scans, typesetting the PDF and EPUB files, checking formatting, and drafting book overviews and chapter summaries. The texts themselves are the original public-domain authors’ works, not AI-generated writing. Because historical scans can still leave occasional transcription slips even after automated and visual checks, readers who spot an error are welcome to report it through the <a href="index.html#feedback">feedback form</a> so it can be corrected.</p>

      <h2 class="summary-heading">Formats</h2>
      <p>Every book is offered as a book-style 6×9 PDF and as an EPUB for e-readers. {kindle_word} books, including Hume’s <a href="books/hume.html">The Spanish People</a> and Janus’s <a href="books/janus.html">The Pope and the Council</a>, also link to a Kindle edition on Amazon. {audio_word} books also include a free MP3 audiobook, available as a ZIP download and as a podcast feed.</p>

      <h2 class="summary-heading">Feeds and e-reader catalog</h2>
      <p>You can follow new additions or browse the whole library directly from an RSS reader or e-reader app:</p>
      <ul class="about-collections">
        <li><a href="feed.xml">Atom / RSS feed (<code>feed.xml</code>)</a> — subscribe in any feed reader to follow new releases.</li>
        <li><a href="opds.xml">OPDS 1.2 catalog (<code>opds.xml</code>)</a> — add <code>{site['url']}/opds.xml</code> in KOReader, Moon+ Reader, Calibre, Thorium, or another OPDS-compatible e-reader to browse and download all {total} EPUBs and PDFs directly on your device.</li>
      </ul>

      <h2 class="summary-heading">Finding a book</h2>
      <p>On the <a href="index.html">library page</a>, search by title, author, or topic, or filter by category, collection, or audiobooks, and sort by author, title or date added. A “Recently added” row at the top shows the newest books. On larger screens, once you scroll down, a bar at the top of the page gives you the search box and a Top button. On phones, a Search button stays at the bottom right of the screen and opens a full-screen search, and a Top button appears above it once you scroll down. Press <kbd>/</kbd> to jump to the search box from anywhere on the page.</p>

      <h2 class="summary-heading">Staying in touch</h2>
      <p>To hear about new books, use the email updates form below or subscribe via <a href="feed.xml">RSS</a>. It sends one email when a new book is added, and you can unsubscribe anytime. To report a typo or suggest a public-domain title for the library, use the <a href="index.html#feedback">feedback form</a> on the library page.</p>
      <p>The books will always be free. If the library is useful to you and you would like to help keep the typesetting going, a small gift through <a href="{esc(site['kofiUrl'])}">Ko-fi</a> is welcome. Giving is optional.</p>
      <p class="summary-note">Page views are counted with <a href="https://librecounter.org/">LibreCounter</a>, which uses no cookies and stores no personal information.</p>
    </div>
  </main>

  <section class="updates" id="updates" aria-labelledby="updates-heading">
    <div class="wrap">
      <div class="updates-box">
        <h2 id="updates-heading">Email updates</h2>
        <p>One email when a new book is added. Unsubscribe anytime.</p>
        <form class="updates-email" action="{esc(site['buttondownAction'])}" method="post" target="popupwindow">
          <label for="updates-email-about">Email <span class="required-note">(required)</span></label>
          <div class="updates-email-row">
            <input id="updates-email-about" type="email" name="email" autocomplete="email" required>
            <button class="btn btn-pdf" type="submit">Subscribe</button>
          </div>
        </form>
        <p class="form-status" role="status" aria-live="polite"></p>
      </div>
    </div>
  </section>

{render_donate(site['kofiUrl'])}

{render_footer("")}
  <script src="js/site.js" defer></script>
  <script src="js/prototype.js" defer></script>
</body>
</html>
"""


def build_404(data):
    site = data["site"]
    total = len(data["books"])
    # GitHub Pages serves /404.html for any missing path, at any folder depth, so every
    # link and asset on this page uses a root-absolute path.
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
{head_theme_and_icons("/")}
  <meta name="description" content="Page not found. Browse the {total} free books in the Recovered Pages library.">
  <meta name="robots" content="noindex">
  <title>Page not found — {esc(site['name'])}</title>
  <link rel="stylesheet" href="/css/style.css">
  <link rel="stylesheet" href="/css/prototype.css">
  <link rel="stylesheet" href="/css/prototype-b.css">
  <link rel="stylesheet" href="/css/dark.css">
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header">
    <div class="wrap">
      <p class="eyebrow">A free library</p>
      {brand_lockup('<p class="site-title"><a href="/index.html" style="color:inherit;text-decoration:none;">Recovered Pages</a></p>', href="/index.html")}
      <div class="ornament" aria-hidden="true">{FLEURON_SVG}</div>
      <p class="mission">{esc(site['tagline'])}</p>
      <nav class="site-nav" aria-label="Site">
        <a href="/index.html">Library</a>
        <a href="/search.html">Search</a>
        <a href="/about.html">About</a>
        <a href="/index.html#updates">Email updates</a>
        {THEME_TOGGLE}
      </nav>
    </div>
  </header>

  <main id="main" tabindex="-1" class="about-page not-found-page wrap">
    <p class="not-found-code" aria-hidden="true">404</p>
    <h1>Page not found</h1>
    <div class="prose">
      <p>Sorry, there is no page at this address. It may have moved, or the link may be mistyped. The library’s {total} books are all free to download as PDF and EPUB.</p>
    </div>
    <div class="not-found-actions">
      <a class="btn btn-pdf" href="/">Back to the catalog</a>
      <a class="btn btn-secondary" href="/index.html?focus=search">Search the library</a>
    </div>
  </main>

{render_donate(site['kofiUrl'])}

{render_footer("/")}
  <script src="/js/site.js" defer></script>
  <script src="/js/prototype.js" defer></script>
</body>
</html>
"""


# Suggested full-text searches shown as clickable chips under the search box.
# Each term was checked against the search index to confirm it returns results.
# The page shows SEARCH_SUGGESTIONS_SHOWN of these at a time, picked at random on
# each load (and by the Shuffle button). Without JavaScript the fallback set is shown.
SEARCH_SUGGESTIONS = [
    "Council of Trent",
    "Las Casas",
    "papal infallibility",
    "Inquisition",
    "Jesuits",
    "Huguenots",
    "Cortés",
    "Augustine",
    "justification",
    "purgatory",
    "indulgences",
    "transubstantiation",
    "Waldenses",
    "Vatican",
    "Cyprian",
    "Chrysostom",
    "Erasmus",
    "Calvin",
    "Luther",
    "Moctezuma",
    "Tenochtitlan",
    "De Soto",
    "Florida",
    "Syria",
    "Damascus",
    "Koran",
    "Constantinople",
    "Nicaea",
    "Armenia",
    "Philip II",
    "Spain",
    "Islam",
]
SEARCH_SUGGESTIONS_FALLBACK = ["Council of Trent", "Las Casas", "Cortés", "Jesuits", "Huguenots", "Inquisition", "Augustine", "justification"]
SEARCH_SUGGESTIONS_SHOWN = 8


def render_search_suggestions():
    items = "\n".join(
        f'        <li><button type="button" class="search-suggest-chip" data-query="{esc(t)}" '
        f'aria-label="Search for {esc(t)}">{esc(t)}</button></li>'
        for t in SEARCH_SUGGESTIONS_FALLBACK
    )
    pool_json = json.dumps(SEARCH_SUGGESTIONS, ensure_ascii=False).replace("<", "\\u003c")
    return (
        '    <div class="search-suggest" id="search-suggest" role="group" aria-labelledby="search-suggest-label">\n'
        '      <p class="search-suggest-label" id="search-suggest-label">Try searching:</p>\n'
        '      <ul class="search-suggest-list" id="search-suggest-list">\n'
        f"{items}\n"
        '      </ul>\n'
        '      <button type="button" class="search-suggest-shuffle" id="search-suggest-shuffle" hidden '
        'aria-label="Shuffle: show different suggested searches">'
        '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" focusable="false" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M16 3h5v5"/><path d="M4 20 21 3"/><path d="M21 16v5h-5"/><path d="m15 15 6 6"/><path d="M4 4l5 5"/>'
        '</svg><span>Shuffle</span></button>\n'
        f'      <script type="application/json" id="search-suggest-pool">{pool_json}</script>\n'
        '    </div>'
    )


SEARCH_SUGGEST_SCRIPT = """<script>
    /* Suggested searches: show a random set of chips, let Shuffle pick a new set,
       and run the search right away when a chip is clicked. */
    (function () {
      var box = document.getElementById("search-suggest");
      var list = document.getElementById("search-suggest-list");
      var form = document.getElementById("fulltext-search");
      var input = document.getElementById("fulltext-q");
      var shuffleBtn = document.getElementById("search-suggest-shuffle");
      var poolEl = document.getElementById("search-suggest-pool");
      if (!box || !list || !form || !input) return;
      var SHOWN = 8;
      var pool = [];
      try { pool = JSON.parse(poolEl ? poolEl.textContent : "[]"); } catch (e) { pool = []; }
      if (!Array.isArray(pool)) pool = [];

      function norm(s) { return String(s || "").trim().replace(/\\s+/g, " ").toLowerCase(); }
      function currentTerm() {
        var q = norm(input.value).replace(/^["“]|["”]$/g, "");
        for (var i = 0; i < pool.length; i++) if (norm(pool[i]) === q) return pool[i];
        return null;
      }
      function shuffle(a) {
        for (var i = a.length - 1; i > 0; i--) {
          var j = Math.floor(Math.random() * (i + 1));
          var t = a[i]; a[i] = a[j]; a[j] = t;
        }
        return a;
      }
      function visibleTerms() {
        return Array.prototype.map.call(list.querySelectorAll(".search-suggest-chip"), function (c) {
          return c.getAttribute("data-query");
        });
      }
      function makeChip(t) {
        var li = document.createElement("li");
        var b = document.createElement("button");
        b.type = "button";
        b.className = "search-suggest-chip";
        b.setAttribute("data-query", t);
        b.setAttribute("aria-label", "Search for " + t);
        b.setAttribute("aria-pressed", "false");
        b.textContent = t;
        li.appendChild(b);
        return li;
      }
      function render(terms) {
        list.textContent = "";
        terms.forEach(function (t) { list.appendChild(makeChip(t)); });
        markCurrent();
      }
      // A fresh random set of SHOWN terms. A term the visitor is currently
      // searching for (if it is in the pool) always stays visible.
      function pick(keep, avoid) {
        var order = shuffle(pool.slice());
        var chosen = order.slice(0, Math.min(SHOWN, order.length));
        if (keep && chosen.indexOf(keep) === -1) chosen[chosen.length - 1] = keep;
        if (avoid && pool.length > SHOWN) {
          var same = chosen.length === avoid.length && chosen.every(function (t) { return avoid.indexOf(t) !== -1; });
          if (same) {
            for (var i = 0; i < order.length; i++) {
              if (chosen.indexOf(order[i]) === -1) {
                for (var k = 0; k < chosen.length; k++) {
                  if (chosen[k] !== keep) { chosen[k] = order[i]; break; }
                }
                break;
              }
            }
          }
        }
        return shuffle(chosen);
      }
      function markCurrent() {
        var q = norm(input.value).replace(/^["“]|["”]$/g, "");
        Array.prototype.forEach.call(list.querySelectorAll(".search-suggest-chip"), function (c) {
          if (norm(c.getAttribute("data-query")) === q) c.setAttribute("aria-pressed", "true");
          else c.setAttribute("aria-pressed", "false");
        });
      }

      box.addEventListener("click", function (e) {
        var chip = e.target.closest ? e.target.closest(".search-suggest-chip") : null;
        if (!chip || !box.contains(chip)) return;
        input.value = chip.getAttribute("data-query");
        // Submitting the form runs the search at once (no typing delay) and updates ?q= in the URL.
        if (typeof form.requestSubmit === "function") form.requestSubmit();
        else form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
        markCurrent();
      });
      if (shuffleBtn) {
        shuffleBtn.addEventListener("click", function () {
          render(pick(currentTerm(), visibleTerms()));
        });
      }
      input.addEventListener("input", markCurrent);
      window.addEventListener("popstate", function () { setTimeout(markCurrent, 0); });

      function init() {
        // search.js (deferred) fills the box from ?q= before DOMContentLoaded.
        if (pool.length) {
          var urlQ = new URLSearchParams(window.location.search).get("q");
          if (urlQ && !input.value) input.value = urlQ;
          render(pick(currentTerm(), null));
          if (shuffleBtn && pool.length > SHOWN) shuffleBtn.hidden = false;
        } else {
          markCurrent();
        }
      }
      if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
      else init();
    })();
  </script>"""


def search_catalog(data):
    """Compact per-book metadata for the full-text search filters, keyed by slug:
    [category slug, author key (authorSort), author label, century]."""
    books = data["books"]
    labels = {}
    for b in books:
        key = b.get("authorSort") or b["author"]
        # Prefer the shortest display form when one author is written several ways.
        if key not in labels or len(b["author"]) < len(labels[key]):
            labels[key] = b["author"]
    return {
        b["slug"]: [b["category"], b.get("authorSort") or b["author"], labels[b.get("authorSort") or b["author"]], century_of(b)]
        for b in books
    }


def render_search_filters(data):
    cats = data["categories"]
    cat_opts = ['          <option value="">All categories</option>']
    for c in cats:
        cat_opts.append(f'          <option value="{esc(c["slug"])}">{esc(c["name"])}</option>')
    era_opts = ['          <option value="">All centuries</option>']
    for c, _n in centuries_present(data["books"]):
        era_opts.append(f'          <option value="{c}">{ordinal(c)} century</option>')
    catalog = json.dumps(search_catalog(data), ensure_ascii=False, separators=(",", ":")).replace("<", "\u003c")
    cat_names = json.dumps({c["slug"]: c["name"] for c in cats}, ensure_ascii=False).replace("<", "\u003c")
    return (
        '    <div class="search-filters" id="search-filters" role="group" aria-label="Filter search results" hidden>\n'
        '      <div class="search-filter">\n'
        '        <label for="search-filter-category">Category</label>\n'
        '        <select id="search-filter-category" data-filter="category">\n'
        + "\n".join(cat_opts) + '\n'
        '        </select>\n'
        '      </div>\n'
        '      <div class="search-filter">\n'
        '        <label for="search-filter-author">Author</label>\n'
        '        <select id="search-filter-author" data-filter="author">\n'
        '          <option value="">All authors</option>\n'
        '        </select>\n'
        '      </div>\n'
        '      <div class="search-filter">\n'
        '        <label for="search-filter-century">Century</label>\n'
        '        <select id="search-filter-century" data-filter="century">\n'
        + "\n".join(era_opts) + '\n'
        '        </select>\n'
        '      </div>\n'
        '      <button type="button" class="search-filters-clear" id="search-filters-clear" hidden>Clear filters</button>\n'
        f'      <script type="application/json" id="search-catalog">{catalog}</script>\n'
        f'      <script type="application/json" id="search-category-names">{cat_names}</script>\n'
        '    </div>'
    )


def build_search(data):
    site = data["site"]
    total = len(data["books"])
    desc = f"Search the full text of all {total} books on Recovered Pages for a word or phrase."
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
{head_theme_and_icons("")}
  <meta name="description" content="{esc(desc)}">
  <link rel="canonical" href="{site['url']}/search.html">
{feed_links_head(site['url'])}
  <meta property="og:title" content="Search the books — Recovered Pages">
  <meta property="og:description" content="{esc(desc)}">
  <meta property="og:image" content="{site['url']}/images/og-image.jpg">
  <meta property="og:url" content="{site['url']}/search.html">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="Recovered Pages">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="Search the books — Recovered Pages">
  <meta name="twitter:description" content="{esc(desc)}">
  <meta name="twitter:image" content="{site['url']}/images/og-image.jpg">
  <title>Search the books — Recovered Pages</title>
  <link rel="stylesheet" href="css/style.css">
  <link rel="stylesheet" href="css/prototype.css">
  <link rel="stylesheet" href="css/prototype-b.css">
  <link rel="stylesheet" href="css/dark.css">
</head>
<body class="search-body">
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="site-header">
    <div class="wrap">
      <p class="eyebrow">A free library</p>
      {brand_lockup('<p class="site-title"><a href="index.html" style="color:inherit;text-decoration:none;">Recovered Pages</a></p>', href="index.html")}
      <div class="ornament" aria-hidden="true">{FLEURON_SVG}</div>
      <p class="mission">{esc(site['tagline'])}</p>
      <nav class="site-nav" aria-label="Site">
        <a href="index.html">Library</a>
        <a href="search.html" class="is-current" aria-current="page">Search</a>
        <a href="about.html">About</a>
        <a href="index.html#updates">Email updates</a>
        {THEME_TOGGLE}
      </nav>
    </div>
  </header>

  <main id="main" tabindex="-1" class="search-page wrap">
    <h1>Search the books</h1>
    <p class="search-lede">Search the full text of all {total} books. A single word finds every book that contains it. Two or more words are matched as an exact phrase, so <span class="search-example">Council of Trent</span> finds that phrase and not merely the separate words. To look up a title, author, or topic instead, use the <a href="index.html">library catalog</a>.</p>

    <form class="fulltext-search" role="search" id="fulltext-search" action="search.html" method="get">
      <label for="fulltext-q">Search inside the books</label>
      <div class="fulltext-search-row">
        <input type="search" id="fulltext-q" name="q" autocomplete="off" spellcheck="false" placeholder="Council of Trent" aria-describedby="fulltext-hint">
        <button class="btn btn-pdf fulltext-submit" type="submit">Search</button>
      </div>
      <p class="search-hint" id="fulltext-hint">Press <kbd>/</kbd> to reach this box. Put quotation marks around a phrase if you prefer.</p>
    </form>

{render_search_suggestions()}

{render_search_filters(data)}

    <p class="search-status" id="search-status" role="status" aria-live="polite" aria-atomic="true"></p>
    <p class="search-note" id="search-note" hidden></p>
    <ol class="search-results" id="search-results" aria-label="Search results"></ol>
    <p class="search-more" id="search-more" hidden>
      <button type="button" class="btn btn-secondary" id="search-more-btn">Show more books</button>
    </p>
    <noscript>
      <p>Full-text search needs JavaScript. You can still <a href="index.html">browse the library</a> and search it by title, author, or topic.</p>
    </noscript>
  </main>

{render_donate(site['kofiUrl'])}

{render_footer("")}
  <script src="js/site.js" defer></script>
  <script src="js/prototype.js" defer></script>
  <script src="js/search.js" defer></script>
  {SEARCH_SUGGEST_SCRIPT}
</body>
</html>
"""


def build_reader_page(data):
    """read.html: the web reader. Chapter files live in reader/<slug>/ (scripts/build_reader.py)."""
    total = len(data["books"])
    desc = f"Read any of the {total} books on Recovered Pages online in your browser, free."

    def nav_link(kind, arrow):
        return (
            f'<a class="reader-nav-link reader-nav-{kind}" id="reader-{kind}" href="read.html" hidden>'
            f'<span class="reader-nav-dir">{arrow}</span>'
            '<span class="reader-nav-title"></span></a>'
        )

    bottom_nav = (
        '    <nav class="reader-chapter-nav" aria-label="Chapter navigation">\n'
        "      " + nav_link("prev", "← Previous chapter") + "\n"
        "      " + nav_link("next", "Next chapter →") + "\n"
        "    </nav>"
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
{head_theme_and_icons("")}
  <meta name="description" content="{esc(desc)}">
  <meta name="robots" content="noindex, follow">
  <title>Read online — Recovered Pages</title>
  <link rel="stylesheet" href="css/style.css">
  <link rel="stylesheet" href="css/dark.css">
  <link rel="stylesheet" href="css/reader.css">
</head>
<body class="reader-body">
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="reader-bar" id="reader-bar">
    <div class="reader-bar-inner">
      <div class="reader-bar-top">
        <a class="reader-brand" href="index.html">Recovered Pages</a>
        <a class="reader-back" id="reader-back" href="index.html"><span aria-hidden="true">←</span> Library</a>
        <div class="reader-book">
          <a class="reader-book-title" id="reader-title" href="index.html">Read online</a>
          <span class="reader-book-author" id="reader-author"></span>
        </div>
        <div class="reader-downloads" aria-label="Downloads">
          <a class="btn btn-pdf" id="reader-pdf" href="index.html">PDF</a>
          <a class="btn btn-epub" id="reader-epub" href="index.html">EPUB</a>
        </div>
        {THEME_TOGGLE}
      </div>
      <div class="reader-tools" id="reader-tools" hidden>
        <button type="button" class="reader-tool" id="reader-toc-btn" aria-expanded="false" aria-controls="reader-toc">Contents</button>
        <label class="reader-select-label" for="reader-chapter-select">Chapter</label>
        <select class="reader-select" id="reader-chapter-select"></select>
        <div class="reader-font" role="group" aria-label="Text size">
          <button type="button" class="reader-tool" id="reader-font-down" aria-label="Smaller text">A−</button>
          <button type="button" class="reader-tool" id="reader-font-up" aria-label="Larger text">A+</button>
        </div>
      </div>
    </div>
    <div class="reader-toc" id="reader-toc" hidden>
      <div class="reader-toc-inner">
        <div class="reader-toc-head">
          <h2 id="reader-toc-heading">Contents</h2>
          <button type="button" class="reader-tool" id="reader-toc-close">Close</button>
        </div>
        <nav aria-labelledby="reader-toc-heading">
          <ol class="reader-toc-list" id="reader-toc-list"></ol>
        </nav>
      </div>
    </div>
    <div class="reader-matchbar" id="reader-matchbar" hidden>
      <div class="reader-matchbar-inner">
        <span id="reader-match-text" role="status" aria-live="polite"></span>
        <button type="button" class="reader-match-btn" id="reader-match-next">Next match</button>
        <button type="button" class="reader-match-btn reader-match-clear" id="reader-match-clear">Clear</button>
      </div>
    </div>
  </header>

  <main id="main" tabindex="-1" class="reader-main">
    <p class="reader-chapter-label" id="reader-chapter-label"></p>
    <p class="reader-status" id="reader-status" role="status" aria-live="polite"></p>
    <article class="reader-content" id="reader-content" tabindex="-1" aria-label="Book text">
      <noscript><p>The online reader needs JavaScript. You can still <a href="index.html">browse the library</a> and download every book as PDF or EPUB.</p></noscript>
    </article>
{bottom_nav}
  </main>

{render_footer("")}
  <script src="js/site.js" defer></script>
  <script src="js/reader.js" defer></script>
</body>
</html>
"""

def build_sitemap(data):
    site_url = data["site"]["url"]
    urls = [f"{site_url}/", f"{site_url}/search.html", f"{site_url}/about.html"]
    for b in sorted(data["books"], key=lambda x: x["slug"]):
        urls.append(f"{site_url}/books/{b['slug']}.html")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u in urls:
        lines.append(f"  <url><loc>{xml_escape(u)}</loc></url>")
    lines.append("</urlset>\n")
    return "\n".join(lines)


def build_feed(data):
    site = data["site"]
    site_url = site["url"]
    ordered = newest_first(data["books"])
    latest_date = ordered[0]["dateAdded"] + "T00:00:00Z"

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f'  <id>{xml_escape(site_url)}/feed.xml</id>',
        f'  <title>{xml_escape(site["name"])}</title>',
        f'  <subtitle>{xml_escape(site["tagline"])}</subtitle>',
        f'  <updated>{latest_date}</updated>',
        f'  <link rel="self" type="application/atom+xml" href="{xml_escape(site_url)}/feed.xml"/>',
        f'  <link rel="alternate" type="text/html" href="{xml_escape(site_url)}/"/>',
        '  <author><name>Recovered Pages</name></author>',
    ]
    for b in ordered:
        burl = f"{site_url}/books/{b['slug']}.html"
        updated = b["dateAdded"] + "T00:00:00Z"
        summary = strip_tags(b["cardDescriptionHtml"]) or b["metaDescription"]
        lines.extend([
            "  <entry>",
            f"    <id>{xml_escape(burl)}</id>",
            f"    <title>{xml_escape(b['title'])} — {xml_escape(b['author'])}</title>",
            f"    <author><name>{xml_escape(b['author'])}</name></author>",
            f"    <updated>{updated}</updated>",
            f'    <link rel="alternate" type="text/html" href="{xml_escape(burl)}"/>',
            f'    <category term="{xml_escape(b["category"])}" label="{xml_escape(b["categoryLabel"])}"/>',
            f"    <summary>{xml_escape(summary)}</summary>",
            "  </entry>",
        ])
    lines.append("</feed>\n")
    return "\n".join(lines)


def build_opds(data):
    site = data["site"]
    site_url = site["url"]
    coll_map = {c["slug"]: c["name"] for c in data["collections"]}
    ordered = newest_first(data["books"])
    latest_date = ordered[0]["dateAdded"] + "T00:00:00Z"

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/" xmlns:opds="http://opds-spec.org/2010/catalog">',
        f'  <id>{xml_escape(site_url)}/opds.xml</id>',
        f'  <title>{xml_escape(site["name"])} — Complete Library</title>',
        f'  <subtitle>{xml_escape(site["tagline"])}</subtitle>',
        f'  <updated>{latest_date}</updated>',
        f'  <link rel="self" href="{xml_escape(site_url)}/opds.xml" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>',
        f'  <link rel="start" href="{xml_escape(site_url)}/opds.xml" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>',
        f'  <link rel="alternate" href="{xml_escape(site_url)}/" type="text/html"/>',
        '  <author><name>Recovered Pages</name></author>',
    ]
    for b in ordered:
        burl = f"{site_url}/books/{b['slug']}.html"
        cov_url = f"{site_url}/{b['cover']['path']}"
        updated = b["dateAdded"] + "T00:00:00Z"
        summary = strip_tags(b["cardDescriptionHtml"]) or b["metaDescription"]
        lines.extend([
            "  <entry>",
            f"    <id>{xml_escape(burl)}</id>",
            f"    <title>{xml_escape(b['title'])}</title>",
            f"    <author><name>{xml_escape(b['author'])}</name></author>",
            f"    <updated>{updated}</updated>",
            f"    <dc:issued>{xml_escape(b['year'])}</dc:issued>",
            "    <dc:language>en</dc:language>",
            f"    <dc:publisher>{xml_escape(site['name'])}</dc:publisher>",
            f'    <category term="{xml_escape(b["category"])}" label="{xml_escape(b["categoryLabel"])}"/>',
        ])
        for cs in b.get("collections", []):
            if cs in coll_map:
                lines.append(f'    <category term="{xml_escape(cs)}" label="{xml_escape(coll_map[cs])}"/>')
        lines.extend([
            f"    <summary>{xml_escape(summary)}</summary>",
            f'    <link rel="alternate" href="{xml_escape(burl)}" type="text/html"/>',
            f'    <link rel="http://opds-spec.org/image" href="{xml_escape(cov_url)}" type="image/jpeg"/>',
            f'    <link rel="http://opds-spec.org/image/thumbnail" href="{xml_escape(cov_url)}" type="image/jpeg"/>',
            f'    <link rel="http://opds-spec.org/acquisition/open-access" href="{xml_escape(b["epub"]["url"])}" type="application/epub+zip" title="EPUB ({xml_escape(b["epub"]["size"])})"/>',
            f'    <link rel="http://opds-spec.org/acquisition/open-access" href="{xml_escape(b["pdf"]["url"])}" type="application/pdf" title="PDF ({xml_escape(b["pdf"]["size"])})"/>',
            "  </entry>",
        ])
    lines.append("</feed>\n")
    return "\n".join(lines)



# ---------------------------------------------------------------- OG images
# 1200x630 link-preview cards (images/og/<slug>.jpg): cover on the left, category,
# title, author, year and "Recovered Pages" on the right, in the site's parchment
# and gilt style. Metadata comes straight from data/books.json (never scraped HTML).

OG_W, OG_H = 1200, 630
OG_PARCHMENT = (243, 234, 216)
OG_PARCHMENT_DEEP = (231, 220, 198)
OG_INK = (36, 28, 20)
OG_INK_SOFT = (92, 78, 61)
OG_GILT = (184, 150, 88)
OG_GILT_TEXT = (122, 97, 50)
OG_RULE = (201, 180, 138)
OG_BURGUNDY = (110, 44, 44)
OG_SAFE_TOP = 58       # inside the inner gilt frame (y=33) with breathing room
OG_SAFE_BOTTOM = 572   # ditto (inner frame ends at y=597)


OG_LOGO_H = 50         # height of the B3 shield beside the brand line
OG_LOGO_PATH = os.path.join(ROOT, "images", "logo-1024.png")
_OG_LOGO_CACHE = {}


def _og_logo():
    """B3 shield (burgundy, transparent background), cropped to its ink, or None if missing."""
    if "img" not in _OG_LOGO_CACHE:
        from PIL import Image
        try:
            m = Image.open(OG_LOGO_PATH).convert("RGBA")
            bbox = m.getchannel("A").getbbox()
            _OG_LOGO_CACHE["img"] = m.crop(bbox) if bbox else m
        except (OSError, ValueError):
            _OG_LOGO_CACHE["img"] = None
    return _OG_LOGO_CACHE["img"]


def _og_font(name, size):
    from PIL import ImageFont
    return ImageFont.truetype(os.path.join(ROOT, "fonts", name), size)


def _og_wrap(draw, text, fnt, max_w):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=fnt) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _og_spaced(text):
    return " ".join(text)


def render_og_image(b):
    """Render one book's OG card and return (PIL image, info dict)."""
    from PIL import Image, ImageDraw, ImageFilter

    title = b["title"]
    author = b.get("author", "")
    year = str(b.get("year") or "")
    category = b.get("categoryLabel") or ""

    img = Image.new("RGB", (OG_W, OG_H), OG_PARCHMENT)
    shade = Image.new("L", (OG_W, OG_H), 0)
    sd = ImageDraw.Draw(shade)
    sd.rectangle([0, 0, OG_W, OG_H], fill=70)
    sd.ellipse([-200, -260, OG_W + 200, OG_H + 160], fill=0)
    shade = shade.filter(ImageFilter.GaussianBlur(80))
    img.paste(Image.new("RGB", (OG_W, OG_H), OG_PARCHMENT_DEEP), (0, 0), shade)
    d = ImageDraw.Draw(img)

    d.rectangle([22, 22, OG_W - 23, OG_H - 23], outline=OG_GILT, width=3)
    d.rectangle([32, 32, OG_W - 33, OG_H - 33], outline=OG_RULE, width=1)

    cover = Image.open(os.path.join(ROOT, b["cover"]["path"])).convert("RGB")
    ch = 530
    cw = round(cover.width * ch / cover.height)
    cover = cover.resize((cw, ch), Image.LANCZOS)
    cx, cy = 80, (OG_H - ch) // 2
    shadow = Image.new("RGBA", (OG_W, OG_H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rectangle([cx + 10, cy + 14, cx + cw + 10, cy + ch + 14], fill=(36, 28, 20, 110))
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    img.paste(shadow, (0, 0), shadow)
    img.paste(cover, (cx, cy))
    d = ImageDraw.Draw(img)
    d.rectangle([cx - 1, cy - 1, cx + cw, cy + ch], outline=(60, 48, 34), width=1)

    left = cx + cw + 70
    right = OG_W - 75
    max_w = right - left

    f_eyebrow = _og_font("Cinzel.ttf", 24)
    f_year = _og_font("Cinzel.ttf", 24)
    f_brand = _og_font("Cinzel.ttf", 26)

    # Author: shrink (down to 32px) and, only if still too wide, wrap onto two lines.
    a_size = 44
    while a_size > 32 and d.textlength(author, font=_og_font("EBGaramond-Italic.ttf", a_size)) > max_w:
        a_size -= 1
    f_author = _og_font("EBGaramond-Italic.ttf", a_size)
    a_lines = [author] if d.textlength(author, font=f_author) <= max_w else _og_wrap(d, author, f_author, max_w)

    def ink_h(fnt, text):
        bb = fnt.getbbox(text or "Ag")
        return bb[1], bb[3]  # top offset, bottom offset from the draw origin

    # Build the vertical layout as a list of (kind, payload, height) using real ink extents.
    avail = OG_SAFE_BOTTOM - OG_SAFE_TOP

    def layout(size):
        f_title = _og_font("CormorantGaramond.ttf", size)
        t_lines = _og_wrap(d, title, f_title, max_w)
        n = len(t_lines)
        # Long titles get slightly tighter leading and gaps.
        lead = 1.08 if n <= 3 else 1.02
        gap_scale = 1.0 if n <= 3 else 0.7
        items = []  # (kind, text, font, fill, advance_to_next_top)
        eb_top, eb_bot = ink_h(f_eyebrow, "H")
        items.append(("eyebrow", _og_spaced((category or "Recovered Pages").upper()), f_eyebrow, OG_GILT_TEXT, eb_top, eb_bot))
        t_ext = [ink_h(f_title, ln) for ln in t_lines]
        a_ext = [ink_h(f_author, ln) for ln in a_lines]
        y_top, y_bot = ink_h(f_year, "H")
        b_top, b_bot = ink_h(f_brand, "H")
        line_h = round(size * lead)
        a_line_h = round(a_size * 1.15)
        gaps = {
            "eb_title": round(26 * gap_scale),
            "title_author": round(22 * gap_scale),
            "author_year": round(16 * gap_scale),
            "year_orn": round(26 * gap_scale),
            "orn_brand": round(22 * gap_scale),
        }
        # total ink height
        h = (eb_bot - eb_top) + gaps["eb_title"]
        h += (n - 1) * line_h + (t_ext[-1][1] - t_ext[0][0])
        h += gaps["title_author"]
        h += (len(a_lines) - 1) * a_line_h + (a_ext[-1][1] - a_ext[0][0])
        if year:
            h += gaps["author_year"] + (y_bot - y_top)
        h += gaps["year_orn"] + 16  # ornament (8px above/below its centre line)
        h += gaps["orn_brand"] + (b_bot - b_top)
        too_wide = any(d.textlength(ln, font=f_title) > max_w for ln in t_lines)
        return dict(f_title=f_title, t_lines=t_lines, t_ext=t_ext, a_ext=a_ext, line_h=line_h,
                    a_line_h=a_line_h, gaps=gaps, h=h, eb=(eb_top, eb_bot), yr=(y_top, y_bot),
                    br=(b_top, b_bot), too_wide=too_wide, size=size)

    chosen = None
    for size in range(76, 39, -2):
        L = layout(size)
        if L["h"] <= avail and not L["too_wide"] and len(L["t_lines"]) <= 5:
            chosen = L
            break
    if chosen is None:
        chosen = layout(40)
    L = chosen

    top = OG_SAFE_TOP + max(0, (avail - L["h"]) // 2)
    g = L["gaps"]
    # eyebrow
    y = top - L["eb"][0]
    d.text((left, y), _og_spaced((category or "Recovered Pages").upper()), font=f_eyebrow, fill=OG_GILT_TEXT)
    ink_bottom = top + (L["eb"][1] - L["eb"][0])
    # title
    first_top = ink_bottom + g["eb_title"]
    for i, ln in enumerate(L["t_lines"]):
        lt = first_top + i * L["line_h"] + (L["t_ext"][i][0] - L["t_ext"][0][0])
        d.text((left, lt - L["t_ext"][i][0]), ln, font=L["f_title"], fill=OG_INK)
        ink_bottom = lt + (L["t_ext"][i][1] - L["t_ext"][i][0])
    # author
    first_top = ink_bottom + g["title_author"]
    for i, ln in enumerate(a_lines):
        lt = first_top + i * L["a_line_h"] + (L["a_ext"][i][0] - L["a_ext"][0][0])
        d.text((left, lt - L["a_ext"][i][0]), ln, font=f_author, fill=OG_INK_SOFT)
        ink_bottom = lt + (L["a_ext"][i][1] - L["a_ext"][i][0])
    # year
    if year:
        lt = ink_bottom + g["author_year"]
        d.text((left, lt - L["yr"][0]), _og_spaced(year), font=f_year, fill=OG_INK_SOFT)
        ink_bottom = lt + (L["yr"][1] - L["yr"][0])
    # ornament (shifted right past the B3 shield so the shield never touches the gilt line)
    oy = ink_bottom + g["year_orn"] + 8
    _m = _og_logo()
    orn_x = left + (round(_m.width * OG_LOGO_H / _m.height) + 18 if _m is not None else 0)
    d.line([orn_x, oy, orn_x + 90, oy], fill=OG_GILT, width=2)
    d.polygon([(orn_x + 106, oy - 8), (orn_x + 114, oy), (orn_x + 106, oy + 8), (orn_x + 98, oy)], outline=OG_GILT)
    d.line([orn_x + 130, oy, orn_x + 220, oy], fill=OG_GILT, width=2)
    # brand lockup: B3 shield + "RECOVERED PAGES", vertically centred on each other
    lt = oy + 8 + g["orn_brand"]
    brand_text = "R E C O V E R E D   P A G E S"
    b_ink_top = lt
    b_ink_bot = lt + (L["br"][1] - L["br"][0])
    mark = _og_logo()
    if mark is not None:
        mh = OG_LOGO_H
        mw = round(mark.width * mh / mark.height)
        mark = mark.resize((mw, mh), Image.LANCZOS)
        my = round((b_ink_top + b_ink_bot) / 2 - mh / 2)
        img.paste(mark, (left, my), mark)
        d = ImageDraw.Draw(img)
        tx = left + mw + 18
        brand_bottom = max(b_ink_bot, my + mh)
    else:
        tx = left
        brand_bottom = b_ink_bot
    d.text((tx, lt - L["br"][0]), brand_text, font=f_brand, fill=OG_BURGUNDY)
    info = dict(slug=b["slug"], size=L["size"], lines=len(L["t_lines"]), top=top,
                brand_bottom=brand_bottom, author_size=a_size, author_lines=len(a_lines))
    return img, info


def build_og_images(data, force=False, only=None):
    """Generate OG cards. By default only missing ones; force=True regenerates all."""
    import io
    out_dir = os.path.join(ROOT, "images", "og")
    os.makedirs(out_dir, exist_ok=True)
    made, changed = [], []
    for b in data["books"]:
        slug = b["slug"]
        if only and slug not in only:
            continue
        out = os.path.join(out_dir, slug + ".jpg")
        if os.path.exists(out) and not force:
            continue
        img, info = render_og_image(b)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88, optimize=True, progressive=True)
        new = buf.getvalue()
        old = None
        if os.path.exists(out):
            with open(out, "rb") as f:
                old = f.read()
        if old != new:
            with open(out, "wb") as f:
                f.write(new)
            changed.append(slug)
        made.append(info)
    return made, changed


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the Recovered Pages site from data/books.json.")
    ap.add_argument("--og", action="store_true", help="regenerate every link-preview image in images/og/")
    ap.add_argument("--og-slug", action="append", default=[], metavar="SLUG",
                    help="regenerate the link-preview image for one book (repeatable)")
    ap.add_argument("--search-epubs", metavar="DIR",
                    help="directory of the books' EPUB files for the full-text search index "
                         "(default: $RP_EPUB_DIR, ../cos63-epubs, or .epub-cache)")
    ap.add_argument("--rebuild-search", action="store_true",
                    help="rebuild the full-text search index even if its sources are unchanged")
    ap.add_argument("--rebuild-reader", action="store_true",
                    help="rebuild the web reader files even if their sources are unchanged")
    args = ap.parse_args(argv)

    with open(DATA_PATH, encoding="utf-8") as f:
        data = json.load(f)
    toc = {}
    if os.path.exists(TOC_PATH):
        with open(TOC_PATH, encoding="utf-8") as f:
            toc = json.load(f)

    # Group multi-volume sets
    series_groups = defaultdict(list)
    for b in data["books"]:
        if b.get("series"):
            series_groups[b["series"]["id"]].append(b)
    for sid in series_groups:
        series_groups[sid].sort(key=lambda x: x["series"]["volume"])

    # "Start here" reading paths must only name real books.
    validate_reading_paths(data["books"])

    # Write index.html
    with open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8") as f:
        f.write(build_index(data))

    # Write all book pages
    books_dir = os.path.join(ROOT, "books")
    os.makedirs(books_dir, exist_ok=True)
    for b in data["books"]:
        with open(os.path.join(books_dir, f"{b['slug']}.html"), "w", encoding="utf-8") as f:
            f.write(build_book_page(b, data, series_groups, toc))

    # Write about.html
    with open(os.path.join(ROOT, "about.html"), "w", encoding="utf-8") as f:
        f.write(build_about(data))

    # Write search.html (full-text search page)
    with open(os.path.join(ROOT, "search.html"), "w", encoding="utf-8") as f:
        f.write(build_search(data))

    # Write read.html (web reader)
    with open(os.path.join(ROOT, "read.html"), "w", encoding="utf-8") as f:
        f.write(build_reader_page(data))

    # Write 404.html
    with open(os.path.join(ROOT, "404.html"), "w", encoding="utf-8") as f:
        f.write(build_404(data))

    # Write sitemap.xml, feed.xml, opds.xml
    with open(os.path.join(ROOT, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write(build_sitemap(data))
    with open(os.path.join(ROOT, "feed.xml"), "w", encoding="utf-8") as f:
        f.write(build_feed(data))
    with open(os.path.join(ROOT, "opds.xml"), "w", encoding="utf-8") as f:
        f.write(build_opds(data))

    # Full-text search index (pagefind/). Rebuilt only when the EPUB sources are available.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build_search_index
    try:
        search_status = build_search_index.build_search_index(
            data["books"], epub_dir=args.search_epubs, force=args.rebuild_search
        )
    except build_search_index.BuildError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    # Link-preview images: always create missing ones; --og / --og-slug force regeneration.
    og_missing, og_missing_changed = build_og_images(data, force=False)
    og_forced = []
    if args.og:
        _, og_forced = build_og_images(data, force=True)
    elif args.og_slug:
        known = {b["slug"] for b in data["books"]}
        unknown = [s for s in args.og_slug if s not in known]
        if unknown:
            ap.error("unknown --og-slug: " + ", ".join(unknown))
        _, og_forced = build_og_images(data, force=True, only=set(args.og_slug))

    print(
        f"Built site from data/books.json: {len(data['books'])} books, "
        f"{len(series_groups)} multi-volume sets ({sum(len(v) for v in series_groups.values())} vols), "
        f"index.html, search.html, read.html, about.html, 404.html, sitemap.xml, feed.xml, opds.xml. "
        f"Start here: {len(READING_PATHS)} reading paths, all slugs verified."
    )
    print(
        f"OG images: {len(og_missing_changed)} missing created"
        + (f", {len(og_forced)} regenerated" if (args.og or args.og_slug) else "")
        + "."
    )
    print(search_status)

    # Web reader files (reader/). Rebuilt only when the EPUB sources or the generator change.
    import build_reader
    try:
        reader_status = build_reader.build_reader(
            data["books"], epub_dir=args.search_epubs, force=args.rebuild_reader
        )
    except (build_reader.BuildError, build_search_index.BuildError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    print(reader_status)


if __name__ == "__main__":
    main()
