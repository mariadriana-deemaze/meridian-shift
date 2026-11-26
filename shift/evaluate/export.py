"""Markdown to a styled PDF, through the browser that is already here.

    uv run python -m shift.evaluate.report runs/<dir> > docs/evaluation.md
    uv run python -m shift.evaluate.export docs/evaluation.md docs/evaluation.pdf

All three artifacts share a stem, so the markdown, the intermediate HTML and
the PDF sort together and it is obvious which page produced which document.
`docs/**` is ignored, so the first two stay local; the PDF is un-ignored by the
commit that ships it.

Two submitted artifacts come out of this — the evaluation write-up and the
Proposta — and both have to look like the running system rather than like a
different project. So every colour, size and family is read from `DESIGN.md`'s
front matter through `shift.ui.theme`, the same parse the UI uses. Nothing is
retyped and nothing is sampled off a screenshot.

**Headless Chrome and not a PDF library.** A toolchain that has to be installed
is a toolchain that is missing on the machine where the deadline is; Chrome is
already a dependency of looking at the replay. The intermediate HTML is written
beside the PDF and kept, because an intermediate you can open is the difference
between fixing a layout and guessing at one.

**The page declares no background.** `DESIGN.md` has one palette and it is dark
— a night-watch room. A twenty-page dark PDF is bad to read and worse to print,
and a submission gets printed. Tinting the page instead is worse than it
sounds: `@page` carries a margin, so a body colour paints a filled rectangle
inset in white with the text running right up to its edge. So paper stays
paper, and the palette arrives in the ink, the rules and the accents — the ink
is `surface`, the file's own darkest value. No hex here was invented, which is
the rule `theme.color` exists to enforce.
"""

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
    """One self-contained HTML page, styled from the design tokens.

    Self-contained because the PDF is printed from a `file://` url: a
    stylesheet or a font fetched over the network is a page that renders
    differently on a machine with no network, which is exactly the machine
    somebody exports on at the last minute.
    """
    from markdown_it import MarkdownIt

    rendered = MarkdownIt("commonmark").enable("table").enable("strikethrough").render(markdown)
    return (
        "<!doctype html>"
        f'<html lang="pt"><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{stylesheet()}</style></head>"
        f"<body><main>{rendered}</main></body></html>"
    )


def stylesheet() -> str:
    """The tokens, as print CSS.

    Read through `theme` rather than re-parsed here: two readers of one file
    is how the UI and the PDF come to disagree about what the palette is.
    """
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
h3 {{ font-size: 15px; color: {theme.color("tertiary")}; break-after: avoid; }}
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
    """Print the page with headless Chrome. The HTML is kept beside it.

    Chrome reads a `file://` url rather than stdin, so the page is written
    first — and keeping it costs nothing and is the only way to see why a
    table broke where it did.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Absolute, because Chrome does not resolve a relative `--print-to-pdf`
    # against our working directory — it reports a path it cannot find and
    # writes nothing. The page url below was already resolved; this is the
    # other half of the same rule.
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
        # Nothing is piped in, so `read()` would block on a terminal that is
        # never going to send EOF — silently, with no output, for as long as
        # anyone is willing to wait. Which is what it did.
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
