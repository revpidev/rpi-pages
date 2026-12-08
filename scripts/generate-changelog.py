#!/usr/bin/env python3
"""Generate the revpi.dev changelog pages.

Three page kinds, all assembled from `scripts/changelog-template.html`:

- `changelog.html` — `/changelog`, the main page: the stable releases only,
  newest first. The three newest stable versions are expanded; every older
  one is folded in a `<details>` element (click the heading to open). Each
  version heading links to that version's own page.
- `versions/index.html` — `/versions/`, the complete version history: every
  release candidate (RC) and every stable release, newest first, each row
  opening that version's page.
- `versions/v<version>.html` — `/versions/v<version>`, one page per version:
  the bilingual section fragment when one exists (the hand-written summary the
  site carried at the time), then the complete English notes rendered from
  the source repository's `changes/v<version>.md`.

Inputs (the rpi source repository defaults to the sibling `../rpi`;
override with `--rpi-repo`):

- `changes/v<version>.md` — the version list (every file is a version) and the
  complete notes of that version (the changelog single source of truth).
- `scripts/changelog-sections/v<version>.html` — optional bilingual summaries written
  for the site (the `<h2>` carries `version-tag` plus `l-zh`/`l-en` titles).
  The fragments live under `scripts/` (not deployed: `.assetsignore` and the
  `/scripts/*` route-level 404); only the generated pages are. A new release adds a fragment (optional) and re-runs this script.

Usage:

    python3 scripts/generate-changelog.py            # regenerate the pages
    python3 scripts/generate-changelog.py --check   # exit 1 if a committed page differs

The markdown renderer covers the subset the `changes/*.md` files use (ATX
headings, single-line paragraphs, bullet lists with one nesting level, pipe
tables, blockquotes, inline code, bold, italic, links); it escapes every
other character, so no source file can inject markup into the site.
"""
import argparse
import html
import pathlib
import re
import sys

SITE = pathlib.Path(__file__).resolve().parent.parent  # rpi-pages repository root
DEFAULT_RPI_REPO = SITE.parent / "rpi"  # sibling rpi source repository
TEMPLATE = SITE / "scripts" / "changelog-template.html"
SECTIONS = SITE / "scripts" / "changelog-sections"
EXPANDED_STABLE = 3  # newest stable versions left open on the main page


# --------------------------------------------------------------------------
# Versions
# --------------------------------------------------------------------------

def parse_version(version: str):
    """`0.1.10-rc.6` -> (0, 1, 10, 0, 6); `0.1.10` -> (0, 1, 10, 1, 0).

    Sorts newest first when descending: a stable release orders after all of
    its own candidates, and rc.N after rc.M for N > M.
    """
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?", version)
    if not match:
        raise SystemExit(f"unparsable version {version!r}")
    major, minor, patch, rc = match.groups()
    return int(major), int(minor), int(patch), 0 if rc else 1, int(rc or 0)


def is_rc(version: str) -> bool:
    return "-rc." in version


def load_versions(rpi_repo: pathlib.Path) -> list[dict]:
    changes = rpi_repo / "changes"
    if not changes.is_dir():
        raise SystemExit(f"changes directory not found: {changes}")
    versions = []
    for path in sorted(changes.glob("v*.md")):
        version = path.stem[1:]
        parse_version(version)
        text = path.read_text(encoding="utf-8")
        head = re.match(r"# v([\w.\-]+) \((\d{4}-\d{2}-\d{2})\)", text)
        if not head or head.group(1) != version:
            raise SystemExit(f"{path.name}: first line must be '# v{version} (<date>)'")
        fragment = SECTIONS / f"v{version}.html"
        versions.append({
            "version": version,
            "rc": is_rc(version),
            "date": head.group(2),
            "markdown": text[head.end():],
            "fragment": fragment.read_text(encoding="utf-8") if fragment.is_file() else None,
            "source": f"changes/{path.name}",
        })
    versions.sort(key=lambda item: parse_version(item["version"]), reverse=True)
    return versions


def split_fragment(fragment: str) -> tuple[str, str, str, str]:
    """(heading line, rest, zh title, en title) of a section fragment."""
    lines = fragment.split("\n")
    heading = next((line for line in lines if "<h2>" in line), None)
    if heading is None:
        raise SystemExit("fragment without an <h2> heading")
    rest = "\n".join(lines[lines.index(heading) + 1:]).strip("\n")
    zh = re.search(r'<span class="l-zh">(.*?)</span>', heading)
    en = re.search(r'<span class="l-en">(.*?)</span>', heading)
    return heading, rest, zh.group(1) if zh else "", en.group(1) if en else ""


def first_sentence(markdown: str, limit: int = 220) -> str:
    """The first sentence of the first paragraph (for versions without a fragment)."""
    for paragraph in markdown.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph or paragraph.startswith(("#", "-", "|", ">")):
            continue
        plain = re.sub(r"[*`]", "", paragraph)
        cut = re.split(r"(?<=\.)\s", plain, maxsplit=1)[0]
        if len(cut) > limit:
            cut = cut[:limit].rstrip() + "…"
        return cut
    return ""


# --------------------------------------------------------------------------
# Markdown (the subset used by changes/*.md)
# --------------------------------------------------------------------------

_CODE_TOKEN = "\x00{}\x00"


def _inline(text: str) -> str:
    """Inline markdown -> HTML: code spans, links, bold, italic; everything else escaped."""
    codes: list[str] = []

    def keep(match: re.Match) -> str:
        codes.append(f"<code>{html.escape(match.group(1) or match.group(2))}</code>")
        return _CODE_TOKEN.format(len(codes) - 1)

    # Code spans first, so no later rule can touch their content.
    text = re.sub(r"``([^`]*)``|`([^`]*)`", keep, text)
    text = html.escape(text)
    text = re.sub(
        r"\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^)\s]+)\)",
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>',
        text,
    )
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*\\])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", text)
    for index, code in enumerate(codes):
        text = text.replace(_CODE_TOKEN.format(index), code)
    return text


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _alignment(cells: list[str]) -> list[str]:
    aligns = []
    for cell in cells:
        if cell.startswith(":") and cell.endswith(":"):
            aligns.append("center")
        elif cell.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("")
    return aligns


def markdown_to_html(markdown: str, heading_shift: int = 1) -> str:
    """Render the markdown subset into HTML. The h1 is dropped (the page has its
    own heading); every other heading level is shifted by `heading_shift`."""
    out: list[str] = []
    list_stack: list[int] = []  # open list levels
    table: list[list[str]] | None = None
    quote: list[str] = []
    paragraph: list[str] = []
    in_code_fence = False

    def close_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_quote() -> None:
        if quote:
            out.append(f"<blockquote>{_inline(' '.join(quote))}</blockquote>")
            quote.clear()

    def close_list() -> None:
        # Every open level ends with its open <li>, then the </ul>; an outer
        # <li> that contains a closed nested list stays open for its own end.
        while list_stack:
            out.append("</li>")
            out.append("</ul>")
            list_stack.pop()

    def close_table() -> None:
        nonlocal table
        if table is None:
            return
        has_header = len(table) > 1 and all(
            re.fullmatch(r":?-+:?", cell) for cell in table[1][0]
        )
        aligns = _alignment(table[1][0]) if has_header else []
        rows = ([table[0]] + table[2:]) if has_header else list(table)
        rendered = ["<table>"]
        for number, (cells,) in enumerate(rows):
            tag = "th" if has_header and number == 0 else "td"
            attrs = []
            rendered.append("<tr>")
            for index, cell in enumerate(cells):
                style = f' style="text-align: {aligns[index]}"' if index < len(aligns) and aligns[index] else ""
                rendered.append(f"<{tag}{style}>{_inline(cell)}</{tag}>")
            rendered.append("</tr>")
        rendered.append("</table>")
        out.extend(rendered)
        table = None

    for line in markdown.split("\n"):
        if line.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence:
            out.append(f"<pre><code>{html.escape(line)}</code></pre>")
            continue

        heading = re.match(r"^(#{1,6}) (.*)$", line)
        if heading:
            close_paragraph(); close_quote(); close_list(); close_table()
            level = min(6, len(heading.group(1)) + heading_shift)
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue
        if not line.strip():
            close_paragraph(); close_quote(); close_list(); close_table()
            continue
        if line.startswith("|"):
            close_paragraph(); close_quote(); close_list()
            if table is None:
                table = []
            table.append((_split_row(line),))
            continue
        close_table()
        if line.startswith("> "):
            close_paragraph(); close_list()
            quote.append(line[2:].strip())
            continue
        close_quote()
        item = re.match(r"^(\s*)- (.*)$", line)
        if item:
            close_paragraph()
            level = 2 if len(item.group(1)) >= 2 else 1
            while list_stack and list_stack[-1] > level:
                out.append("</li>")
                out.append("</ul>")
                list_stack.pop()
            if not list_stack:
                out.append("<ul>")
                out.append("<li>")
                list_stack.append(level)
            elif list_stack[-1] < level:
                out.append("<ul>")
                out.append("<li>")
                list_stack.append(level)
            else:
                out.append("</li>")
                out.append("<li>")
            out.append(_inline(item.group(2)))
            continue
        # Plain text: a lazy continuation of the current list item or a paragraph line.
        if list_stack:
            out.append(" " + _inline(line.strip()))
            continue
        paragraph.append(line.strip())

    close_paragraph(); close_quote(); close_list(); close_table()
    return "\n".join(out)


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------

def render_template(body: str, title_zh: str, title_en: str, description: str, active: str) -> str:
    template = TEMPLATE.read_text(encoding="utf-8")
    page = template.replace("{{TITLE}}", html.escape(title_zh))
    page = page.replace("{{DESCRIPTION}}", html.escape(description))
    page = page.replace("{{TITLE_ZH}}", html.escape(title_zh))
    page = page.replace("{{TITLE_EN}}", html.escape(title_en))
    page = page.replace("{{ACTIVE_CHANGELOG}}", ' class="active"' if active == "changelog" else "")
    page = page.replace("{{ACTIVE_VERSIONS}}", ' class="active"' if active == "versions" else "")
    page = page.replace("{{BODY}}", body)
    leftovers = re.findall(r"\{\{[A-Z_]+\}\}", page)
    if leftovers:
        raise SystemExit(f"template placeholders left in the page: {sorted(set(leftovers))}")
    return page


def version_page_path(version: str) -> str:
    return f"/versions/v{version}"


def build_main(versions: list[dict]) -> str:
    stable = [item for item in versions if not item["rc"]]
    parts = [
        '      <h1><span class="l-zh">更新记录</span><span class="l-en">Changelog</span></h1>',
        '      <p class="sub">',
        '        <span class="l-zh">每个正式版本的变更记录,与源码仓库 <code>changes/</code> 目录同源;程序内的新版本提示也链接到本页。最近三个版本展开显示,更早的版本折叠(点击标题展开);每个版本可点进单独页面查看完整说明。全部候选版(RC)与正式版的完整历史见 <a href="/versions/">完整版本历史</a>。</span>',
        '        <span class="l-en">What changed in each stable release, mirroring the <code>changes/</code> directory of the source repository. The in-app update notice links here too. The three newest versions are expanded and older ones are folded (click a heading to open); each version links to its own page with the complete notes. Every release candidate (RC) and stable release is listed in the <a href="/versions/">full version history</a>.</span>',
        '      </p>',
    ]
    for index, item in enumerate(stable):
        if item["fragment"] is None:
            raise SystemExit(f"stable version {item['version']} has no section fragment under {SECTIONS}")
        heading, rest, _, _ = split_fragment(item["fragment"])
        links = (
            f'      <p class="section-links"><a href="{version_page_path(item["version"])}">'
            '<span class="l-zh">本版本单独页面与完整说明 →</span>'
            '<span class="l-en">This version\'s page and complete notes →</span></a></p>'
        )
        section = "\n".join([f"      {heading.strip()}", rest, links])
        if index < EXPANDED_STABLE:
            parts.append(section)
        else:
            parts.append(f'      <details class="changelog-older">\n      <summary>{heading.strip()}</summary>\n{rest}\n{links}\n      </details>')
    folded = [item["version"] for item in stable[EXPANDED_STABLE:]]
    if folded:
        parts.append(
            '      <p class="fold-note"><span class="l-zh">更早的版本('
            + ", ".join(folded)
            + ')已折叠,点击标题展开;候选版(RC)与全部版本见 <a href="/versions/">完整版本历史</a>。</span>'
            '<span class="l-en">Older releases ('
            + ", ".join(folded)
            + ') are folded — click a heading to open; release candidates and every version are in the <a href="/versions/">full version history</a>.</span></p>'
        )
    return "\n".join(parts) + "\n"


def build_history(versions: list[dict]) -> str:
    rows = []
    for item in versions:
        version = item["version"]
        tag_class = "rc" if item["rc"] else ""
        if item["fragment"]:
            _, _, zh, en = split_fragment(item["fragment"])
            summary = f'<span class="l-zh">{zh}</span><span class="l-en">{en}</span>'
        else:
            sentence = html.escape(first_sentence(item["markdown"]))
            summary = (
                f'<span class="l-en">{sentence}</span>'
                f'<span class="l-zh"><em>(此版本没有中文摘要;英文摘要:) </em>{sentence}</span>'
            )
        rows.append(
            f'        <tr class="{"rc" if item["rc"] else "stable"}">'
            f'<td class="version"><a href="{version_page_path(version)}"><span class="version-tag {tag_class}">{version}</span></a></td>'
            f'<td class="date">{item["date"]}</td>'
            f'<td class="summary"><a href="{version_page_path(version)}">{summary}</a></td>'
            '</tr>'
        )
    head = [
        '      <h1><span class="l-zh">完整版本历史</span><span class="l-en">Full version history</span></h1>',
        '      <p class="sub">',
        '        <span class="l-zh">源码仓库 <code>changes/</code> 目录中的每一个版本:正式版与候选版(RC),按时间倒序;点击版本进入该版本的 changelog(有双语小节的显示在页首,之后是 <code>changes/v&lt;version&gt;.md</code> 的完整英文说明)。正式版的变更记录见 <a href="/changelog">更新记录</a>。</span>',
        '        <span class="l-en">Every version in the source repository\'s <code>changes/</code> directory — stable releases and release candidates (RC), newest first; click a version for its own changelog (the bilingual section where one was written, then the complete English notes from <code>changes/v&lt;version&gt;.md</code>). Stable releases only are on the <a href="/changelog">changelog</a> page.</span>',
        '      </p>',
        '      <table class="versions">',
        '        <thead><tr><th><span class="l-zh">版本</span><span class="l-en">Version</span></th><th class="date"><span class="l-zh">日期</span><span class="l-en">Date</span></th><th><span class="l-zh">摘要</span><span class="l-en">Summary</span></th></tr></thead>',
        '        <tbody>',
    ]
    tail = ['        </tbody>', '      </table>']
    return "\n".join(head + rows + tail) + "\n"


def build_version_page(item: dict) -> str:
    version = item["version"]
    kind_zh, kind_en = ("候选版", "release candidate") if item["rc"] else ("正式版", "stable release")
    crumbs = (
        '      <p class="crumbs"><a href="/versions/"><span class="l-zh">← 完整版本历史</span><span class="l-en">← Full version history</span></a>'
        ' · <a href="/changelog"><span class="l-zh">更新记录</span><span class="l-en">Changelog</span></a></p>'
    )
    parts = [crumbs]
    if item["fragment"]:
        heading, rest, zh, en = split_fragment(item["fragment"])
        title = re.sub(r"^(\s*)<h2>", r"\1<h1>", heading.strip(), count=1).replace("</h2>", "</h1>")
        parts.append(f"      {title}")
        parts.append(rest)
    else:
        parts.append(
            f'      <h1><span class="version-tag {"rc" if item["rc"] else ""}">{version}</span>'
            f'<span class="l-zh">{kind_zh} · {item["date"]}</span><span class="l-en">{kind_en} · {item["date"]}</span></h1>'
        )
        parts.append(
            '      <p class="sub"><span class="l-zh">这个版本没有为站点编写双语摘要;以下是源码仓库中的完整说明。</span>'
            '<span class="l-en">No bilingual summary was written for this version on the site; the complete notes from the source repository follow.</span></p>'
        )
    parts.append(
        '      <h2><span class="l-zh">完整说明</span><span class="l-en">Complete notes</span>'
        f' <span class="muted">— <code>{item["source"]}</code></span></h2>'
    )
    parts.append(
        '      <p class="src-note">'
        f'<span class="l-zh">以下为源码仓库 <code>{item["source"]}</code>(tag <code>v{version}</code>)的全文,英文,是该版本 GitHub Release 正文的来源;在 <a href="https://github.com/revpidev/rpi/blob/v{version}/{item["source"]}">GitHub 上查看原文</a>。</span>'
        f'<span class="l-en">The full text of <code>{item["source"]}</code> at tag <code>v{version}</code> — the source of that version\'s GitHub Release notes; <a href="https://github.com/revpidev/rpi/blob/v{version}/{item["source"]}">read it on GitHub</a>.</span>'
        '</p>'
    )
    parts.append(f'      <div class="md">\n{markdown_to_html(item["markdown"])}\n      </div>')
    return "\n".join(parts) + "\n"


def generate(rpi_repo: pathlib.Path) -> dict[str, str]:
    versions = load_versions(rpi_repo)
    pages = {
        "changelog.html": render_template(
            build_main(versions), "更新记录 — Rpi 文档", "Changelog — Rpi Docs",
            "Rpi 更新日志:每个正式版本的变更记录(最近三个版本展开,更早的折叠)。", "changelog",
        ),
        "versions/index.html": render_template(
            build_history(versions), "完整版本历史 — Rpi 文档", "Version history — Rpi Docs",
            "Rpi 的全部版本:候选版(RC)与正式版,按时间倒序,每个版本可进入单独的 changelog。", "versions",
        ),
    }
    for item in versions:
        pages[f"versions/v{item['version']}.html"] = render_template(
            build_version_page(item),
            f"v{item['version']} — 更新记录 — Rpi 文档",
            f"v{item['version']} — Changelog — Rpi Docs",
            f"Rpi v{item['version']} 的变更记录({item['date']})。", "versions",
        )
    return pages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rpi-repo", default=str(DEFAULT_RPI_REPO), help="path to the rpi source repository (default: ../rpi)")
    parser.add_argument("--check", action="store_true", help="compare the committed pages with a fresh generation; exit 1 on any difference")
    args = parser.parse_args()
    rpi_repo = pathlib.Path(args.rpi_repo).resolve()
    if not (rpi_repo / "Cargo.toml").is_file():
        raise SystemExit(f"rpi source repository not found at {rpi_repo}")
    pages = generate(rpi_repo)
    differences = []
    for relative, content in pages.items():
        path = SITE / relative
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                differences.append(relative)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    stale = sorted(
        str(path.relative_to(SITE))
        for path in (SITE / "versions").glob("*.html")
        if path.relative_to(SITE).as_posix() not in pages
    ) if (SITE / "versions").is_dir() else []
    if args.check:
        if differences:
            print("pages differ from a fresh generation:", file=sys.stderr)
            for name in differences:
                print(f"  {name}", file=sys.stderr)
            return 1
        if stale:
            print("pages without a changes/ source:", file=sys.stderr)
            for name in stale:
                print(f"  {name}", file=sys.stderr)
            return 1
        print(f"ok: {len(pages)} changelog pages match the sources")
        return 0
    for name in stale:
        (SITE / name).unlink()
        print(f"removed {name} (no changes/ source)")
    print(f"changelog pages: {len(pages)} written ({len(pages) - 2} versions) under {SITE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
