#!/usr/bin/env python3
"""
Build the web reader files for Recovered Pages.

Called by scripts/build_site.py (see build_reader()). Can also be run alone:

  python3 scripts/build_reader.py [--epubs DIR] [--force]

Output (committed to the repository, served by GitHub Pages):

  reader/<slug>/meta.json      book title, author, PDF/EPUB download URLs, the list of
                               chapters (spine documents, in reading order) with titles
                               and contents entries, and a compact paragraph map
  reader/<slug>/<doc>.html     one HTML fragment per spine document (chapter), cleaned
                               from the EPUB: scripts, styles and page-marker noise removed,
                               links rewritten to reader links, images pointed at reader/<slug>/img/
  reader/<slug>/img/*          the book's illustrations, resized and re-encoded as WebP
                               (SVG figures are kept as SVG)
  reader/build.json            fingerprint of the sources and of this generator

The chapters are the same spine documents, in the same order, that
scripts/build_search_index.py reads, and the paragraph map is built with the same
paragraph extraction. Each search passage (a Pagefind chunk, "<slug>--NNNN") is a run
of those paragraphs, so the map lets the reader turn a search hit
(chunk number + word position of the match, from Pagefind's result data) into the
chapter and the paragraph that contain it:

  read.html?book=<slug>&k=<chunk>&w=<word position>&q=<query>

Paragraphs carry id="r-N" anchors (N counts paragraphs within the chapter), unless the
element already has an id.

The build is skipped when the EPUBs are not available and reader/ already exists, so an
ordinary rebuild without the EPUB cache keeps the committed reader unchanged. The output
is deterministic: the same EPUBs give byte-identical files.
"""

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
import zipfile
from urllib.parse import quote

from lxml import etree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_search_index as bsi  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "books.json")
OUT_DIR = os.path.join(ROOT, "reader")

READER_FORMAT = 1  # bump when the generated reader files change shape
IMAGE_MAX_WIDTH = 1000
IMAGE_QUALITY = 72

XHTML = "http://www.w3.org/1999/xhtml"
OPS = "http://www.idpf.org/2007/ops"
XLINK = "http://www.w3.org/1999/xlink"

SKIP_CLASSES = bsi.SKIP_CLASSES
BLOCK_TAGS = bsi.BLOCK_TAGS

VOID_TAGS = {"br", "hr", "img", "wbr", "col", "area", "source", "embed", "input", "meta", "link"}
DROP_TAGS = {"script", "style", "link", "meta", "head"}
KEEP_ATTRS = {
    "id", "class", "href", "src", "alt", "title", "colspan", "rowspan", "scope", "lang",
    "dir", "start", "span", "headers", "role", "datetime", "cite",
}


class BuildError(Exception):
    pass


def local(tag):
    if not isinstance(tag, str):
        return None
    return tag.split("}", 1)[1] if tag.startswith("{") else tag


def ops_type(el):
    return el.get("{%s}type" % OPS) or el.get("epub:type")


def skip_here(el):
    """Same rule as build_search_index._BodyText._skip_here."""
    tag = local(el.tag)
    classes = set((el.get("class") or "").split())
    if tag in ("script", "style"):
        return True
    if classes & SKIP_CLASSES:
        return True
    if ops_type(el) in ("noteref", "pagebreak"):
        return True
    if "hidden" in el.attrib:
        return True
    return False


def parse_xml(data):
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, recover=False, huge_tree=True)
    return etree.fromstring(data, parser)


# ---------------------------------------------------------------- paragraphs

def paragraph_lines(root):
    """Return [(line, owner_element)] for one document, identical to the search
    index's paragraph extraction (build_search_index._BodyText), and remember which
    element owns each line. Verified to reproduce epub_paragraphs() exactly."""
    body = None
    for el in root.iter():
        if local(el.tag) == "body":
            body = el
            break
    lines = []
    cur = ["", []]

    def brk():
        nonlocal cur
        lines.append(cur)
        cur = ["", []]

    def add(text, owner):
        cur[0] += text
        if owner is not None and (not cur[1] or cur[1][-1] is not owner):
            cur[1].append(owner)

    def walk(el, owner_block):
        tag = local(el.tag)
        if tag is None:  # comment or processing instruction
            if el.tail:
                add(el.tail, owner_block)
            return
        if tag == "sup":
            txt = "".join(el.itertext())
            if not re.fullmatch(r"[\d\s*†‡]+", txt or "0"):
                add(txt, owner_block)
            if el.tail:
                add(el.tail, owner_block)
            return
        if skip_here(el):
            if el.tail:
                add(el.tail, owner_block)
            return
        is_block = tag in BLOCK_TAGS
        if is_block:
            brk()
        if tag == "img":
            add(" ", owner_block)
        ob = el if is_block else owner_block
        if el.text:
            add(el.text, ob)
        for ch in el:
            walk(ch, ob)
        if is_block:
            brk()
        if el.tail:
            add(el.tail, owner_block)

    if body is not None:
        if body.text:
            add(body.text, body)
        for ch in body:
            walk(ch, body)
    brk()

    out = []
    for text, owners in lines:
        text = text.replace("\u00ad", "").replace("\u00a0", " ")
        line = re.sub(r"\s+", " ", text).strip()
        if re.match(r"^\.\s", line):
            line = re.sub(r"^[.\s]+(?=\S)", "", line)
        if line:
            if len(owners) != 1:
                raise BuildError("a paragraph has %d owning elements" % len(owners))
            out.append((line, owners[0]))
    return out


# ---------------------------------------------------------------- cleaning

def esc_text(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def esc_attr(s):
    return esc_text(s).replace('"', "&quot;")


class ChapterCleaner:
    def __init__(self, slug, doc_names, image_map):
        self.slug = slug
        self.doc_names = doc_names  # basename -> chapter id
        self.image_map = image_map  # epub media path -> output image name
        self.images_used = set()

    def reader_href(self, target_doc, frag):
        cid = self.doc_names.get(target_doc)
        if cid is None:
            return None
        href = "read.html?book=%s&amp;ch=%s" % (quote(self.slug), quote(cid))
        if frag:
            href += "#" + quote(frag, safe="-._~")
        return href

    def rewrite_href(self, href, doc_path):
        href = href.strip()
        if not href:
            return None
        if href.startswith("#"):
            return "#" + quote(href[1:], safe="-._~")
        if re.match(r"^[a-z][a-z0-9+.-]*:", href, re.I):
            if href.lower().startswith(("http://", "https://", "mailto:")):
                return esc_attr(href)
            return None
        path, _, frag = href.partition("#")
        target = posixpath.normpath(posixpath.join(posixpath.dirname(doc_path), path))
        return self.reader_href(posixpath.basename(target), frag)

    def image_src(self, src, doc_path):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(doc_path), src))
        name = self.image_map.get(target)
        if not name:
            return None
        self.images_used.add(target)
        return "reader/%s/img/%s" % (quote(self.slug), quote(name))

    def serialize(self, el, doc_path, out):
        tag = local(el.tag)
        if tag is None:
            if el.tail:
                out.append(esc_text(el.tail))
            return
        if tag in DROP_TAGS:
            if el.tail:
                out.append(esc_text(el.tail))
            return
        attrs = []
        drop_element = False
        for k, v in el.attrib.items():
            if k.startswith("{"):
                ns, _, ln = k[1:].partition("}")
                if ns == "http://www.w3.org/XML/1998/namespace" and ln == "lang":
                    k = "lang"
                elif ns == XLINK and ln == "href":
                    k = "href"
                else:
                    continue
            if k.startswith("on") or k not in KEEP_ATTRS:
                continue
            if k == "href":
                if tag != "a":
                    continue
                v2 = self.rewrite_href(v, doc_path)
                if v2 is None:
                    continue
                attrs.append('href="%s"' % v2)
                if re.match(r"^https?://", v.strip(), re.I):
                    attrs.append('rel="noopener noreferrer"')
                continue
            if k == "src":
                if tag != "img":
                    continue
                v2 = self.image_src(v, doc_path)
                if v2 is None:
                    drop_element = True
                    continue
                attrs.append('src="%s"' % v2)
                continue
            attrs.append('%s="%s"' % (k, esc_attr(v)))
        if tag == "img":
            if not any(a.startswith("alt=") for a in attrs):
                attrs.append('alt=""')
            attrs.append('loading="lazy"')
            attrs.append('decoding="async"')
        if tag == "a" and not any(a.startswith("href=") for a in attrs):
            # A link whose target cannot be resolved becomes plain text.
            tag_out = "span"
            attrs = [a for a in attrs if not a.startswith("rel=")]
        else:
            tag_out = tag
        if drop_element:
            if el.tail:
                out.append(esc_text(el.tail))
            return
        out.append("<" + tag_out + ("" if not attrs else " " + " ".join(attrs)) + ">")
        if tag not in VOID_TAGS:
            if el.text:
                out.append(esc_text(el.text))
            for ch in el:
                self.serialize(ch, doc_path, out)
            out.append("</" + tag_out + ">")
        if el.tail:
            out.append(esc_text(el.tail))

    def chapter_html(self, root, doc_path):
        body = None
        for el in root.iter():
            if local(el.tag) == "body":
                body = el
                break
        out = []
        if body is None:
            return ""
        if body.text and body.text.strip():
            out.append(esc_text(body.text))
        for ch in body:
            self.serialize(ch, doc_path, out)
        html = "".join(out)
        html = re.sub(r"[ \t]+\n", "\n", html)
        html = re.sub(r"\n{3,}", "\n\n", html)
        return html.strip() + "\n"


# ---------------------------------------------------------------- titles

def text_of(el):
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def nav_entries(z):
    """Contents entries from the EPUB nav document, in order: (file, fragment, label, depth)."""
    navs = [n for n in z.namelist() if n.endswith("nav.xhtml")]
    if not navs:
        return []
    try:
        root = parse_xml(z.read(navs[0]))
    except etree.XMLSyntaxError:
        return []
    toc = None
    for el in root.iter():
        if local(el.tag) == "nav" and "toc" in (ops_type(el) or "").split():
            toc = el
            break
    if toc is None:
        return []
    base = posixpath.dirname(navs[0])
    entries = []

    def walk_list(ol, depth):
        for li in ol:
            if local(li.tag) != "li":
                continue
            for ch in li:
                t = local(ch.tag)
                if t in ("a", "span"):
                    href = ch.get("href")
                    label = text_of(ch)
                    if href and label:
                        path, _, frag = href.partition("#")
                        full = posixpath.normpath(posixpath.join(base, path)) if path else ""
                        entries.append((posixpath.basename(full), frag, label, depth))
                    break
            for ch in li:
                if local(ch.tag) == "ol":
                    walk_list(ch, depth + 1)

    for ch in toc:
        if local(ch.tag) == "ol":
            walk_list(ch, 0)
    return entries


def heading_title(root):
    for el in root.iter():
        t = local(el.tag)
        if t in ("h1", "h2", "h3", "h4"):
            txt = text_of(el)
            if txt:
                return txt
    return ""


# ---------------------------------------------------------------- images

def convert_image(data, name):
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > IMAGE_MAX_WIDTH:
        h = max(1, round(im.height * IMAGE_MAX_WIDTH / im.width))
        im = im.resize((IMAGE_MAX_WIDTH, h), Image.LANCZOS)
    if im.mode in ("RGBA", "LA", "P", "PA"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=IMAGE_QUALITY, method=6)
    return buf.getvalue()


# ---------------------------------------------------------------- book

def build_book(b, epub_path, out_root):
    slug = b["slug"]
    z = zipfile.ZipFile(epub_path)
    docs = bsi._spine_docs(z)
    if not docs:
        raise BuildError(f"{slug}: no spine documents")
    names = [posixpath.basename(d) for d in docs]
    if len(set(names)) != len(names):
        raise BuildError(f"{slug}: duplicate spine document names")
    chapter_ids = [os.path.splitext(n)[0] for n in names]
    doc_names = dict(zip(names, chapter_ids))

    # Images referenced from the spine documents.
    image_map = {}
    for d in docs:
        s = z.read(d).decode("utf-8")
        for src in re.findall(r'<img\b[^>]*?\ssrc="([^"]+)"', s):
            if re.match(r"^[a-z]+:", src, re.I):
                continue
            full = posixpath.normpath(posixpath.join(posixpath.dirname(d), src))
            if full not in image_map:
                stem, ext = posixpath.splitext(posixpath.basename(full))
                image_map[full] = stem + (".svg" if ext.lower() == ".svg" else ".webp")
    if len(set(image_map.values())) != len(image_map):
        raise BuildError(f"{slug}: two images would get the same output name")

    book_dir = os.path.join(out_root, slug)
    os.makedirs(book_dir, exist_ok=True)
    cleaner = ChapterCleaner(slug, doc_names, image_map)

    entries = nav_entries(z)
    by_file = {}
    for f, frag, label, depth in entries:
        by_file.setdefault(f, []).append((frag, label, depth))

    chapters = []
    para_map = []  # (chapter index, anchor, word count) in reading order
    all_lines = []
    for ci, d in enumerate(docs):
        root = parse_xml(z.read(d))
        lines = paragraph_lines(root)
        # Check against the search index extraction for this document.
        n = 0
        used_ids = set()
        for el in root.iter():
            if isinstance(el.tag, str) and el.get("id"):
                used_ids.add(el.get("id"))
        for line, owner in lines:
            anchor = owner.get("id")
            if not anchor:
                n += 1
                anchor = "r-%d" % n
                while anchor in used_ids:
                    n += 1
                    anchor = "r-%d" % n
                owner.set("id", anchor)
                used_ids.add(anchor)
            para_map.append((ci, anchor, len(line.split(" "))))
            all_lines.append(line)
        html = cleaner.chapter_html(root, d)
        with open(os.path.join(book_dir, chapter_ids[ci] + ".html"), "w", encoding="utf-8") as f:
            f.write(html)

        base = names[ci]
        navs = by_file.get(base, [])
        if base == "title_page.xhtml" and not navs:
            title = "Title page"
        elif navs:
            title = navs[0][1]
        else:
            title = heading_title(root) or ("Section %d" % (ci + 1))
        ch = {"id": chapter_ids[ci], "title": title}
        subs = []
        for frag, label, depth in navs[1:] if navs and not navs[0][0] else navs:
            if frag:
                subs.append([frag, label, depth])
        # Entries that point at an anchor in this file, other than the chapter's own entry.
        subs = []
        seen_first = False
        for frag, label, depth in navs:
            if not seen_first and not frag:
                seen_first = True
                continue
            if not seen_first and frag and label == title:
                seen_first = True
                continue
            if frag:
                subs.append([frag, label, depth])
            elif label != title:
                subs.append(["", label, depth])
        if subs:
            ch["subs"] = subs
        chapters.append(ch)

    # The paragraph sequence must be exactly the one the search index chunked.
    expected = bsi.epub_paragraphs(epub_path)
    if expected != all_lines:
        raise BuildError(f"{slug}: reader paragraphs differ from the search index paragraphs")

    chunks = bsi.chunk_paragraphs(all_lines)
    chunk_starts = []
    p = 0
    for c in chunks:
        chunk_starts.append(p)
        p += len(c)

    # Images
    img_bytes = 0
    if cleaner.images_used:
        os.makedirs(os.path.join(book_dir, "img"), exist_ok=True)
    for full in sorted(cleaner.images_used):
        data = z.read(full)
        name = image_map[full]
        if name.endswith(".svg"):
            out = data
        else:
            out = convert_image(data, name)
        with open(os.path.join(book_dir, "img", name), "wb") as f:
            f.write(out)
        img_bytes += len(out)

    # Paragraph map, compact: "chapter.anchor.words" per paragraph, anchors written
    # as "#N" when they are the generated "r-N".
    enc = []
    for ci, anchor, words in para_map:
        m = re.fullmatch(r"r-(\d+)", anchor)
        a = "#" + m.group(1) if m else anchor
        if "." in a or "," in a:
            raise BuildError(f"{slug}: anchor {anchor!r} cannot be encoded")
        enc.append(f"{ci}.{a}.{words}")

    meta = {
        "slug": slug,
        "title": b["title"],
        "author": b["author"],
        "year": str(b.get("year", "")),
        "pdf": {"url": b["pdf"]["url"], "size": b["pdf"].get("size", "")},
        "epub": {"url": b["epub"]["url"], "size": b["epub"].get("size", "")},
        "headWords": len(b["title"].split(" ")) + len(b["author"].split(" ")),
        "chapters": chapters,
        "chunks": chunk_starts,
        "paras": ",".join(enc),
    }
    with open(os.path.join(book_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    return {
        "chapters": len(chapters),
        "paragraphs": len(para_map),
        "chunks": len(chunks),
        "images": len(cleaner.images_used),
        "imageBytes": img_bytes,
    }


# ---------------------------------------------------------------- build

def generator_fingerprint():
    h = hashlib.sha256()
    for p in (os.path.abspath(__file__), os.path.abspath(bsi.__file__)):
        with open(p, "rb") as f:
            h.update(f.read())
    try:
        import PIL
        pil = PIL.__version__
    except ImportError:
        pil = "none"
    h.update(f"format={READER_FORMAT};lxml={etree.__version__};pillow={pil};"
             f"img={IMAGE_MAX_WIDTH},{IMAGE_QUALITY};chunk={bsi.CHUNK_CHARS}\n".encode())
    return h.hexdigest()


def build_reader(books, epub_dir=None, force=False):
    sources = bsi.catalog_sources(books)
    src_dir = bsi.find_epub_dir(epub_dir)
    stamp_path = os.path.join(OUT_DIR, "build.json")
    if src_dir is None:
        if epub_dir or os.environ.get("RP_EPUB_DIR"):
            raise BuildError("the EPUB directory given for the web reader does not exist")
        if os.path.exists(stamp_path):
            return "Web reader: EPUB sources not found; kept the existing reader/ files."
        raise BuildError("no EPUB directory found and no existing reader/ files")

    problems = []
    for b, fn, digest in sources:
        p = os.path.join(src_dir, fn)
        if not os.path.exists(p):
            problems.append(f"{b['slug']}: {fn} is missing from {src_dir}")
        elif bsi.sha256_file(p) != digest:
            problems.append(f"{b['slug']}: {fn} does not match the books-v1 release hash")
    if problems:
        raise BuildError("web reader sources:\n  " + "\n  ".join(problems))

    h = hashlib.sha256()
    h.update(generator_fingerprint().encode())
    for b, fn, digest in sources:
        h.update(f"{b['slug']}\t{fn}\t{digest}\t{b['title']}\t{b['author']}\t{b.get('year', '')}\t"
                 f"{b['pdf']['url']}\t{b['pdf'].get('size', '')}\t{b['epub']['url']}\t{b['epub'].get('size', '')}\n".encode())
    fingerprint = h.hexdigest()
    if not force and os.path.exists(stamp_path):
        try:
            with open(stamp_path, encoding="utf-8") as f:
                old = json.load(f)
        except ValueError:
            old = {}
        if old.get("fingerprint") == fingerprint:
            return (f"Web reader: up to date ({old.get('books', len(sources))} books, "
                    f"{old.get('chapters', '?')} chapters).")

    tmp = tempfile.mkdtemp(prefix="rp-reader-")
    try:
        staged = os.path.join(tmp, "reader")
        os.makedirs(staged)
        totals = {"chapters": 0, "paragraphs": 0, "chunks": 0, "images": 0, "imageBytes": 0}
        for b, fn, _ in sources:
            r = build_book(b, os.path.join(src_dir, fn), staged)
            for k in totals:
                totals[k] += r[k]
        with open(os.path.join(staged, "build.json"), "w", encoding="utf-8") as f:
            json.dump({
                "fingerprint": fingerprint,
                "format": READER_FORMAT,
                "books": len(sources),
                **totals,
            }, f, indent=2)
            f.write("\n")
        bsi._sync_dir(staged, OUT_DIR)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return (f"Web reader: rebuilt reader/ from {len(sources)} books "
            f"({totals['chapters']} chapters, {totals['images']} images).")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the Recovered Pages web reader files.")
    ap.add_argument("--epubs", help="directory containing the books' EPUB files")
    ap.add_argument("--force", action="store_true", help="rebuild even if the sources are unchanged")
    args = ap.parse_args(argv)
    with open(DATA_PATH, encoding="utf-8") as f:
        books = json.load(f)["books"]
    try:
        print(build_reader(books, epub_dir=args.epubs, force=args.force))
    except (BuildError, bsi.BuildError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
