"""Title and technology helpers shared by the board adapters."""

from __future__ import annotations

import html
import re

from app.pipeline.skills import detect
from app.services.ai_pipeline import is_technical_job

__all__ = ["is_technical_job", "detect_technologies", "html_to_text"]

_TAGS = re.compile(r"<[^>]+>")
_HEADING = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]\s*>", re.I | re.S)
# A paragraph that is only bold text ("<p><strong>Requirements</strong></p>") is a heading too.
_BOLD_PARAGRAPH = re.compile(r"<(p|div)\b[^>]*>\s*<(strong|b)\b[^>]*>(.{1,80}?)</(strong|b)>\s*(:)?\s*</(p|div)\s*>", re.I | re.S)
_ITEM = re.compile(r"<li\b[^>]*>", re.I)
_PARAGRAPH = re.compile(r"</?(p|div|ul|ol|section|article|table|tr|blockquote)\b[^>]*>", re.I)
_LINE_BREAK = re.compile(r"<br\s*/?>|</li\s*>", re.I)
_SPACE = re.compile(r"[ \t\r\f\v\u00a0]+")
_MANY_BLANKS = re.compile(r"\n\s*\n\s*\n+")


def html_to_text(value: object) -> str:
    """Readable plain text from a posting body, keeping its structure.

    Headings become "## Heading" lines, list items "• item" lines, and paragraphs are separated by a
    blank line. Greenhouse sends the body HTML-escaped, so it is unescaped first.
    """
    text = html.unescape(str(value or ""))
    if "<" not in text:
        return _tidy(text)
    text = _HEADING.sub(lambda m: f"\n\n## {_TAGS.sub(' ', m.group(1)).strip()}\n", text)
    text = _BOLD_PARAGRAPH.sub(lambda m: f"\n\n## {_TAGS.sub(' ', m.group(3)).strip()}\n", text)
    text = _ITEM.sub("\n• ", text)
    text = _LINE_BREAK.sub("\n", text)
    text = _PARAGRAPH.sub("\n\n", text)
    text = _TAGS.sub("", text)  # what is left is inline (b, a, span ...), which does not split words
    return _tidy(html.unescape(text))


def _tidy(text: str) -> str:
    lines = [_SPACE.sub(" ", line).strip() for line in text.replace("\r\n", "\n").split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"(?m)^(##\s*|•\s*)$", "", text)  # empty headings or bullets
    text = _MANY_BLANKS.sub("\n\n", text)
    text = re.sub(r"(?m)^(• .*)\n\n(?=• )", r"\1\n", text)  # keep a list's items together
    text = re.sub(r"(?m)^(• .*)\n\n(?=• )", r"\1\n", text)
    return text.strip()


def detect_technologies(title: str, description: str = "", limit: int = 12) -> list[str]:
    """Technology names in a posting, most important first (weighted by section, see app.pipeline.skills)."""
    return detect(title, description, limit)
