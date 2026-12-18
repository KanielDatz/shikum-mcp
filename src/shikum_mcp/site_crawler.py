"""Crawler for the public shikum.mod.gov.il site (no login, no personal data).

Reads the public sitemap, fetches each page (robots.txt allows all crawlers), and splits the
server-rendered <main> content into titled sections. Output is a gzipped JSONL corpus bundled
with the package (`data/site_corpus.jsonl.gz`) and indexed locally by `rights_db`.

    shikum-mcp-crawl-site                      # full crawl -> src/shikum_mcp/data/
    shikum-mcp-crawl-site --section rights     # only /rights/*
    shikum-mcp-crawl-site --skill-references shikum-assistant/references
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote, urljoin, urlparse

SITE = "https://shikum.mod.gov.il"
SITEMAP_URL = f"{SITE}/sitemap.xml"
USER_AGENT = "Mozilla/5.0 (compatible; shikum-mcp-public-indexer/0.2)"
DEFAULT_CORPUS_PATH = Path(__file__).parent / "data" / "site_corpus.jsonl.gz"

# Section slug -> Hebrew label used as the page category
SECTION_LABELS: dict[str, str] = {
    "rights": "זכויות לפי סוג פציעה ומצב",
    "medical": "טיפול רפואי",
    "rehabilitation": "שיקום ותעסוקה",
    "payments": "תגמולים וסיוע כלכלי",
    "housing": "דיור",
    "family": "משפחה וילדים",
    "transportation": "רכב ונסיעות",
    "study": "לימודים",
    "recognition": "הכרה בנכות",
    "groups": "קבוצות ופעילויות",
    "hotels": "בתי הבראה ומלונות",
    "calculators": "מחשבונים",
    "contactus": "יצירת קשר",
    "updates": "עדכונים",
    "about": "אודות",
    "operations": "מבצעים",
}
SKIP_SECTIONS = {"search"}

# UI chrome lines that carry no content
_NOISE_LINES = {
    "הקראה קולית",
    "הקראה קוליתשיתוף",
    "שיתוף",
    "שתפו",
    "מה בעמוד",
    "רמות נוספות",
    "אגף השיקום",
    "...",
    ".",
}

_HEADING_TAGS = {"h1", "h2", "h3", "h4"}
_BLOCK_TAGS = {"p", "li", "div", "section", "article", "br", "tr", "td", "th", "ul", "ol", "table"}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "form"}


@dataclass
class PageSection:
    heading: str
    text: str


@dataclass
class SitePage:
    url: str
    path: str
    section: str
    category: str
    title: str
    description: str
    breadcrumbs: list[str]
    sections: list[PageSection]
    links: list[dict[str, str]] = field(default_factory=list)
    lastmod: str = ""
    crawled_at: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @staticmethod
    def from_dict(d: dict) -> "SitePage":
        return SitePage(
            url=d["url"],
            path=d["path"],
            section=d["section"],
            category=d["category"],
            title=d["title"],
            description=d.get("description", ""),
            breadcrumbs=list(d.get("breadcrumbs", [])),
            sections=[PageSection(**s) for s in d.get("sections", [])],
            links=list(d.get("links", [])),
            lastmod=d.get("lastmod", ""),
            crawled_at=d.get("crawled_at", ""),
        )

    @property
    def full_text(self) -> str:
        return "\n\n".join(f"{s.heading}\n{s.text}".strip() for s in self.sections)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


class _MainContentParser(HTMLParser):
    """Collects headings, text blocks and links inside <main>."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.main_depth = 0
        self.skip_depth = 0
        self.heading_tag: str | None = None
        self.heading_buf: list[str] = []
        self.h1 = ""
        self.meta_description = ""
        self.title_tag = ""
        self._in_title = False
        self.blocks: list[tuple[str, str]] = []  # ("h", text) or ("t", text)
        self._buf: list[str] = []
        self._link_href: str | None = None
        self._link_buf: list[str] = []
        self.links: list[dict[str, str]] = []
        self.breadcrumbs: list[str] = []
        self._in_breadcrumb = 0

    # -- helpers
    def _flush_text(self) -> None:
        if self._buf:
            text = _clean("".join(self._buf))
            if text:
                self.blocks.append(("t", text))
            self._buf = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        if tag == "meta" and a.get("name") == "description":
            self.meta_description = _clean(a.get("content", ""))
        if tag == "main":
            self.main_depth += 1
            return
        if self.main_depth == 0:
            return
        if "breadcrumb" in (a.get("aria-label", "") + a.get("class", "")).lower():
            self._in_breadcrumb += 1
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in _HEADING_TAGS:
            self._flush_text()
            self.heading_tag = tag
            self.heading_buf = []
        elif tag in _BLOCK_TAGS and self.heading_tag is None:
            self._flush_text()
        if tag == "a" and a.get("href"):
            self._link_href = urljoin(self.base_url, a["href"])
            self._link_buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag == "main" and self.main_depth:
            self._flush_text()
            self.main_depth -= 1
            return
        if self.main_depth == 0:
            return
        if tag in _SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag == "a" and self._link_href is not None:
            text = _clean("".join(self._link_buf))
            if text:
                self.links.append({"text": text, "href": self._link_href})
                if self._in_breadcrumb:
                    self.breadcrumbs.append(text)
            self._link_href = None
        if tag == self.heading_tag:
            text = _clean("".join(self.heading_buf))
            if text:
                if tag == "h1" and not self.h1:
                    self.h1 = text
                self.blocks.append(("h", text))
            self.heading_tag = None
        elif tag in _BLOCK_TAGS and self.heading_tag is None:
            self._flush_text()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_tag += data
        if self.main_depth == 0 or self.skip_depth:
            return
        if self.heading_tag is not None:
            self.heading_buf.append(data)
        else:
            self._buf.append(data)
        if self._link_href is not None:
            self._link_buf.append(data)


def _section_of(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    return parts[0] if parts else ""


def parse_page(html: str, url: str, lastmod: str = "") -> SitePage:
    """Parse one public page into titled sections."""
    parser = _MainContentParser(url)
    parser.feed(html)
    parser.close()

    title = parser.h1 or _clean(parser.title_tag.split("|")[0])
    sections: list[PageSection] = []
    heading = title
    lines: list[str] = []
    seen_headings: set[str] = set()

    def push() -> None:
        body = "\n".join(lines).strip()
        if body:
            sections.append(PageSection(heading=heading, text=body))

    for kind, text in parser.blocks:
        if text in _NOISE_LINES:
            continue
        if kind == "h":
            if text == title and not lines:
                continue
            push()
            lines = []
            heading = text
            seen_headings.add(text)
        else:
            # Drop table-of-contents echoes of headings and duplicate consecutive lines
            if text in seen_headings and not lines:
                continue
            if lines and lines[-1] == text:
                continue
            lines.append(text)
    push()

    # Drop the leading table-of-contents block (only heading names, no prose)
    all_headings = {s.heading for s in sections}
    sections = [
        s
        for s in sections
        if not all(line in all_headings or line == title for line in s.text.splitlines())
    ]

    path = unquote(urlparse(url).path)
    sec = _section_of(path)
    internal_hosts = {"shikum.mod.gov.il"}
    useful_links: list[dict[str, str]] = []
    seen_links: set[str] = set()
    for link in parser.links:
        host = (urlparse(link["href"]).hostname or "").lower()
        if host in internal_hosts and not link["href"].lower().endswith(".pdf"):
            continue
        if link["href"] in seen_links:
            continue
        seen_links.add(link["href"])
        useful_links.append(link)

    return SitePage(
        url=url,
        path=path,
        section=sec,
        category=SECTION_LABELS.get(sec, "מידע כללי"),
        title=title,
        description=parser.meta_description,
        breadcrumbs=[b for b in parser.breadcrumbs if b and b != title],
        sections=sections,
        links=useful_links,
        lastmod=lastmod,
        crawled_at=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    )


def _fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "he"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def read_sitemap(xml: str) -> list[tuple[str, str]]:
    """Return (url, lastmod) pairs from a sitemap document."""
    out: list[tuple[str, str]] = []
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>(.*?)</loc>", block, re.S)
        mod = re.search(r"<lastmod>(.*?)</lastmod>", block, re.S)
        if loc:
            out.append((loc.group(1).strip(), mod.group(1).strip()[:10] if mod else ""))
    return out


def crawl(
    sections: Iterable[str] | None = None,
    delay: float = 0.4,
    limit: int | None = None,
    log=print,
    workers: int = 4,
) -> list[SitePage]:
    """Fetch sitemap pages with a small worker pool; each worker pauses `delay` between requests."""
    from concurrent.futures import ThreadPoolExecutor

    wanted = set(sections or [])
    targets: list[tuple[str, str]] = []
    seen: set[str] = set()
    for url, lastmod in read_sitemap(_fetch(SITEMAP_URL)):
        if not url.startswith(SITE + "/") or url in seen:
            continue
        seen.add(url)
        sec = _section_of(unquote(urlparse(url).path))
        if sec in SKIP_SECTIONS or (wanted and sec not in wanted):
            continue
        targets.append((url, lastmod))
    if limit is not None:
        targets = targets[:limit]

    def fetch_one(item: tuple[str, str]) -> SitePage | None:
        url, lastmod = item
        for attempt in range(3):
            try:
                page = parse_page(_fetch(url), url, lastmod)
                time.sleep(delay)
                return page
            except Exception as exc:  # keep crawling past a single bad page
                if attempt == 2:
                    log(f"skip {url}: {exc}")
                time.sleep(2 * (attempt + 1))
        return None

    pages: list[SitePage] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for i, page in enumerate(pool.map(fetch_one, targets), 1):
            if page is not None and page.sections:
                pages.append(page)
            if page is not None:
                log(f"[{i}/{len(targets)}] {page.title} ({len(page.sections)} sections)")
    return pages


def write_corpus(pages: list[SitePage], path: Path = DEFAULT_CORPUS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    unique: dict[str, SitePage] = {}
    for p in pages:
        unique.setdefault(p.url, p)  # the sitemap lists some URLs twice
    pages = sorted(unique.values(), key=lambda p: p.path)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for p in pages:
            fh.write(p.to_json() + "\n")


def load_corpus(path: Path = DEFAULT_CORPUS_PATH) -> list[SitePage]:
    if not path.exists():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return [SitePage.from_dict(json.loads(line)) for line in fh if line.strip()]


# ---------------- Skill reference generation ----------------

def page_to_markdown(page: SitePage) -> str:
    out = [f"# {page.title}", "", f"מקור: {page.url}  ", f"נאסף: {page.crawled_at}", ""]
    if page.description:
        out += [f"> {page.description}", ""]
    for s in page.sections:
        if s.heading and s.heading != page.title:
            out += [f"## {s.heading}", ""]
        out += [s.text, ""]
    if page.links:
        out += ["## קישורים חיצוניים בעמוד", ""]
        out += [f"- [{l['text']}]({l['href']})" for l in page.links]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def write_skill_references(pages: list[SitePage], ref_dir: Path) -> list[Path]:
    """Write a site index plus full-text guides for /rights pages into a skill's references/."""
    ref_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    by_cat: dict[str, list[SitePage]] = {}
    for p in pages:
        if p.section in {"updates", "hotels", "groups"}:
            continue  # long, fast-changing lists: searchable via the MCP, not inlined
        by_cat.setdefault(p.category, []).append(p)

    idx = [
        "# אינדקס אתר אגף השיקום (shikum.mod.gov.il)",
        "",
        f"נאסף אוטומטית מהאתר הפומבי. {len(pages)} עמודים במאגר המקומי של shikum-mcp.",
        "עדכונים, בתי הבראה וקבוצות זמינים בחיפוש `search_public_rights` ואינם מפורטים כאן.",
        "",
    ]
    for cat in sorted(by_cat):
        idx += [f"## {cat}", ""]
        for p in sorted(by_cat[cat], key=lambda x: x.path):
            desc = f" — {p.description}" if p.description else ""
            idx.append(f"- [{p.title}]({p.url}){desc}")
        idx.append("")
    index_path = ref_dir / "site-index.md"
    index_path.write_text("\n".join(idx), encoding="utf-8")
    written.append(index_path)

    rights_dir = ref_dir / "rights"
    rights_dir.mkdir(exist_ok=True)
    for p in pages:
        if p.section != "rights":
            continue
        slug = p.path.strip("/").replace("/", "__") or "rights"
        f = rights_dir / f"{slug}.md"
        f.write_text(page_to_markdown(p), encoding="utf-8")
        written.append(f)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shikum-mcp-crawl-site", description=__doc__)
    parser.add_argument("--section", action="append", default=[], help="Only crawl this top-level section.")
    parser.add_argument("--out", default=str(DEFAULT_CORPUS_PATH), help="Corpus output path (.jsonl.gz).")
    parser.add_argument("--delay", type=float, default=0.4, help="Seconds between requests.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--workers", type=int, default=4, help="Parallel requests (keep small).")
    parser.add_argument(
        "--skill-references",
        default="",
        help="Also write markdown references into this skill references/ directory.",
    )
    parser.add_argument(
        "--references-only",
        action="store_true",
        help="Do not crawl: regenerate skill references from the existing corpus.",
    )
    args = parser.parse_args(argv)

    out = Path(args.out)
    if args.references_only:
        pages = load_corpus(out)
    else:
        pages = crawl(args.section or None, delay=args.delay, limit=args.limit,
                      log=lambda m: print(m, file=sys.stderr, flush=True), workers=args.workers)
        if args.section:
            # Merge a partial crawl into the existing corpus
            keep = [p for p in load_corpus(out) if p.section not in set(args.section)]
            pages = keep + pages
        write_corpus(pages, out)
        print(f"Wrote {len(pages)} pages to {out}")
    if args.skill_references:
        files = write_skill_references(pages, Path(args.skill_references))
        print(f"Wrote {len(files)} reference files to {args.skill_references}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
