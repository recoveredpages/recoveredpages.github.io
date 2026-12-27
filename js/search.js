/* Full-text search of the books on Recovered Pages.
   Uses the Pagefind runtime in /pagefind/ and pagefind/chunks.json, which maps
   each indexed passage to its book. Queries of two or more words are matched as
   an exact phrase. */
(function () {
  "use strict";

  var form = document.getElementById("fulltext-search");
  var input = document.getElementById("fulltext-q");
  var status = document.getElementById("search-status");
  var results = document.getElementById("search-results");
  var moreWrap = document.getElementById("search-more");
  var moreBtn = document.getElementById("search-more-btn");
  var note = document.getElementById("search-note");
  if (!form || !input || !results) return;

  var PAGE = 10;
  var SNIPPETS = 2;
  var pagefind = null;
  var chunkMap = null;
  var booksBySlug = {};
  var loading = null;
  var runId = 0;
  var state = { query: "", groups: [], shown: 0, mode: "" };

  // Filters: narrow the books that matched by category, author, and century.
  // Book metadata comes from the compact catalog embedded in search.html.
  var filtersBox = document.getElementById("search-filters");
  var clearBtn = document.getElementById("search-filters-clear");
  var filterSel = {
    category: document.getElementById("search-filter-category"),
    author: document.getElementById("search-filter-author"),
    century: document.getElementById("search-filter-century")
  };
  var filters = { category: "", author: "", century: "" };
  var catalog = {};
  var categoryNames = {};
  var authorLabels = {};
  var centuryNames = {};
  (function readCatalog() {
    try {
      var c = document.getElementById("search-catalog");
      catalog = c ? JSON.parse(c.textContent) : {};
      var n = document.getElementById("search-category-names");
      categoryNames = n ? JSON.parse(n.textContent) : {};
    } catch (e) {
      catalog = {};
    }
    Object.keys(catalog).forEach(function (slug) {
      var m = catalog[slug];
      if (m && !(m[1] in authorLabels)) authorLabels[m[1]] = m[2];
    });
    if (filterSel.century) {
      Array.prototype.forEach.call(filterSel.century.options, function (o) {
        if (o.value) centuryNames[o.value] = o.textContent;
      });
    }
  })();

  function meta(slug) {
    return catalog[slug] || null;
  }

  function filtersActive() {
    return !!(filters.category || filters.author || filters.century);
  }

  // Does a book pass the active filters? "skip" leaves one filter out, which is
  // used to count the options of that filter.
  function passes(slug, skip) {
    var m = meta(slug);
    if (!m) return !filtersActive();
    if (filters.category && skip !== "category" && m[0] !== filters.category) return false;
    if (filters.author && skip !== "author" && m[1] !== filters.author) return false;
    if (filters.century && skip !== "century" && String(m[3]) !== filters.century) return false;
    return true;
  }

  function readFiltersFromUrl() {
    var p = new URLSearchParams(window.location.search);
    var cat = p.get("cat") || p.get("category") || "";
    var au = p.get("author") || "";
    var ce = p.get("century") || "";
    filters.category = Object.prototype.hasOwnProperty.call(categoryNames, cat) ? cat : "";
    filters.author = Object.prototype.hasOwnProperty.call(authorLabels, au) ? au : "";
    filters.century = Object.prototype.hasOwnProperty.call(centuryNames, ce) ? ce : "";
  }

  // Rebuild the options of one filter from the books that matched the query and
  // the other filters, with counts, keeping the current choice selected.
  function fillOptions(kind, all) {
    var sel = filterSel[kind];
    if (!sel) return;
    var counts = {};
    var labels = {};
    all.forEach(function (g) {
      if (!passes(g.slug, kind)) return;
      var m = meta(g.slug);
      if (!m) return;
      var v = kind === "category" ? m[0] : kind === "author" ? m[1] : String(m[3]);
      counts[v] = (counts[v] || 0) + 1;
      labels[v] = kind === "category" ? (categoryNames[v] || v) : kind === "author" ? m[2] : (centuryNames[v] || v);
    });
    var current = filters[kind];
    if (current && !(current in counts)) {
      counts[current] = 0;
      labels[current] = kind === "category" ? (categoryNames[current] || current)
        : kind === "author" ? (authorLabels[current] || current) : (centuryNames[current] || current);
    }
    var values = Object.keys(counts);
    if (kind === "century") {
      values.sort(function (a, b) { return Number(a) - Number(b); });
    } else if (kind === "category") {
      var order = Array.prototype.map.call(sel.options, function (o) { return o.value; });
      var catOrder = Object.keys(categoryNames);
      values.sort(function (a, b) { return catOrder.indexOf(a) - catOrder.indexOf(b); });
    } else {
      values.sort(function (a, b) { return a.localeCompare(b, "en", { sensitivity: "base" }); });
    }
    var first = sel.options[0];
    sel.textContent = "";
    sel.appendChild(first);
    values.forEach(function (v) {
      var o = document.createElement("option");
      o.value = v;
      o.textContent = labels[v] + " (" + counts[v] + ")";
      sel.appendChild(o);
    });
    sel.value = current;
    if (sel.value !== current) sel.value = "";
  }

  function syncFilterUI(all) {
    if (!filtersBox) return;
    var show = !!(state.query && all.length);
    filtersBox.hidden = !show;
    if (!show) return;
    fillOptions("category", all);
    fillOptions("author", all);
    fillOptions("century", all);
    if (clearBtn) clearBtn.hidden = !filtersActive();
  }

  function base() {
    // search.html lives at the site root.
    return new URL("pagefind/", window.location.href).href;
  }

  function load() {
    if (loading) return loading;
    loading = Promise.all([
      import(base() + "pagefind.js"),
      fetch(base() + "chunks.json").then(function (r) {
        if (!r.ok) throw new Error("chunks.json " + r.status);
        return r.json();
      })
    ]).then(function (pair) {
      pagefind = pair[0];
      chunkMap = pair[1].chunks || {};
      (pair[1].books || []).forEach(function (b) { booksBySlug[b.slug] = b; });
      return pagefind.init();
    });
    return loading;
  }

  function fold(s) {
    return String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
      .replace(/[\u2018\u2019\u02bc]/g, "'").toLowerCase();
  }

  function words(s) {
    return fold(s).match(/[\p{L}\p{N}]+(?:'[\p{L}\p{N}]+)*/gu) || [];
  }

  function parseQuery(raw) {
    var q = String(raw || "").trim().replace(/\s+/g, " ");
    var quoted = false;
    var m = /^(["\u201c])(.*)(["\u201d])$/.exec(q);
    if (m && m[2].trim()) {
      quoted = true;
      q = m[2].trim();
    }
    var w = words(q);
    return { text: q, words: w, phrase: quoted || w.length > 1, quoted: quoted };
  }

  function setStatus(text) {
    status.textContent = text || "";
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function bookHref(slug) {
    return "books/" + encodeURIComponent(slug) + ".html";
  }

  // Link a passage to the web reader at the chapter and paragraph that contain
  // the match. Pagefind's result url is "/books/<slug>--NNNN.html" (NNNN is the
  // passage's chunk number) and locations[0] is the word position of the match.
  function readerHref(slug, d) {
    var href = "read.html?book=" + encodeURIComponent(slug);
    var m = /--(\d+)\.html/.exec(String((d && (d.raw_url || d.url)) || ""));
    if (m) {
      href += "&k=" + parseInt(m[1], 10);
      var loc = d.locations && d.locations.length ? d.locations[0] : 0;
      href += "&w=" + (parseInt(loc, 10) || 0);
    }
    if (state.query) href += "&q=" + encodeURIComponent(state.query);
    return href;
  }

  // Does the passage text contain the query words consecutively?
  function hasPhrase(content, qw) {
    var cw = words(content);
    if (!qw.length || cw.length < qw.length) return false;
    outer:
    for (var i = 0; i + qw.length <= cw.length; i++) {
      for (var j = 0; j < qw.length; j++) {
        if (cw[i + j] !== qw[j]) continue outer;
      }
      return true;
    }
    return false;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // Keep only <mark> tags from Pagefind's excerpt; escape everything else.
  function safeExcerpt(html) {
    var parts = String(html || "").split(/(<\/?mark>)/);
    return parts.map(function (p) {
      return p === "<mark>" || p === "</mark>" ? p : escapeHtml(p);
    }).join("");
  }

  function plainFromExcerpt(html) {
    var d = document.createElement("div");
    d.innerHTML = safeExcerpt(html);
    return d.textContent || "";
  }

  async function searchChunks(q) {
    var s = await pagefind.search(q);
    return s.results || [];
  }

  // Group passages by book using chunks.json only. Do not call data() here:
  // that would download every matching passage.
  function groupByBook(chunkResults) {
    var order = [];
    var groups = {};
    for (var i = 0; i < chunkResults.length; i++) {
      var r = chunkResults[i];
      var slug = chunkMap[r.id];
      if (!slug) continue;
      if (!groups[slug]) {
        groups[slug] = { slug: slug, hits: [], passages: 0 };
        order.push(slug);
      }
      groups[slug].hits.push(r);
    }
    var out = [];
    for (var k = 0; k < order.length; k++) {
      var g = groups[order[k]];
      g.passages = g.hits.length;
      out.push(g);
    }
    return out;
  }

  function renderBook(g) {
    var b = booksBySlug[g.slug] || { title: g.slug, author: "" };
    var li = el("li", "search-hit");
    var article = el("article", "search-hit-card");
    var h = el("h2", "search-hit-title");
    var a = el("a", "", b.title);
    a.href = bookHref(g.slug);
    h.appendChild(a);
    article.appendChild(h);
    var meta = [b.author, b.year].filter(Boolean).join(", ");
    if (b.category) meta += (meta ? " · " : "") + b.category;
    if (meta) article.appendChild(el("p", "search-hit-meta", meta));
    var list = el("ul", "search-snippets");
    list.setAttribute("aria-label", "Passages from " + b.title);
    article.appendChild(list);
    li.appendChild(article);
    g.list = list;
    g.loaded = 0;
    return li;
  }

  // Phrase checks look only at passages loaded for display, plus a few
  // following passages of that same book if an earlier candidate is not the
  // exact phrase. This keeps a phrase query from downloading every match.
  var PHRASE_LOOKAHEAD = 4;

  async function fillSnippets(g) {
    var want = Math.min(SNIPPETS, g.hits.length);
    var phraseWords = state.mode === "phrase" ? state.phraseWords : null;
    if (g.cursor == null) g.cursor = 0;
    var budget = phraseWords ? want + PHRASE_LOOKAHEAD : want;
    var fetched = 0;
    while (g.loaded < want && g.cursor < g.hits.length && fetched < budget) {
      var d = await g.hits[g.cursor].data();
      g.cursor += 1;
      fetched += 1;
      if (phraseWords && !hasPhrase(d.content || "", phraseWords)) continue;
      var li = el("li", "search-snippet");
      var p = el("p");
      var ex = safeExcerpt(d.excerpt).trim();
      p.innerHTML = "\u2026" + ex + "\u2026";
      var a = el("a", "search-snippet-link");
      a.href = readerHref(g.slug, d);
      a.appendChild(p);
      a.appendChild(el("span", "search-read-hint", "Read this passage"));
      li.appendChild(a);
      g.list.appendChild(li);
      g.loaded += 1;
    }
    if (g.passages > g.loaded && !g.moreNote) {
      var extra = g.passages - g.loaded;
      g.moreNote = el("p", "search-hit-count",
        extra === 1 ? "1 more matching passage in this book" : extra + " more matching passages in this book");
      g.list.parentNode.appendChild(g.moreNote);
    }
  }

  async function showMore(id) {
    var start = state.shown;
    var end = Math.min(state.groups.length, start + PAGE);
    for (var i = start; i < end; i++) {
      if (id !== runId) return;
      var g = state.groups[i];
      results.appendChild(renderBook(g));
      await fillSnippets(g);
    }
    if (id !== runId) return;
    state.shown = end;
    var left = state.groups.length - state.shown;
    moreWrap.hidden = left <= 0;
    if (left > 0) {
      moreBtn.textContent = left > PAGE ? "Show " + PAGE + " more books" : "Show " + left + " more " + (left === 1 ? "book" : "books");
    }
  }

  function updateUrl(q) {
    var url = new URL(window.location.href);
    if (q) url.searchParams.set("q", q); else url.searchParams.delete("q");
    ["category", "author", "century"].forEach(function (k) {
      if (q && filters[k]) url.searchParams.set(k === "category" ? "cat" : k, filters[k]); else { url.searchParams.delete(k); if (k === "category") url.searchParams.delete("cat"); }
    });
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }

  function bookWord(n) { return n === 1 ? "book" : "books"; }

  async function run(raw, pushUrl) {
    var id = ++runId;
    var parsed = parseQuery(raw);
    results.textContent = "";
    moreWrap.hidden = true;
    note.textContent = "";
    note.hidden = true;
    if (pushUrl !== false) updateUrl(String(raw || "").trim());
    if (!parsed.words.length) {
      state = { query: "", all: [], groups: [], shown: 0, mode: "" };
      syncFilterUI([]);
      setStatus("");
      return;
    }
    setStatus("Searching\u2026");
    try {
      await load();
    } catch (e) {
      if (id === runId) setStatus("Search could not be loaded. Please try again later.");
      return;
    }
    if (id !== runId) return;

    var groups = [];
    var mode = "terms";
    try {
      if (parsed.phrase) {
        var phraseQuery = '"' + parsed.words.join(" ") + '"';
        groups = groupByBook(await searchChunks(phraseQuery));
        mode = "phrase";
        if (!groups.length && !parsed.quoted && parsed.words.length > 1) {
          groups = groupByBook(await searchChunks(parsed.words.join(" ")));
          mode = "all";
        }
      } else {
        groups = groupByBook(await searchChunks(parsed.words[0]));
      }
    } catch (e) {
      if (id === runId) setStatus("Search failed. Please try again.");
      return;
    }
    if (id !== runId) return;

    state = { query: parsed.text, all: groups, groups: groups, shown: 0, mode: mode, phraseWords: parsed.words };
    if (!groups.length) {
      syncFilterUI(groups);
      var q0 = "\u201c" + parsed.text + "\u201d";
      if (parsed.phrase) {
        setStatus("No books contain the phrase " + q0 + (parsed.quoted ? "." : ", and none contain all of its words."));
      } else {
        setStatus("No books contain " + q0 + ".");
      }
      return;
    }
    await renderFiltered(id);
  }

  function filterDescription() {
    var parts = [];
    if (filters.category) parts.push(categoryNames[filters.category] || filters.category);
    if (filters.author) parts.push("by " + (authorLabels[filters.author] || filters.author));
    if (filters.century) parts.push("from the " + (centuryNames[filters.century] || filters.century));
    return parts.join(", ");
  }

  // Apply the filters to the books that matched, then show the first page.
  async function renderFiltered(id) {
    var all = state.all || [];
    var groups = filtersActive() ? all.filter(function (g) { return passes(g.slug); }) : all;
    state.groups = groups;
    state.shown = 0;
    results.textContent = "";
    moreWrap.hidden = true;
    syncFilterUI(all);
    var q = "\u201c" + state.query + "\u201d";
    var n = all.length;
    var base;
    if (state.mode === "phrase") {
      base = n + " " + bookWord(n) + (n === 1 ? " contains" : " contain") + " the phrase " + q + ".";
    } else if (state.mode === "all") {
      base = "No books contain the phrase " + q + ". " + n + " " + bookWord(n) + (n === 1 ? " contains" : " contain") + " all of its words.";
    } else {
      base = n + " " + bookWord(n) + (n === 1 ? " contains" : " contain") + " " + q + ".";
    }
    if (filtersActive()) {
      var f = groups.length;
      if (!f) {
        setStatus("None of the " + n + " " + bookWord(n) + " matching " + q + " " + (n === 1 ? "is" : "are") +
          " " + filterDescription() + ". Clear the filters to see all matches.");
        return;
      }
      var desc;
      if (state.mode === "phrase") {
        desc = "contain the phrase " + q;
      } else if (state.mode === "all") {
        desc = "contain all the words of " + q;
      } else {
        desc = "contain " + q;
      }
      setStatus("Showing " + f + " of the " + n + " " + bookWord(n) + " that " + desc +
        ": " + filterDescription() + ".");
    } else {
      setStatus(base);
    }
    await showMore(id);
  }

  function onFilterChange() {
    ["category", "author", "century"].forEach(function (k) {
      if (filterSel[k]) filters[k] = filterSel[k].value || "";
    });
    updateUrl(state.query || String(input.value || "").trim());
    if (state.query && state.all) renderFiltered(++runId);
  }

  ["category", "author", "century"].forEach(function (k) {
    if (filterSel[k]) filterSel[k].addEventListener("change", onFilterChange);
  });
  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      filters = { category: "", author: "", century: "" };
      updateUrl(state.query || String(input.value || "").trim());
      if (state.query && state.all) renderFiltered(++runId);
      if (filterSel.category) filterSel.category.focus();
    });
  }

  var timer = null;
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    clearTimeout(timer);
    run(input.value);
  });
  input.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { run(input.value); }, 250);
  });
  moreBtn.addEventListener("click", function () {
    var id = runId;
    var before = state.shown;
    showMore(id).then(function () {
      var first = results.children[before];
      var link = first && first.querySelector("a");
      if (link) link.focus();
      if (moreWrap.hidden) {
        setStatus(status.textContent.replace(/ Showing.*$/, "") );
      }
    });
  });

  // Capture so this runs before the site-wide "/" shortcut, which otherwise
  // sends pages without the catalog search box to the library.
  document.addEventListener("keydown", function (e) {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    input.focus();
  }, true);

  readFiltersFromUrl();
  var initial = new URLSearchParams(window.location.search).get("q") || "";
  if (initial) input.value = initial;
  // Warm the index so the first query is quick.
  load().catch(function () {});
  if (initial) run(initial, false);

  window.addEventListener("popstate", function () {
    var q = new URLSearchParams(window.location.search).get("q") || "";
    input.value = q;
    readFiltersFromUrl();
    run(q, false);
  });
})();
