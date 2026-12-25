#!/usr/bin/env python3
"""
Build the static full-text search index for Recovered Pages.

Called by scripts/build_site.py (see build_search_index()). Can also be run alone:

  python3 scripts/build_search_index.py [--epubs DIR] [--force]

How it works
  1. For every book in data/books.json, find its EPUB (the file named in
     book["epub"]["filename"]) in the EPUB directory. The directory is, in order:
     --epubs DIR, the RP_EPUB_DIR environment variable, ../cos63-epubs next to the
     repository, or <repo>/.epub-cache. Each file's SHA-256 must match
     data/search-sources.json, which records the books-v1 release assets. A missing
     or changed file is an error; nothing is downloaded here.
  2. Extract the reading-order text of each EPUB (spine order, skipping the cover
     and the navigation document). Footnote call-back numbers, page markers and
     similar markers are dropped so they cannot split a phrase. The text is written
     as small HTML chunks (about CHUNK_CHARS characters, split only between
     paragraphs) into a temporary directory outside the repository.
  3. Run Pagefind 1.6.0 on those chunks:
       pagefind --site <tmp>/site --output-path <tmp>/pagefind --force-language en
     Pagefind is found via the PAGEFIND_BIN environment variable, then "pagefind" on
     PATH, then node_modules/.bin/pagefind in the repository, then
     "npx --yes pagefind@1.6.0". Any other version is refused, because a different
     version could change the output.
  4. Write pagefind/ into the repository: the Pagefind runtime (pagefind.js,
     pagefind-worker.js, wasm.en.pagefind), the index shards and fragments, and
     chunks.json, which maps each fragment id to its book slug so the search page
     can group passages by book without downloading every fragment.
     Pagefind's bundled UI files are not copied; the site uses its own UI
     (search.html and js/search.js).

The build is skipped when the EPUBs are not available and pagefind/ already exists,
so an ordinary rebuild without the EPUB cache keeps the committed index unchanged.
The output is deterministic: the same EPUBs and the same Pagefind version give
byte-identical files.
"""

import argparse
import gzip
import hashlib
import html
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "books.json")
SOURCES_PATH = os.path.join(ROOT, "data", "search-sources.json")
OUT_DIR = os.path.join(ROOT, "pagefind")

PAGEFIND_VERSION = "1.6.0"
CHUNK_CHARS = 20000
INDEX_FORMAT = 1  # bump when extraction or chunking changes, to force a rebuild

# Inline markers that are not part of the running text.
SKIP_CLASSES = {
    "footnote-ref", "footnote-back", "pgm", "pg", "pb", "pgmark", "opg", "ocpg", "marg",
}
BLOCK_TAGS = {
    "p", "div", "section", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "tr",
    "td", "th", "br", "hr", "aside", "figure", "figcaption", "dt", "dd", "table", "ul",
    "ol", "dl", "caption", "header", "footer", "article", "pre",
}
RUNTIME_FILES = ["pagefind.js", "pagefind-worker.js", "wasm.en.pagefind", "pagefind-entry.json"]


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- EPUB text

class _BodyText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.in_body = False
        self.skip = None  # [tag, depth] while inside a skipped element

    def _skip_here(self, tag, attrs):
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        if tag in ("script", "style"):
            return True
        if classes & SKIP_CLASSES:
            return True
        if a.get("epub:type") in ("noteref", "pagebreak"):
            return True
        if "hidden" in a:
            return True
        return False

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.in_body = True
            return
        if not self.in_body:
            return
        if self.skip:
            if tag == self.skip[0]:
                self.skip[1] += 1
            return
        if tag == "sup":
            # Numeric superscripts are footnote markers; letter superscripts
            # (ordinals, abbreviations) belong to the word.
            self._sup_text = []
            self._sup = True
            return
        if self._skip_here(tag, attrs):
            self.skip = [tag, 1]
            return
        if tag in BLOCK_TAGS:
            self.out.append("\n")
        elif tag == "img":
            self.out.append(" ")

    def handle_startendtag(self, tag, attrs):
        if self.in_body and not self.skip and (tag in BLOCK_TAGS or tag == "img"):
            self.out.append("\n" if tag != "img" else " ")

    def handle_endtag(self, tag):
        if tag == "sup" and getattr(self, "_sup", False) and not self.skip:
            self._sup = False
            text = "".join(self._sup_text)
            if not re.fullmatch(r"[\d\s*†‡]+", text or "0"):
                self.out.append(text)
            return
        if self.skip:
            if tag == self.skip[0]:
                self.skip[1] -= 1
                if self.skip[1] == 0:
                    self.skip = None
            return
        if tag == "body":
            self.in_body = False
            return
        if self.in_body and tag in BLOCK_TAGS:
            self.out.append("\n")

    def handle_data(self, d):
        if getattr(self, "_sup", False) and not self.skip:
            self._sup_text.append(d)
            return
        if self.in_body and not self.skip:
            self.out.append(d)


def _spine_docs(z):
    cont = ET.fromstring(z.read("META-INF/container.xml"))
    cns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
    opf_path = cont.find(".//c:rootfile", cns).get("full-path")
    opf = ET.fromstring(z.read(opf_path))
    o = {"o": "http://www.idpf.org/2007/opf"}
    manifest = {}
    for it in opf.find("o:manifest", o):
        manifest[it.get("id")] = (it.get("href"), it.get("properties") or "")
    base = posixpath.dirname(opf_path)
    docs = []
    for ref in opf.find("o:spine", o):
        href, props = manifest[ref.get("idref")]
        name = posixpath.basename(href).lower()
        if ref.get("linear") == "no" or "nav" in props.split():
            continue
        if name.startswith("cover.") or name == "nav.xhtml" or name.endswith("toc.xhtml"):
            continue
        docs.append(posixpath.normpath(posixpath.join(base, href)))
    return docs


def epub_paragraphs(path):
    z = zipfile.ZipFile(path)
    paras = []
    for doc in _spine_docs(z):
        p = _BodyText()
        p.feed(z.read(doc).decode("utf-8"))
        p.close()
        text = "".join(p.out).replace("\u00ad", "").replace("\u00a0", " ")
        for line in text.split("\n"):
            line = re.sub(r"\s+", " ", line).strip()
            # A footnote's back-link number was removed, leaving a leading ". ".
            line = re.sub(r"^[.\s]+(?=\S)", "", line) if re.match(r"^\.\s", line) else line
            if line:
                paras.append(line)
    return paras


def chunk_paragraphs(paras, limit=CHUNK_CHARS):
    chunks, cur, size = [], [], 0
    for para in paras:
        cur.append(para)
        size += len(para) + 1
        if size >= limit:
            chunks.append(cur)
            cur, size = [], 0
    if cur:
        chunks.append(cur)
    return chunks


# ---------------------------------------------------------------- sources

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_epub_dir(explicit=None):
    candidates = []
    if explicit:
        return explicit if os.path.isdir(explicit) else None
    if os.environ.get("RP_EPUB_DIR"):
        d = os.environ["RP_EPUB_DIR"]
        return d if os.path.isdir(d) else None
    candidates.append(os.path.join(os.path.dirname(ROOT), "cos63-epubs"))
    candidates.append(os.path.join(ROOT, ".epub-cache"))
    for d in candidates:
        if os.path.isdir(d):
            return d
    return None


def find_pagefind():
    cands = []
    if os.environ.get("PAGEFIND_BIN"):
        cands.append([os.environ["PAGEFIND_BIN"]])
    w = shutil.which("pagefind")
    if w:
        cands.append([w])
    local = os.path.join(ROOT, "node_modules", ".bin", "pagefind")
    if os.path.exists(local):
        cands.append([local])
    npx = shutil.which("npx")
    if npx:
        cands.append([npx, "--yes", f"pagefind@{PAGEFIND_VERSION}"])
    for cmd in cands:
        try:
            v = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired):
            continue
        m = re.search(r"(\d+\.\d+\.\d+)", (v.stdout or "") + (v.stderr or ""))
        if v.returncode == 0 and m and m.group(1) == PAGEFIND_VERSION:
            return cmd
    raise BuildError(
        f"Pagefind {PAGEFIND_VERSION} was not found. Install it with "
        f"'npm install pagefind@{PAGEFIND_VERSION}' or set PAGEFIND_BIN to the binary."
    )


def catalog_sources(books):
    with open(SOURCES_PATH, encoding="utf-8") as f:
        manifest = json.load(f)["epubs"]
    out = []
    for b in books:
        slug = b["slug"]
        fn = b["epub"]["filename"]
        rec = manifest.get(slug)
        if not rec:
            raise BuildError(f"data/search-sources.json has no EPUB hash for {slug}")
        if rec["file"] != fn:
            raise BuildError(
                f"{slug}: data/books.json names {fn} but data/search-sources.json records {rec['file']}"
            )
        out.append((b, fn, rec["sha256"]))
    return out


def sources_fingerprint(sources, epub_dir):
    h = hashlib.sha256()
    h.update(f"format={INDEX_FORMAT};pagefind={PAGEFIND_VERSION};chunk={CHUNK_CHARS}\n".encode())
    for b, fn, digest in sources:
        h.update(f"{b['slug']}\t{fn}\t{digest}\t{b['title']}\t{b['author']}\n".encode())
    return h.hexdigest()


# ---------------------------------------------------------------- build

def _write_chunks(site_dir, books_sources, epub_dir):
    os.makedirs(os.path.join(site_dir, "books"), exist_ok=True)
    n_chunks = 0
    words = 0
    for b, fn, _ in books_sources:
        paras = epub_paragraphs(os.path.join(epub_dir, fn))
        if not paras:
            raise BuildError(f"{b['slug']}: no text extracted from {fn}")
        words += sum(len(p.split()) for p in paras)
        for i, chunk in enumerate(chunk_paragraphs(paras)):
            head = ""
            if i == 0:
                head = f"<h1>{html.escape(b['title'])}</h1>\n<p>{html.escape(b['author'])}</p>\n"
            body = "\n".join(f"<p>{html.escape(p)}</p>" for p in chunk)
            doc = (
                '<!DOCTYPE html>\n<html lang="en">\n<head><meta charset="utf-8">'
                f"<title>{html.escape(b['title'])}</title></head>\n"
                '<body data-pagefind-body>\n'
                f"{head}{body}\n</body>\n</html>\n"
            )
            with open(os.path.join(site_dir, "books", f"{b['slug']}--{i:04d}.html"), "w", encoding="utf-8") as f:
                f.write(doc)
            n_chunks += 1
    return n_chunks, words


def _fragment_map(pf_dir):
    mapping = {}
    frag_dir = os.path.join(pf_dir, "fragment")
    for name in sorted(os.listdir(frag_dir)):
        if not name.endswith(".pf_fragment"):
            continue
        with open(os.path.join(frag_dir, name), "rb") as f:
            raw = gzip.decompress(f.read()).decode("utf-8")
        m = re.search(r'"url":"/books/([^/"]+)--\d+\.html"', raw)
        if not m:
            raise BuildError(f"unexpected fragment url in {name}")
        mapping[name[: -len(".pf_fragment")]] = m.group(1)
    return mapping


def _sync_dir(src, dst):
    """Make dst contain exactly the files in src, rewriting only changed files."""
    wanted = set()
    for dirpath, _, files in os.walk(src):
        for fn in files:
            s = os.path.join(dirpath, fn)
            rel = os.path.relpath(s, src)
            wanted.add(rel)
            d = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            with open(s, "rb") as f:
                new = f.read()
            same = False
            if os.path.exists(d):
                with open(d, "rb") as f:
                    same = f.read() == new
            if same:
                continue
            with open(d, "wb") as f:
                f.write(new)
    if os.path.isdir(dst):
        for dirpath, _, files in os.walk(dst):
            for fn in files:
                d = os.path.join(dirpath, fn)
                if os.path.relpath(d, dst) not in wanted:
                    os.remove(d)
        for dirpath, dirs, files in os.walk(dst, topdown=False):
            if dirpath != dst and not os.listdir(dirpath):
                os.rmdir(dirpath)


def build_search_index(books, epub_dir=None, force=False):
    """Rebuild pagefind/ when the EPUB sources are available. Returns a status string."""
    sources = catalog_sources(books)
    src_dir = find_epub_dir(epub_dir)
    stamp_path = os.path.join(OUT_DIR, "build.json")
    if src_dir is None:
        if epub_dir or os.environ.get("RP_EPUB_DIR"):
            raise BuildError("the EPUB directory given for the search index does not exist")
        if os.path.exists(os.path.join(OUT_DIR, "pagefind-entry.json")):
            return "Full-text search index: EPUB sources not found; kept the existing pagefind/ index."
        raise BuildError("no EPUB directory found and no existing pagefind/ index")

    problems = []
    for b, fn, digest in sources:
        p = os.path.join(src_dir, fn)
        if not os.path.exists(p):
            problems.append(f"{b['slug']}: {fn} is missing from {src_dir}")
        elif sha256_file(p) != digest:
            problems.append(f"{b['slug']}: {fn} does not match the books-v1 release hash")
    if problems:
        raise BuildError("search index sources:\n  " + "\n  ".join(problems))

    fingerprint = sources_fingerprint(sources, src_dir)
    if not force and os.path.exists(stamp_path):
        try:
            with open(stamp_path, encoding="utf-8") as f:
                old = json.load(f)
        except ValueError:
            old = {}
        if old.get("fingerprint") == fingerprint and os.path.exists(os.path.join(OUT_DIR, "chunks.json")):
            return f"Full-text search index: up to date ({len(sources)} books)."

    pagefind = find_pagefind()
    tmp = tempfile.mkdtemp(prefix="rp-search-")
    try:
        site_dir = os.path.join(tmp, "site")
        pf_dir = os.path.join(tmp, "pagefind")
        n_chunks, words = _write_chunks(site_dir, sources, src_dir)
        cmd = pagefind + ["--site", site_dir, "--output-path", pf_dir, "--force-language", "en", "--quiet"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise BuildError("pagefind failed:\n" + (r.stdout or "") + (r.stderr or ""))
        with open(os.path.join(pf_dir, "pagefind-entry.json"), encoding="utf-8") as f:
            entry = json.load(f)
        pages = sum(l.get("page_count", 0) for l in entry.get("languages", {}).values())
        if pages != n_chunks:
            raise BuildError(f"pagefind indexed {pages} chunks, expected {n_chunks}")

        staged = os.path.join(tmp, "out")
        os.makedirs(staged)
        for fn in RUNTIME_FILES:
            shutil.copyfile(os.path.join(pf_dir, fn), os.path.join(staged, fn))
        # The language metadata index (pagefind.<lang>_<hash>.pf_meta) is required
        # at runtime; without it every search fails.
        metas = sorted(fn for fn in os.listdir(pf_dir) if fn.endswith(".pf_meta"))
        if not metas:
            raise BuildError("pagefind did not write a .pf_meta metadata index")
        for fn in metas:
            shutil.copyfile(os.path.join(pf_dir, fn), os.path.join(staged, fn))
        for sub in ("index", "fragment"):
            shutil.copytree(os.path.join(pf_dir, sub), os.path.join(staged, sub))
        fmap = _fragment_map(pf_dir)
        slugs = sorted({b["slug"] for b, _, _ in sources})
        missing = set(slugs) - set(fmap.values())
        if missing:
            raise BuildError("books missing from the index: " + ", ".join(sorted(missing)))
        catalog = []
        for b in books:
            item = {
                "slug": b["slug"],
                "title": b["title"],
                "author": b["author"],
                "year": str(b.get("year", "")),
                "category": b.get("categoryLabel", ""),
            }
            if b.get("cover", {}).get("path"):
                item["cover"] = b["cover"]["path"]
            catalog.append(item)
        catalog.sort(key=lambda x: x["slug"])
        with open(os.path.join(staged, "chunks.json"), "w", encoding="utf-8") as f:
            json.dump({"books": catalog, "chunks": dict(sorted(fmap.items()))}, f,
                      ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        with open(os.path.join(staged, "build.json"), "w", encoding="utf-8") as f:
            json.dump({
                "fingerprint": fingerprint,
                "pagefind": PAGEFIND_VERSION,
                "books": len(sources),
                "chunks": n_chunks,
                "words": words,
            }, f, indent=2)
            f.write("\n")
        _sync_dir(staged, OUT_DIR)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return (f"Full-text search index: rebuilt pagefind/ from {len(sources)} books "
            f"({n_chunks} passages, {words} words) with Pagefind {PAGEFIND_VERSION}.")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the Recovered Pages full-text search index.")
    ap.add_argument("--epubs", help="directory containing the books' EPUB files")
    ap.add_argument("--force", action="store_true", help="rebuild even if the sources are unchanged")
    args = ap.parse_args(argv)
    with open(DATA_PATH, encoding="utf-8") as f:
        books = json.load(f)["books"]
    try:
        print(build_search_index(books, epub_dir=args.epubs, force=args.force))
    except BuildError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
