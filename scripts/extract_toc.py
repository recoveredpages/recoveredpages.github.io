#!/usr/bin/env python3
import zipfile, os, re, json, sys, glob, html
from lxml import etree

def txt(e):
    return ' '.join(''.join(e.itertext()).split())

def nav_tree(path):
    z = zipfile.ZipFile(path)
    opf = [n for n in z.namelist() if n.endswith('.opf')][0]
    o = etree.fromstring(z.read(opf))
    base = os.path.dirname(opf)
    nav = ncx = None
    for it in o.iter('{*}item'):
        if 'nav' in (it.get('properties') or '').split():
            nav = os.path.normpath(os.path.join(base, it.get('href')))
        if it.get('media-type') == 'application/x-dtbncx+xml':
            ncx = os.path.normpath(os.path.join(base, it.get('href')))
    def walk_ol(ol):
        res = []
        for li in ol.findall('{*}li'):
            a = li.find('{*}a')
            if a is None:
                a = li.find('{*}span')
            sub = li.find('{*}ol')
            res.append({'label': txt(a) if a is not None else '', 'children': walk_ol(sub) if sub is not None else []})
        return res
    if nav:
        t = etree.fromstring(z.read(nav))
        for n in t.iter('{*}nav'):
            if 'toc' in (n.get('{http://www.idpf.org/2007/ops}type') or '').split():
                ol = n.find('{*}ol')
                if ol is not None:
                    return walk_ol(ol), 'nav'
    t = etree.fromstring(z.read(ncx))
    nm = t.find('{*}navMap')
    def walk_np(parent):
        res = []
        for np in parent.findall('{*}navPoint'):
            lab = np.find('{*}navLabel')
            res.append({'label': txt(lab) if lab is not None else '', 'children': walk_np(np)})
        return res
    return walk_np(nm), 'ncx'

CHAPTERISH = re.compile(
    r'^(chapter|chap\.|letter|lecture|section|§|\d)', re.I)

FRONT = re.compile(
    r'^(dedication|preface\b.*|.*\bpreface|prefatory note|recommendatory notice|introduction.*|.*introduction|'
    r'note|advertisement|certificate|notice|recommendations|declaration|biography.*|biographical.*|'
    r'list of .*|analysis of the argument|epitome of the argument|translator.*|editor.*|map of .*|chronology.*|'
    r'chronological table.*|note on spelling.*|itinerary|special notice.*|bibliography|abbreviations)$', re.I)

BOILER = re.compile(
    r'^(cover|front cover|(the )?(\d{4} )?title page.*|title and colophon|half[- ]title.*|front matter|copyright( notice)?(\b.*)?|'
    r'(a |the )?(note|about|editorial notice)( on| about)? this edition|editorial notice|edition note|'
    r'contents(\b.*)?|analytical contents|table of contents|frontispiece|illustrations|list of illustrations)$', re.I)

def is_boiler(label):
    return bool(BOILER.match(label.strip().rstrip('.')))

def norm(s):
    s = html.unescape(s).lower()
    s = re.sub(r'[^a-z0-9 ]+', ' ', s)
    return ' '.join(s.split())

def is_title_like(label, book):
    """True when the entry is the book's own title / title-page entry."""
    a = norm(label)
    if not a:
        return True
    for t in book['_titles']:
        t = norm(t)
        if not t:
            continue
        if a == t:
            return True
        # "Title (Annotated)" vs "Title": one is a prefix of the other at a word boundary,
        # but only when the shorter one is most of the longer one.
        short, long_ = sorted((a, t), key=len)
        if long_.startswith(short + ' ') and len(short) >= 0.6 * len(long_) and len(short.split()) >= 2:
            return True
    # A leading entry that is the bare title without its subtitle ("History of Florida",
    # "Romanism at Home") and has no children of its own.
    if book.get('_leading') and not book.get('_leading_kids'):
        for t in book['_titles']:
            t = norm(t)
            if t.startswith(a + ' ') and len(a.split()) >= 2:
                return True
    return False

def clean(nodes, book, top=False):
    out = []
    for n in nodes:
        lab = n['label'].strip()
        kids = n['children']
        if is_boiler(lab):
            continue
        if top:
            book['_leading'] = nodes.index(n) == 0
            book['_leading_kids'] = bool(kids)
        if top and is_title_like(lab, book):
            # title/volume wrapper: promote its children in place
            out.extend(clean(kids, book, top=True))
            continue
        out.append({'label': lab, 'children': clean(kids, book)})
    return out

# Books whose contents stay at two levels even when their EPUB nav has a third.
# Dorchester is held at two levels because several of its third-level section
# titles carry scan errors in the EPUB nav (e.g. "Jesiiit", "Stindering").
MAX_DEPTH = {'dorchester': 2}

def build(nodes, book):
    nodes = clean(nodes, book, top=True)
    # unwrap single wrappers repeatedly
    while len(nodes) == 1 and nodes[0]['children']:
        nodes = clean(nodes[0]['children'], book, top=True)
    # If the top level is only a handful of entries once prefaces etc. are set aside,
    # and some of them are parts/books with chapters beneath, show those chapters too.
    core = [n for n in nodes if not FRONT.search(n['label'].strip())]
    chapterish = [n for n in core if CHAPTERISH.match(n['label'].strip())]
    expand = len(core) <= 6 and len(chapterish) <= 1 and any(n['children'] for n in core)
    result = []
    for n in nodes:
        item = {'label': n['label']}
        if expand and n['children']:
            kids = []
            for c in n['children']:
                if is_boiler(c['label']):
                    continue
                # Keep a third level (e.g. Treatise > Part > Chapter) when the EPUB nav has one.
                grand = [g['label'].strip() for g in c['children'] if not is_boiler(g['label'])]
                if MAX_DEPTH.get(book.get('slug'), 3) < 3:
                    grand = []
                if grand:
                    kids.append({'label': c['label'], 'children': grand})
                else:
                    kids.append(c['label'])
            if kids:
                item['children'] = kids
        result.append(item)
    return result

def count(items):
    n = 0
    for i in items:
        n += 1
        for c in i.get('children', []):
            if isinstance(c, dict):
                n += 1 + len(c.get('children', []))
            else:
                n += 1
    return n

def load_epub_titles(epub_dir, books):
    """dc:title of each EPUB, used (with the site title) to spot title-page entries."""
    titles = {}
    for b in books:
        z = zipfile.ZipFile(os.path.join(epub_dir, b['epub']['filename']))
        opf = [n for n in z.namelist() if n.endswith('.opf')][0]
        o = etree.fromstring(z.read(opf))
        t = o.find('.//{http://purl.org/dc/elements/1.1/}title')
        titles[b['slug']] = txt(t) if t is not None else ''
    return titles


def extract_all(epub_dir, books):
    titles = load_epub_titles(epub_dir, books)
    out, sources = {}, {}
    for b in books:
        bb = dict(b)
        bb['_titles'] = [b['title'], titles[b['slug']]]
        nodes, src = nav_tree(os.path.join(epub_dir, b['epub']['filename']))
        out[b['slug']] = build(nodes, bb)
        sources[b['slug']] = src
    return out, sources


if __name__ == '__main__':
    # Usage: extract_toc.py EPUB_DIR [OUT_JSON]
    # EPUB_DIR must hold the live books-v1 EPUBs under their release file names.
    epub_dir = sys.argv[1]
    books = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'books.json'), encoding='utf-8'))['books']
    res, sources = extract_all(epub_dir, books)
    for b in books:
        items = res[b['slug']]
        print(f"== {b['slug']} ({sources[b['slug']]}) top={len(items)} total={count(items)}")
        for i in items:
            print('   -', i['label'], f"[+{len(i['children'])}]" if i.get('children') else '')
            for c in i.get('children', []):
                if isinstance(c, dict):
                    print('       *', c['label'], f"[+{len(c['children'])}]")
                    for g in c['children']:
                        print('           -', g)
                else:
                    print('       *', c)
    if len(sys.argv) > 2:
        ordered = {b['slug']: res[b['slug']] for b in books}
        with open(sys.argv[2], 'w', encoding='utf-8') as f:
            json.dump(ordered, f, ensure_ascii=False, indent=1)
            f.write('\n')
