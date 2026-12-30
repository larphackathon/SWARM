"""Build the website from the repository: the guide pages from docs/, the design files it shares with the app, and the
preview, which is the app's own interface with sample answers. Run it after changing any of these.

    python scripts/build_site_docs.py           write the pages
    python scripts/build_site_docs.py --check   fail when a page is out of date
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "website" / "docs"
ASSETS = ROOT / "scripts" / "ide_assets"
SHARED = ("tokens.css", "icon.svg", "grain.svg", "plus-jakarta-sans.woff2", "jetbrains-mono.woff2", "font-licenses.txt")  # the app owns them
PREVIEW = ("ui.js", "app.js", "missions.js", "platform.js", "resources.js", "git.js", "ais.js", "chat.js", "setup.js", "apps.js", "attach.js", "style.css", "grain.svg")  # used by website/app
SWITCH = '<nav class="parts" aria-label="Parts of this website"><a href="{0}index.html" aria-current="true">Introduction</a><a href="{0}app/index.html">Preview</a></nav>'
BAR = """<section class="pv" aria-label="About this preview"><p><strong>Sample data, not live.</strong> <span>Nothing runs here, and nothing is saved or sent.</span></p>
  <nav aria-label="Parts of this website"><a href="../index.html">Introduction</a><a href="index.html" aria-current="true">Preview</a></nav></section>
"""
GUIDES = {"INSTALLATION.md": ("installation", "Installation"), "SWARM-IDE.md": ("using-swarm", "Using SWARM"), "CONFIGURATION.md": ("configuration", "Configuration"),
          "SECURITY.md": ("security", "Security"), "TROUBLESHOOTING.md": ("troubleshooting", "Troubleshooting")}


def inline(text: str) -> str:
    codes: list[str] = []

    def keep(match: re.Match[str]) -> str:
        codes.append(f"<code>{html.escape(match[1])}</code>")
        return f"\0{len(codes) - 1}\0"

    def link(match: re.Match[str]) -> str:
        label, target = match[1], html.unescape(match[2])
        if target.startswith("https://"):
            return f'<a href="{html.escape(target)}">{label}</a>'
        page = GUIDES.get(target) if "/" not in target else None
        return f'<a href="{page[0]}.html">{label}</a>' if page else label  # other files are not on the website

    text = html.escape(re.sub(r"`([^`]+)`", keep, text), quote=False)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    return re.sub(r"\0(\d+)\0", lambda m: codes[int(m[1])], text)


def blocks(source: str) -> list[list[str]]:
    """Paragraphs, lists, tables and headings end at a blank line; a code block ends at its fence."""
    out: list[list[str]] = [[]]
    fenced = False
    for line in source.splitlines():
        if line.startswith("```") and not fenced:
            out.append([line])
            fenced = True
        elif fenced:
            out[-1].append(line)
            if line.startswith("```"):
                fenced = False
                out.append([])
        elif not line.strip():
            out.append([])
        elif line.startswith("#"):
            out += [[line], []]
        else:
            out[-1].append(line)
    return [b for b in out if b]


def convert(source: str) -> str:
    out: list[str] = []
    for block in blocks(source):
        first = block[0]
        if first.startswith("```"):
            out.append(f'<pre tabindex="0"><code>{html.escape(chr(10).join(block[1:-1]), quote=False)}</code></pre>')
        elif heading := re.match(r"(#{1,3}) (.+)", first):
            level = len(heading[1])
            out.append(f"<h{level}>{inline(heading[2])}</h{level}>")
        elif first.startswith("|"):
            rows = [[c.strip() for c in line.strip().strip("|").split("|")] for line in block if not re.fullmatch(r"[|\s:-]+", line)]
            head, body = "".join(f'<th scope="col">{inline(c)}</th>' for c in rows[0]), "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
            out.append(f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
        elif re.match(r"(- |\d+\. )", first):
            tag, items = ("ul" if first.startswith("- ") else "ol"), []
            for line in block:
                if item := re.match(r"(?:- |\d+\. )(.+)", line):
                    items.append(item[1])
                else:
                    items[-1] += " " + line.strip()
            out.append(f"<{tag}>" + "".join(f"<li>{inline(i)}</li>" for i in items) + f"</{tag}>")
        else:
            out.append(f"<p>{inline(' '.join(line.strip() for line in block))}</p>")
    return "\n".join(out)

SITE, SHARE = "https://swarm-workforce.vercel.app/", "share-swarm.jpg"  # chat apps keep a picture for long: a new one gets a new name
DOWNLOAD = '''<svg class="sign" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11m-5-4.5 5 5 5-5M5 20h14"/></svg>'''


def card(title: str, text: str, address: str) -> str:
    """What a chat app shows for a link to a page. Its addresses have to be complete."""
    facts = {"og:type": "website", "og:site_name": "SWARM", "og:title": title, "og:description": text, "og:url": SITE + address, "og:image": SITE + SHARE, "og:image:type": "image/jpeg",
             "og:image:width": "1200", "og:image:height": "630", "og:image:alt": "The SWARM sign of three joined rings, and the words: An AI workforce that builds software on your own PC"}
    return "".join(f'  <meta property="{k}" content="{html.escape(v)}">\n' for k, v in facts.items()) + '  <meta name="twitter:card" content="summary_large_image">\n'


def page(name: str) -> str:
    slug, title = GUIDES[name]
    current = lambda s: ' aria-current="page"' if s == slug else ""  # noqa: E731
    menu = "".join(f'<a href="{s}.html"{current(s)}>{t}</a>' for s, t in GUIDES.values())
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{title} | SWARM</title>
{card(title + " | SWARM", "A guide to SWARM, an AI workforce that builds software on your own PC.", "docs/" + slug + ".html")}  <link rel="icon" href="../icon.svg" type="image/svg+xml">
  <link rel="preload" href="../plus-jakarta-sans.woff2" as="font" type="font/woff2" crossorigin>
  <link rel="stylesheet" href="../tokens.css">
  <link rel="stylesheet" href="../site.css">
</head>
<body>
<!-- Made from docs/{name} by scripts/build_site_docs.py. Edit the guide, not this page. -->
<div class="aura"></div><div class="grain"></div>
<a class="skip" href="#main">Skip to content</a>
<header class="top wrap"><a class="brand" href="../index.html"><img src="../icon.svg" alt="" width="28" height="28">SWARM</a>{SWITCH.format("../")}
  <nav aria-label="Main"><a href="../index.html#mission">A mission</a><a href="../index.html#how">How it works</a><a href="../index.html#accounts">Accounts</a><a href="../index.html#security">Security</a><a href="../index.html#pricing">Pricing</a><a href="../releases.html">Releases</a><a href="using-swarm.html" aria-current="true">Guides</a></nav>
  <a class="button small" href="installation.html">How to install</a></header>
<main id="main" class="wrap guide">
<aside><nav aria-label="Guides">{menu}</nav></aside>
<article class="glass">
{convert((ROOT / "docs" / name).read_text(encoding="utf-8"))}
</article>
</main>
<footer class="wrap foot"><span>SWARM</span></footer>
</body>
</html>
"""


def releases() -> str:
    """The page of all versions, from website/releases.json, in the frame of a guide."""
    known, out = json.loads((ROOT / "website" / "releases.json").read_text(encoding="utf-8")), ["<h1>Releases</h1>", "<p>Your accounts, chats and projects stay when you <a href=\"docs/installation.html\">move to a newer version</a>.</p>"]
    for n, r in enumerate(known["releases"]):
        items = lambda rows: "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in rows) + "</ul>"  # noqa: E731
        file = r["zip"].rsplit("/", 1)[1]
        out += [f'<h2 id="v{r["version"]}">SWARM {r["version"]}</h2>', f'<p class="fine"><time datetime="{r["date"]}">{r["date"]}</time></p>', f'<p>{html.escape(r["title"])}.</p>',
                f'<p><a class="button {"plain" if n else "main"}" href="download/{file}" download>{DOWNLOAD}Download {file}</a></p>', items(r["changes"]), "<h3>Not ready, or not tested yet</h3>", items(r["known"]),
                f'<p class="fine">{r["size"] / 1048576:.1f} MB. SHA-256:</p><p><code>{r["sha256"]}</code></p>']
    text = page("INSTALLATION.md").replace("../", "").replace("<title>Installation |", "<title>Releases |")
    text = text.replace(card("Installation | SWARM", "A guide to SWARM, an AI workforce that builds software on your own PC.", "docs/installation.html"), card("Releases | SWARM", "Every version of SWARM, what changed in it, and the download.", "releases.html"))
    text = re.sub(r"<!-- Made from.*?-->", "<!-- Made from website/releases.json by scripts/build_site_docs.py. -->", text)
    text = re.sub(r"<aside>.*?</aside>\n", "", text, flags=re.S).replace('class="wrap guide"', 'class="wrap guide alone"')
    text = re.sub(r'<article class="glass">.*?</article>', lambda _: '<article class="glass">\n' + "\n".join(out) + "\n</article>", text, flags=re.S)
    text = text.replace('href="using-swarm.html" aria-current="true"', 'href="docs/using-swarm.html"').replace('href="installation.html">How', 'href="docs/installation.html">How')
    return text


def preview() -> str:
    """The app's page, with the bar above it and preview.js in place of the program."""
    text = (ASSETS / "index.html").read_text(encoding="utf-8")
    text = re.sub(r'"/static/(tokens\.css|icon\.svg)"', r'"../\1"', text)
    text = text.replace('"/static/', '"').replace("<title>SWARM</title>", "<title>Preview | SWARM</title>\n" + card("Preview | SWARM", "Look around the SWARM app with sample data. Nothing runs here.", "app/index.html").rstrip())
    text = text.replace('<link rel="stylesheet" href="style.css">', '<link rel="stylesheet" href="style.css">\n  <link rel="stylesheet" href="preview.css">')
    skip = '  <a class="skip" href="#main">Skip to the page</a>\n'
    text = text.replace(skip, "").replace("<body>\n", "<body>\n" + skip + "<!-- Made from scripts/ide_assets/index.html by scripts/build_site_docs.py. -->\n" + BAR)
    return text.replace('<script src="ui.js">', '<script src="preview.js"></script>\n<script src="ui.js">')


def main(argv: list[str]) -> int:
    stale = []
    for name, (slug, _) in GUIDES.items():
        target, text = OUT / f"{slug}.html", page(name)
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            stale.append(target.name)
            if "--check" not in argv:
                OUT.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
    for name, text in (("app/index.html", preview()), ("releases.html", releases())):
        page_file = ROOT / "website" / name
        if not page_file.is_file() or page_file.read_text(encoding="utf-8") != text:
            stale.append(name)
            if "--check" not in argv:
                page_file.write_text(text, encoding="utf-8", newline="\n")
    for name, folder in [(n, "") for n in SHARED] + [(n, "app") for n in PREVIEW]:
        source, target = (ASSETS / name).read_bytes(), ROOT / "website" / folder / name
        if not target.is_file() or target.read_bytes() != source:
            stale.append(name)
            if "--check" not in argv:
                target.write_bytes(source)
    print(f"{'Out of date' if '--check' in argv else 'Written'}: {', '.join(stale) or 'none'}")
    return int("--check" in argv and bool(stale))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
