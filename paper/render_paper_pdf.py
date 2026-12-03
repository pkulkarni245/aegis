#!/usr/bin/env python3
"""
Converts paper/AEGIS_RESEARCH_PAPER.md into a publication-formatted
academic HTML and renders a printable PDF via headless Chrome.
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
from pathlib import Path

PAPER_DIR = Path(__file__).resolve().parent
REPO_ROOT = PAPER_DIR.parent
GITHUB_REPO_URL = "https://github.com/pkulkarni245/aegis"

MD_PATH = PAPER_DIR / "AEGIS_RESEARCH_PAPER.md"
HTML_PATH = PAPER_DIR / "AEGIS_RESEARCH_PAPER.html"
PDF_PATH = PAPER_DIR / "AEGIS_RESEARCH_PAPER.pdf"
ROOT_PDF = REPO_ROOT / "AEGIS_RESEARCH_PAPER.pdf"


def format_inline(text: str) -> str:
    # 1. Protect code spans
    code_spans: list[str] = []

    def save_code(m: re.Match) -> str:
        code_spans.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"@@CODE{len(code_spans)-1}@@"

    text = re.sub(r"`([^`]+)`", save_code, text)

    # 2. Protect inline math spans BEFORE bold/italic processing to prevent mangling $t^*$ into <em>
    math_spans: list[str] = []

    def save_math(m: re.Match) -> str:
        expr = m.group(1)
        math_spans.append(f'<span class="math">\\({expr}\\)</span>')
        return f"@@MATH{len(math_spans)-1}@@"

    text = re.sub(r"\$([^$]+)\$", save_math, text)

    # 3. Images: ![alt](url)
    def replace_img(m: re.Match) -> str:
        alt = html.escape(m.group(1))
        url = m.group(2)
        if url.startswith("paper/figures/"):
            url = url.replace("paper/figures/", "figures/")
        return f'<div class="figure-box"><img src="{url}" alt="{alt}"/></div>'

    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", replace_img, text)

    # 4. Links: [label](url)
    def replace_link(m: re.Match) -> str:
        label = m.group(1)
        url = m.group(2)
        if not re.match(r"^(?:https?://|mailto:|#)", url):
            clean = url.lstrip("./")
            if clean.endswith("/"):
                url = f"{GITHUB_REPO_URL}/tree/main/paper/{clean.rstrip('/')}"
            else:
                url = f"{GITHUB_REPO_URL}/blob/main/paper/{clean}"
        return f'<a href="{url}">{label}</a>'

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace_link, text)

    # 5. Bold **...** and Italic *...*
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", text)

    # 5b. Citations / annotations in superscript: [12] -> <sup class="citation">[12]</sup>
    def replace_citation(m: re.Match) -> str:
        return f'<sup class="citation">[{m.group(1)}]</sup>'

    text = re.sub(
        r"(?<!<sup>)(?<!\[)\[(\d+(?:[,\s–-]+\d+)*)\](?!\()(?!(?:</a>))",
        replace_citation,
        text,
    )

    # 6. Restore math spans and code spans
    for idx, span in enumerate(math_spans):
        text = text.replace(f"@@MATH{idx}@@", span)

    for idx, span in enumerate(code_spans):
        text = text.replace(f"@@CODE{idx}@@", span)

    return text


def md_to_html(md_text: str) -> str:
    lines = md_text.splitlines()
    out: list[str] = []
    in_code = False
    code_buf: list[str] = []
    in_table = False
    table_rows: list[list[str]] = []
    in_ul = False
    in_ol = False

    def close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    def flush_table() -> None:
        nonlocal in_table, table_rows
        if not in_table:
            return
        out.append('<table>')
        for r_idx, row in enumerate(table_rows):
            if r_idx == 1 and all(re.match(r"^[:\-]+$", c.strip()) for c in row):
                continue
            tag = "th" if r_idx == 0 else "td"
            out.append("<tr>" + "".join(f"<{tag}>{format_inline(c.strip())}</{tag}>" for c in row) + "</tr>")
        out.append("</table>")
        in_table = False
        table_rows = []

    def next_non_blank(start: int) -> tuple[int, str]:
        j = start
        while j < len(lines) and not lines[j].strip():
            j += 1
        if j < len(lines):
            return j, lines[j]
        return j, ""

    i = 0
    while i < len(lines):
        line = lines[i]

        if line.strip().startswith("```"):
            close_lists()
            flush_table()
            if not in_code:
                in_code = True
                code_buf = []
            else:
                in_code = False
                out.append(f'<pre class="alg-block"><code>{html.escape(chr(10).join(code_buf))}</code></pre>')
            i += 1
            continue

        if in_code:
            code_buf.append(line)
            i += 1
            continue

        if line.strip().startswith("|") and line.strip().endswith("|"):
            close_lists()
            in_table = True
            cells = [c for c in line.strip()[1:-1].split("|")]
            table_rows.append(cells)
            i += 1
            continue
        else:
            flush_table()

        # Display math $$ ... $$
        if line.strip() == "$$":
            math_buf = []
            i += 1
            while i < len(lines) and lines[i].strip() != "$$":
                math_buf.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            expr = "\n".join(math_buf).strip()
            # If we are inside a list, keep list open
            out.append(f'<div class="math-block">$${expr}$$</div>')
            continue

        if line.strip().startswith("$$") and line.strip().endswith("$$") and len(line.strip()) > 4:
            expr = line.strip()[2:-2].strip()
            out.append(f'<div class="math-block">$${expr}$$</div>')
            i += 1
            continue

        if line.strip() == "---":
            close_lists()
            out.append("<hr/>")
            i += 1
            continue

        if not line.strip():
            # Check if list continues after blank line
            if in_ol or in_ul:
                j, nxt = next_non_blank(i + 1)
                if nxt:
                    # Check if next block is a continuation of the list
                    if re.match(r"^\s*-\s+", nxt) or re.match(r"^\s*\d+\.\s+", nxt) or nxt.startswith("   ") or nxt.strip().startswith("$$"):
                        i += 1
                        continue
            close_lists()
            i += 1
            continue

        m_h = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m_h:
            close_lists()
            level = len(m_h.group(1))
            out.append(f"<h{level}>{format_inline(m_h.group(2))}</h{level}>")
            i += 1
            continue

        m_ul = re.match(r"^\s*-\s+(.*)$", line)
        if m_ul:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{format_inline(m_ul.group(1))}</li>")
            i += 1
            continue

        m_ol = re.match(r"^\s*(\d+)\.\s+(.*)$", line)
        if m_ol:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{format_inline(m_ol.group(2))}</li>")
            i += 1
            continue

        # Check if line is indented continuation inside a list
        if (in_ol or in_ul) and (line.startswith("   ") or line.startswith("\t")):
            out.append(f"<p>{format_inline(line.strip())}</p>")
            i += 1
            continue

        close_lists()
        stripped = line.strip()
        if re.match(r"^(\*\*Table\s+\d+:|Table\s+\d+:)", stripped):
            out.append(f'<p class="table-title">{format_inline(line)}</p>')
            i += 1
            continue
        if re.match(r"^(\*Figure\s+\d+:|Figure\s+\d+:)", stripped) and not stripped.startswith("![Figure"):
            out.append(f'<p class="figure-caption">{format_inline(line)}</p>')
            i += 1
            continue
        out.append(f"<p>{format_inline(line)}</p>")
        i += 1

    close_lists()
    flush_table()
    return "\n".join(out)


def main() -> None:
    md_text = MD_PATH.read_text(encoding="utf-8")
    body = md_to_html(md_text)
    full_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <title>Preventing Privacy Drift in Incremental Analytical Storage via Dual-Stage Spatial-Trie Admission Control</title>
  <script>
  window.MathJax = {{
    tex: {{
      inlineMath: [['\\\\(', '\\\\)']],
      displayMath: [['$$', '$$']]
    }},
    svg: {{
      fontCache: 'global'
    }}
  }};
  </script>
  <script type="text/javascript" id="MathJax-script" async
    src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-svg.js">
  </script>
  <style>
    @page {{
      size: A4;
      margin: 18mm 16mm 18mm 16mm;
    }}
    body {{
      background: #FFFFFF;
      color: #111827;
      font-family: 'Liberation Serif', 'Times New Roman', Times, Georgia, serif;
      font-size: 10.5pt;
      line-height: 1.48;
      max-width: 860px;
      margin: 0 auto;
      padding: 20px;
    }}
    h1 {{
      font-size: 18pt;
      line-height: 1.25;
      text-align: center;
      margin-bottom: 12px;
      color: #111827;
    }}
    h2 {{
      font-size: 13pt;
      border-bottom: 1px solid #D1D5DB;
      padding-bottom: 3px;
      margin-top: 22px;
      margin-bottom: 8px;
      color: #111827;
    }}
    h3 {{
      font-size: 11.2pt;
      margin-top: 15px;
      margin-bottom: 6px;
      color: #111827;
    }}
    p {{
      margin: 6px 0;
      text-align: justify;
    }}
    ul, ol {{
      margin: 6px 0 8px 22px;
      padding: 0;
    }}
    li {{
      margin: 3px 0;
      text-align: justify;
    }}
    a {{
      color: #1E3A8A;
      text-decoration: none;
    }}
    code {{
      font-family: 'Liberation Mono', 'Courier New', monospace;
      font-size: 9.2pt;
      background: #F3F4F6;
      padding: 1px 3px;
      border-radius: 2px;
    }}
    .math {{
      font-family: 'Liberation Serif', 'Times New Roman', serif;
      font-style: italic;
    }}
    sup, sup.citation {{
      font-size: 0.72em;
      line-height: 0;
      position: relative;
      vertical-align: baseline;
      top: -0.45em;
      font-weight: 600;
      color: #1E3A8A;
    }}
    .math-block {{
      font-family: 'Liberation Mono', monospace;
      font-size: 9.2pt;
      background: #F9FAFB;
      border-left: 2.5px solid #1E3A8A;
      padding: 6px 10px;
      margin: 8px 0;
      overflow-x: auto;
      page-break-inside: avoid;
      break-inside: avoid;
    }}
    .alg-block {{
      font-family: 'Liberation Mono', monospace;
      font-size: 7.6pt;
      line-height: 1.30;
      background: #F9FAFB;
      border: 1px solid #9CA3AF;
      padding: 8px 10px;
      margin: 10px 0;
      overflow-x: auto;
      white-space: pre-wrap;
      word-break: break-all;
      page-break-inside: avoid;
      break-inside: avoid;
    }}
    .alg-block code {{
      background: none;
      padding: 0;
      font-size: 7.6pt;
    }}
    .figure-box {{
      text-align: center;
      margin: 14px 0 4px 0;
      page-break-inside: avoid;
      break-inside: avoid;
      page-break-after: avoid;
      break-after: avoid;
    }}
    .figure-box img {{
      max-width: 100%;
      height: auto;
      border: 1px solid #E5E7EB;
    }}
    .figure-caption {{
      font-size: 8.8pt;
      color: #374151;
      font-style: italic;
      text-align: justify;
      margin-top: 4px;
      margin-bottom: 12px;
      page-break-before: avoid;
      break-before: avoid;
    }}
    .table-title {{
      font-weight: bold;
      margin-top: 14px;
      margin-bottom: 4px;
      page-break-after: avoid;
      break-after: avoid;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin: 4px 0 14px 0;
      font-size: 8.8pt;
      page-break-inside: avoid;
      break-inside: avoid;
    }}
    th, td {{
      border: 1px solid #9CA3AF;
      padding: 4px 6px;
      text-align: left;
      vertical-align: top;
    }}
    th {{
      background: #F3F4F6;
      font-weight: bold;
    }}
    hr {{
      border: none;
      border-top: 1px solid #E5E7EB;
      margin: 16px 0;
    }}
  </style>
</head>
<body>
{body}
</body>
</html>
"""
    HTML_PATH.write_text(full_html, encoding="utf-8")
    print(f"Wrote {HTML_PATH}")

    cmd = [
        "google-chrome",
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--run-all-compositor-stages-before-draw",
        "--no-pdf-header-footer",
        "--virtual-time-budget=10000",
        f"--print-to-pdf={PDF_PATH}",
        str(HTML_PATH),
    ]
    print(f"Rendering PDF via {cmd[0]}...")
    subprocess.run(cmd, check=True)
    shutil.copy2(PDF_PATH, ROOT_PDF)
    print(f"Wrote {PDF_PATH} and mirrored to {ROOT_PDF}")


if __name__ == "__main__":
    main()
