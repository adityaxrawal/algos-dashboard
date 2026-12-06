"""Markdown → HTML for the research documents (preregs, reports), safe by construction.

Everything is HTML-escaped first; only a fixed set of tags is produced from recognised markdown (headings, paragraphs,
lists, tables, fenced code, block quotes, bold, italic, inline code, http(s) links). Raw HTML in the source is shown as
text. Relative links are shown as plain text (the viewer does not follow files). No new dependency.
"""

from __future__ import annotations

import html
import re

_FENCE = re.compile(r"^```")
_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BUL = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUM = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"(?<![*\w])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![*\w])")


def inline(text: str) -> str:
    esc = html.escape(text, quote=True)
    codes: list[str] = []

    def stash(m: re.Match[str]) -> str:
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    esc = _CODE.sub(stash, esc)

    def link(m: re.Match[str]) -> str:
        label, url = m.group(1), html.unescape(m.group(2))
        if re.match(r"^https?://", url, re.IGNORECASE):
            return f'<a href="{html.escape(url, quote=True)}" rel="noopener noreferrer" target="_blank">{label}</a>'
        return label

    esc = _LINK.sub(link, esc)
    esc = _BOLD.sub(r"<strong>\1</strong>", esc)
    esc = _ITAL.sub(r"<em>\1</em>", esc)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], esc)


def _cells(line: str) -> list[str]:
    s = line.strip()
    s = s.removeprefix("|")
    s = s.removesuffix("|")
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def render(md: str) -> str:
    lines = md.splitlines()
    out: list[str] = []
    i, n = 0, len(lines)
    para: list[str] = []

    def flush() -> None:
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()

    while i < n:
        line = lines[i]
        if _FENCE.match(line):
            flush()
            i += 1
            buf = []
            while i < n and not _FENCE.match(lines[i]):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(buf) + chr(10))}</code></pre>")
            continue
        if not line.strip():
            flush()
            i += 1
            continue
        h = _HEAD.match(line)
        if h:
            flush()
            lvl = len(h.group(1))
            out.append(f"<h{lvl}>{inline(h.group(2))}</h{lvl}>")
            i += 1
            continue
        if line.lstrip().startswith("|") and i + 1 < n and _SEP.match(lines[i + 1].strip()):
            flush()
            head = _cells(line)
            i += 2
            body = []
            while i < n and lines[i].lstrip().startswith("|"):
                body.append(_cells(lines[i]))
                i += 1
            th = "".join(f"<th>{inline(c)}</th>" for c in head)
            tr = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in body)
            out.append(f"<table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table>")
            continue
        if _BUL.match(line) or _NUM.match(line):
            flush()
            ordered = bool(_NUM.match(line))
            pat = _NUM if ordered else _BUL
            items = []
            while i < n and (m := pat.match(lines[i])):
                items.append(m.group(1))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline(t)}</li>" for t in items) + f"</{tag}>")
            continue
        if line.startswith(">"):
            flush()
            buf = []
            while i < n and lines[i].startswith(">"):
                buf.append(lines[i].lstrip(">").strip())
                i += 1
            out.append(f"<blockquote>{inline(' '.join(buf))}</blockquote>")
            continue
        para.append(line.strip())
        i += 1
    flush()
    return "\n".join(out)
