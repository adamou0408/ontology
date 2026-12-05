import html, re, sys

src = open(sys.argv[1], encoding="utf-8").read()
out = sys.argv[2]


def inline(t):
    t = html.escape(t, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    return t


lines = src.split("\n")
body, toc = [], []
i = 0
sec = 0
para = []


def flush():
    global para
    if para:
        txt = " ".join(para)
        cls = ""
        if txt.startswith("**Q："):
            cls = ' class="q"'
        elif txt.startswith("A："):
            cls = ' class="a"'
            txt = txt[2:]
        body.append(f"<p{cls}>{inline(txt)}</p>")
        para = []


while i < len(lines):
    ln = lines[i]
    if ln.startswith("```"):
        flush()
        i += 1
        while i < len(lines) and not lines[i].startswith("```"):
            i += 1
        i += 1
        continue
    if ln.startswith("# "):
        flush(); i += 1; continue  # title is in the hero
    if ln.startswith("> "):
        flush(); i += 1; continue  # intro handled in hero
    if ln.startswith("## "):
        flush()
        sec += 1
        title = ln[3:].strip()
        sid = f"s{sec}"
        short = re.sub(r"^階段 (\d+)：", r"\1 ", title)
        short = short.split("（")[0]
        toc.append((sid, short))
        body.append(('</section>' if sec>1 else '')+f'<section class="sec" id="{sid}"><h2>{inline(title)}</h2>')
        i += 1
        continue
    if ln.strip() == "---":
        flush(); i += 1; continue
    if ln.startswith("|"):
        flush()
        rows = []
        while i < len(lines) and lines[i].startswith("|"):
            rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
            i += 1
        head, data = rows[0], [r for r in rows[2:]]
        h = "".join(f"<th>{inline(c)}</th>" for c in head)
        d = "".join("<tr>" + "".join(f'<td data-l="{html.escape(head[k] if k < len(head) else "")}">{inline(c)}</td>' for k, c in enumerate(r)) + "</tr>" for r in data)
        body.append(f'<div class="scroll"><table class="stack"><thead><tr>{h}</tr></thead><tbody>{d}</tbody></table></div>')
        continue
    m = re.match(r"^(\d+)\. (.*)", ln)
    if ln.startswith("- ") or m:
        flush()
        tag = "ol" if m else "ul"
        items = []
        while i < len(lines) and (lines[i].startswith("- ") or re.match(r"^\d+\. ", lines[i])):
            items.append(re.sub(r"^(- |\d+\. )", "", lines[i]))
            i += 1
        body.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>")
        continue
    if not ln.strip():
        flush(); i += 1; continue
    if ln.startswith("核心觀念"):
        i += 1; continue
    para.append(ln.strip())
    i += 1
flush()

content = "\n".join(body)
content = content + "</section>"
nav = "".join(f'<a href="#{sid}">{html.escape(t)}</a>' for sid, t in toc)
tpl = open(sys.argv[3], encoding="utf-8").read()
open(out, "w", encoding="utf-8").write(tpl.replace("%%NAV%%", nav).replace("%%BODY%%", content))
print(len(toc), "sections")
