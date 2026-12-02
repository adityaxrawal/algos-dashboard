"""Render an outbox alert as a clean HTML email (inline styles only — mail clients strip <style>) with a plain-text twin.

Alert bodies are `Key: value` lines (see `errors.report_critical_error`); a `Details:` value that is JSON is pretty-printed.
Everything is HTML-escaped: alert text can contain upstream error strings.
"""

from __future__ import annotations

import json
from html import escape

_TONES = {
    "critical": ("#b42318", "#fef3f2", "CRITICAL"),
    "error": ("#b54708", "#fffaeb", "ERROR"),
    "warning": ("#b54708", "#fffaeb", "WARNING"),
    "info": ("#175cd3", "#eff8ff", "INFO"),
}
_MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
_SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def _parse(body: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Split into (key, value) pairs for `Key: value` lines and leftover free-text lines."""
    pairs: list[tuple[str, str]] = []
    free: list[str] = []
    for line in body.splitlines():
        key, sep, val = line.partition(":")
        if sep and key.strip() and len(key) <= 24 and " " not in key.strip() and val.strip():
            pairs.append((key.strip(), val.strip()))
        elif line.strip():
            free.append(line.strip())
    return pairs, free


def _pretty(val: str) -> str:
    try:
        parsed = json.loads(val)
    except ValueError:
        return val
    return json.dumps(parsed, indent=2, default=str) if isinstance(parsed, (dict, list)) and parsed else ("—" if parsed in ({}, []) else val)


def render_alert(severity: str, subject: str, body: str) -> tuple[str, str]:
    sev = str(severity).lower()
    fg, bg, label = _TONES.get(sev, _TONES["info"])
    pairs, free = _parse(body)

    rows = []
    for key, val in pairs:
        shown = _pretty(val)
        multiline = "\n" in shown
        cell = (
            f'<pre style="margin:0;font:12px/1.5 {_MONO};white-space:pre-wrap;word-break:break-word;color:#1d2939">{escape(shown)}</pre>'
            if multiline
            else f'<span style="font:13px/1.5 {_MONO};word-break:break-word;color:#1d2939">{escape(shown)}</span>'
        )
        rows.append(
            f'<tr><td style="padding:8px 12px 8px 0;vertical-align:top;white-space:nowrap;font:600 11px/1.6 {_SANS};'
            f'letter-spacing:.06em;text-transform:uppercase;color:#667085">{escape(key)}</td><td style="padding:8px 0;vertical-align:top">{cell}</td></tr>'
        )
    for line in free:
        rows.append(f'<tr><td colspan="2" style="padding:6px 0;font:14px/1.6 {_SANS};color:#344054">{escape(line)}</td></tr>')

    html = f"""<!doctype html><html><body style="margin:0;padding:24px;background:#f2f4f7">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e4e7ec;border-radius:10px;overflow:hidden">
<tr><td style="height:4px;background:{fg};font-size:0;line-height:0">&nbsp;</td></tr>
<tr><td style="padding:20px 24px 4px">
<span style="display:inline-block;padding:3px 10px;border-radius:999px;background:{bg};color:{fg};font:700 11px/1.6 {_SANS};letter-spacing:.08em">{label}</span>
<span style="margin-left:8px;font:600 11px/1.6 {_SANS};letter-spacing:.08em;color:#98a2b3">ALGO DASHBOARD</span>
<h1 style="margin:10px 0 0;font:600 18px/1.35 {_SANS};color:#101828">{escape(subject)}</h1></td></tr>
<tr><td style="padding:8px 24px 20px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-top:1px solid #eaecf0;margin-top:12px">{''.join(rows)}</table></td></tr>
<tr><td style="padding:12px 24px;background:#f9fafb;border-top:1px solid #eaecf0;font:11px/1.5 {_SANS};color:#98a2b3">Sent by your algo-dashboard alert outbox. Times are UTC unless stated.</td></tr>
</table></body></html>"""

    plain_lines = [f"[{label}] {subject}", ""]
    plain_lines += [f"{k}: {_pretty(v)}" if "\n" not in _pretty(v) else f"{k}:\n{_pretty(v)}" for k, v in pairs]
    plain_lines += free
    return "\n".join(plain_lines).rstrip() + "\n", html
