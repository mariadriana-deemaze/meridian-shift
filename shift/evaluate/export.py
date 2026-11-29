"""Markdown to a styled PDF, through the browser that is already here."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from shift.ui import theme

CHROME = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
)
TIMEOUT = 120
PAGE = "A4"
MARGIN = "14mm"


def document(markdown: str, title: str) -> str:
    """One self-contained HTML page, styled from the design tokens."""
    from markdown_it import MarkdownIt

    rendered = MarkdownIt("commonmark").enable("table").enable("strikethrough").render(markdown)
    return (
        "<!doctype html>"
        f'<html lang="pt"><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{stylesheet()}</style></head>"
        f"<body><main>{rendered}</main></body></html>"
    )


def stylesheet() -> str:
    """The tokens, as print CSS."""
    tokens = theme.tokens()
    body = tokens["typography"]["body-sm"]
    mono = tokens["typography"]["label-md"]["fontFamily"]
    sans = body["fontFamily"]

    ink = theme.color("surface")
    quiet = theme.color("outline")
    rule = theme.color("neutral")

    return f"""
@page {{ size: {PAGE}; margin: {MARGIN}; }}
* {{ box-sizing: border-box; }}
body {{
  /* No background. `@page` has a margin, so a body colour paints a tinted
     rectangle inset in white with the text running near its edge. */
  margin: 0; color: {ink};
  font-family: "{sans}", system-ui, sans-serif;
  font-size: {body["fontSize"]}; line-height: {body["lineHeight"]};
}}
main {{ max-width: 100%; }}
h1, h2, h3 {{
  font-family: "{mono}", ui-monospace, monospace;
  color: {ink}; margin: 1.4em 0 0.5em; line-height: 1.25;
}}
h1 {{ font-size: {tokens["typography"]["headline-lg"]["fontSize"]}; margin-top: 0; }}
h2 {{
  font-size: {tokens["typography"]["headline-md"]["fontSize"]};
  border-bottom: 2px solid {theme.color("primary")};
  padding-bottom: 4px;
  /* A section that starts two lines from the bottom of a page reads as a
     caption on the table above it. */
  break-before: auto; break-after: avoid;
}}
/* One rule per case. Twelve runs of prose with nothing between them read as a
   single block, and the eye needs the boundary more than the heading gives it.
   Not on the first of a section: there the `h2` underline is the boundary. */
h3 {{
  font-size: 15px; color: {theme.color("tertiary")}; break-after: avoid;
  /* `outline` and not `on-surface-variant`: the palette is a dark theme and
     this page is printed on white, so the pale one disappears into the paper. */
  border-top: 1px solid {theme.color("outline")}99;
  padding-top: 1.1em; margin-top: 1.8em;
}}
h2 + h3, p + h3:first-of-type {{ border-top: none; padding-top: 0; margin-top: 1.4em; }}
p {{ margin: 0.5em 0; }}
code {{
  font-family: "{mono}", ui-monospace, monospace;
  font-size: 0.92em; background: {theme.color("on-surface-variant")}33;
  padding: 1px 4px; border-radius: {tokens["rounded"]["sm"]};
}}
table {{
  width: 100%; border-collapse: collapse; margin: 0.6em 0 1.2em;
  font-size: 11px;
  /* Tables are the write-up. One split across a page break loses its header,
     and a header-less table of verdicts is unreadable. */
  break-inside: auto;
}}
thead {{ display: table-header-group; }}
tr {{ break-inside: avoid; }}
th, td {{
  border: 1px solid {rule}66; padding: 4px 7px;
  text-align: left; vertical-align: top; word-break: break-word;
}}
th {{
  font-family: "{mono}", ui-monospace, monospace;
  font-size: 10px; letter-spacing: {mono and "0.04em"};
  text-transform: uppercase; color: {quiet};
  background: {theme.color("on-surface-variant")}22;
}}
blockquote {{
  margin: 0.8em 0; padding: 0.4em 0.9em;
  border-left: 3px solid {theme.color("secondary")}; color: {quiet};
}}
em {{ color: {quiet}; }}
strong {{ color: {ink}; }}
ul {{ margin: 0.4em 0; padding-left: 1.2em; }}
""".strip()


def write_pdf(html: str, destination: Path, keep_html: bool = True) -> Path:
    """Print the page with headless Chrome. The HTML is kept beside it."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Absolute, because Chrome does not resolve a relative `--print-to-pdf`
    # against our working directory and writes nothing.
    destination = destination.resolve()
    page = destination.with_suffix(".html")
    page.write_text(html, encoding="utf-8")

    browser = chrome()
    if browser is None:
        raise SystemExit(
            "No Chrome or Chromium found. The HTML is written at "
            f"{page}; open it and print to PDF by hand, or set one on PATH."
        )
    done = subprocess.run(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={destination}",
            page.resolve().as_uri(),
        ],
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        check=False,
    )
    if not destination.is_file():
        raise SystemExit(f"Chrome wrote no PDF: {done.stderr.strip()[:400]}")
    if not keep_html:
        page.unlink(missing_ok=True)
    return destination


def chrome() -> str | None:
    """The browser, from PATH or from where it installs."""
    for name in ("chrome", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return next((one for one in CHROME if Path(one).is_file()), None)


def main(argv: list[str] | None = None) -> int:
    arguments = argv if argv is not None else sys.argv[1:]
    if len(arguments) != 2:
        print(
            "usage: python -m shift.evaluate.export <markdown|-> <out.pdf>",
            file=sys.stderr,
        )
        return 2

    source, destination = arguments
    if source == "-" and sys.stdin.isatty():
        # Nothing is piped in, so `read()` would block on a terminal that
        # never sends EOF, silently and for as long as anyone waits.
        print(
            "refusing to read stdin: nothing is piped in. Either pipe the "
            "write-up:\n"
            "  python -m shift.evaluate.report runs/<dir> | "
            "python -m shift.evaluate.export - docs/evaluation.pdf\n"
            "or give it a file:\n"
            "  python -m shift.evaluate.export docs/evaluation.md docs/evaluation.pdf",
            file=sys.stderr,
        )
        return 2

    markdown = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    out = Path(destination)
    # Said before Chrome is invoked, so a slow print is a step you can see
    # rather than a command that has stopped talking to you.
    print(f"rendering {len(markdown.splitlines())} lines -> {out}", file=sys.stderr)
    written = write_pdf(document(markdown, out.stem), out)
    print(f"wrote {written} ({written.stat().st_size // 1024} KB)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
