"""Small, escape-first Markdown subset. Only this module emits rich text."""
import html
import re
from urllib.parse import urlsplit

INLINE = re.compile(r"`([^`]+)`|\*\*([^*]+)\*\*|\[([^\[\]]+)\]\(([^()\s]+(?:\([^()\s]*\)[^()\s]*)*)\)")
CHECK = re.compile(r"^\s*[-*] \[([ xX])\]\s*(.*)$")


def web_url(url):
    try:
        parts = urlsplit(url)
        parts.port  # Reading the port checks its syntax and range.
        return (parts.scheme in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc
                and not any(ord(c) < 33 or c == "\\" for c in url))
    except ValueError:
        return False


def inline(line):
    parts = []
    pos = 0
    for m in INLINE.finditer(line):
        parts.append(html.escape(line[pos:m.start()]))
        code, bold, label, url = m.groups()
        if code is not None:
            parts.append("<code>" + html.escape(code) + "</code>")
        elif bold is not None:
            parts.append("<strong>" + html.escape(bold) + "</strong>")
        elif web_url(url):
            parts.append(f'<a href="{html.escape(url, quote=True)}" rel="noreferrer">{html.escape(label)}</a>')
        else:
            parts.append(html.escape(m[0]))
        pos = m.end()
    return "".join(parts) + html.escape(line[pos:])


def render(body):
    result = []
    in_list = False
    for line in body.splitlines():
        check = CHECK.match(line)
        bullet = re.match(r"^\s*[-*] (.*)", line)
        if bullet:
            if not in_list:
                result.append("<ul>")
            in_list = True
            if check:
                content = ("☑ " if check[1].lower() == "x" else "☐ ") + inline(check[2])
            else:
                content = inline(bullet[1])
            result.append(f"<li>{content}</li>")
        else:
            if in_list:
                result.append("</ul>")
                in_list = False
            heading = re.match(r"^(#{1,6}) (.*)", line)
            if heading:
                n = len(heading[1])
                result.append(f"<h{n}>{inline(heading[2])}</h{n}>")
            elif line.strip():
                result.append(f"<p>{inline(line)}</p>")
    if in_list:
        result.append("</ul>")
    return "".join(result)


def progress(body):
    boxes = [m[1].lower() for line in body.splitlines() if (m := CHECK.match(line))]
    return [boxes.count("x"), len(boxes)]
