"""Characterization of research/mdhtml.render (python-doctor refactor safety net): pins today's exact HTML for a corpus
that hits every block type and edge case, plus seeded random documents made of markdown line fragments."""

from __future__ import annotations

import hashlib
import random

from algo_dashboard.research.mdhtml import render

CORPUS = """# Title ##
plain para line one
line two with **bold**, *ital*, `co<de>` and <b>raw</b>
[ext](https://example.com/a?b=1&c=2) [rel](notes/x.md) [js](javascript:alert(1))

```
fenced <code> & stuff
```
## H2
- a
- b
1. one
2) two
* star
> quote one
> quote two
| h1 | h2 \\| esc |
|---|:--:|
| c1 | c2 |
|c3|
| lone pipe row
not a table
###### six #
####### seven
```
unterminated fence
"""

FRAGMENTS = [
    "", "   ", "# h", "### h *i* ###", "text **b** `c`", "- item", "+ item", "3. num", "4) num", "> q", ">", "```",
    "| a | b |", "|---|---|", "| :-- | --: |", "|x|", "[l](https://x.y)", "[l](./r)", "*a* **b**", "plain",
    "  - indented", "#nospace", "| a", "---", "<script>x</script>", "&amp; &lt;",
]


def _random_docs(n: int = 400, seed: int = 20261210) -> list[str]:
    rng = random.Random(seed)  # nosec B311 - seeded test data, not security
    return ["\n".join(rng.choice(FRAGMENTS) for _ in range(rng.randint(0, 25))) for _ in range(n)]


EXPECTED_CORPUS = (
    "<h1>Title</h1>\n"
    "<p>plain para line one line two with <strong>bold</strong>, <em>ital</em>, <code>co&lt;de&gt;</code> and "
    "&lt;b&gt;raw&lt;/b&gt; <a href=\"https://example.com/a?b=1&amp;c=2\" rel=\"noopener noreferrer\" "
    "target=\"_blank\">ext</a> rel js)</p>\n"  # the javascript: link regex stops at the first ")"
    "<pre><code>fenced &lt;code&gt; &amp; stuff\n</code></pre>\n"
    "<h2>H2</h2>\n"
    "<ul><li>a</li><li>b</li></ul>\n"
    "<ol><li>one</li><li>two</li></ol>\n"
    "<ul><li>star</li></ul>\n"
    "<blockquote>quote one quote two</blockquote>\n"
    "<table><thead><tr><th>h1</th><th>h2 \\| esc</th></tr></thead><tbody><tr><td>c1</td><td>c2</td></tr>"
    "<tr><td>c3</td></tr><tr><td>lone pipe row</td></tr></tbody></table>\n"
    "<p>not a table</p>\n"
    "<h6>six</h6>\n"
    "<p>####### seven</p>\n"
    "<pre><code>unterminated fence\n</code></pre>"
)
EXPECTED_RANDOM_SHA256 = "1a1150eb87a3f8d0aa94dec633889692983210fc2dfaf424b5a8b0603f5cd1e6"


def test_corpus_renders_exactly_as_before():
    assert render(CORPUS) == EXPECTED_CORPUS


def test_empty_input():
    assert render("") == ""


def test_random_documents_render_exactly_as_before():
    digest = hashlib.sha256("\x1e".join(render(d) for d in _random_docs()).encode()).hexdigest()
    assert digest == EXPECTED_RANDOM_SHA256
