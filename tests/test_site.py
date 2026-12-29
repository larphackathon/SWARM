"""The website stays static, self-contained and in step with the guides."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_site_docs as site  # noqa: E402

WEB = ROOT / "website"


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids, self.links, self.sources, self.tags = set(), [], [], set()
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.add(tag)
        self.ids.add(a.get("id"))
        self.links += [a["href"]] if "href" in a else []
        self.sources += [a["src"]] if "src" in a else []
        if "style" in a or any(k.startswith("on") for k in a):
            self.tags.add("inline")


class SiteTests(unittest.TestCase):
    def test_guides_are_up_to_date(self):
        for name, (slug, _) in site.GUIDES.items():
            with self.subTest(name):
                self.assertEqual((site.OUT / f"{slug}.html").read_text(encoding="utf-8"), site.page(name), "Run python scripts/build_site_docs.py")

    def test_app_and_website_share_one_design(self):
        for name, folder in [(n, "") for n in site.SHARED] + [(n, "app") for n in site.PREVIEW]:
            with self.subTest(name):  # text is compared without line endings, which Git may change on Windows
                read = [(d / name).read_bytes().replace(b"\r\n", b"\n") for d in (site.ASSETS, WEB / folder)]
                self.assertTrue(read[0] == read[1], "Run python scripts/build_site_docs.py")
        self.assertEqual((WEB / "app" / "index.html").read_text(encoding="utf-8"), site.preview(), "Run python scripts/build_site_docs.py")
        self.assertIsNone(re.search(r"#[0-9a-f]{3,8}\b", (WEB / "site.css").read_text(encoding="utf-8").replace("#000", "")), "Colors belong in tokens.css")

    def test_pages_have_no_scripts_and_every_link_leads_somewhere(self):
        pages = {p.resolve(): Page(p) for p in [*WEB.glob("*.html"), *WEB.glob("docs/*.html")]}
        self.assertGreater(len(pages), 5)
        for path, page in pages.items():
            self.assertFalse(page.tags & {"script", "iframe", "form", "inline"}, path)
            for target in page.links + page.sources:
                if target.startswith("https://"):
                    continue
                file, _, anchor = target.partition("#")
                found = (path.parent / file).resolve() if file else path
                with self.subTest(page=path.name, target=target):
                    self.assertTrue(found.is_file() and found.is_relative_to(WEB.resolve()))
                    if anchor and found in pages:
                        self.assertIn(anchor, pages[found].ids)

    def test_every_page_has_a_picture_for_its_link(self):
        data = (WEB / site.SHARE).read_bytes()
        self.assertTrue(data.startswith(b"\xff\xd8") and len(data) < 300_000)
        for path in [*WEB.glob("*.html"), *WEB.glob("docs/*.html"), WEB / "app" / "index.html"]:
            text = path.read_text(encoding="utf-8")
            with self.subTest(page=path.name):
                self.assertEqual(text.count(f'property="og:image" content="{site.SITE}{site.SHARE}"'), 1)
                address = "" if path.name == "index.html" and path.parent == WEB else path.relative_to(WEB).as_posix()
                self.assertIn(f'property="og:url" content="{site.SITE}{address}"', text)
                self.assertIn('name="twitter:card" content="summary_large_image"', text)

    def test_the_release_check_runs_in_a_downloaded_copy(self):
        file = WEB / "download" / f"SWARM-{json.loads((WEB / 'releases.json').read_text(encoding='utf-8'))['latest']}.zip"
        with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(file) as z:
            z.extractall(folder)
            done = subprocess.run([sys.executable, "scripts/audit_release.py"], cwd=Path(folder) / "SWARM", capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("downloaded copy", done.stdout)

    def test_the_download_is_the_file_the_page_describes(self):
        known = json.loads((WEB / "releases.json").read_text(encoding="utf-8"))
        newest = known["releases"][0]
        file = WEB / "download" / f"SWARM-{known['latest']}.zip"
        self.assertEqual((newest["version"], newest["zip"].rsplit("/", 1)[1], newest["size"]), (known["latest"], file.name, file.stat().st_size))
        self.assertEqual(newest["sha256"], hashlib.sha256(file.read_bytes()).hexdigest())
        index = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn(newest["sha256"], index)
        self.assertEqual(set(re.findall(r"download/([^\"]+)", index)), {file.name})
        self.assertIn({"source": "/download/SWARM.zip", "destination": f"/download/{file.name}", "permanent": False}, json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["redirects"])
        self.assertEqual((WEB / "releases.html").read_text(encoding="utf-8"), site.releases(), "Run python scripts/build_site_docs.py")
        with zipfile.ZipFile(file) as z:
            names, inside = z.namelist(), json.loads(z.read("SWARM/config/version.json"))
        self.assertEqual(inside, {"version": newest["version"], "date": newest["date"]})
        self.assertTrue(all(n.startswith("SWARM/") for n in names))
        self.assertEqual([n for n in names if n.count("/") == 1 and n.endswith((".cmd", ".ps1", ".bat"))], ["SWARM/Start SWARM.cmd"])
        self.assertFalse([n for n in names if re.search(r"REVISION|PROJECT-STATUS|HANDOFF|/tests/|/\.env$|vault", n)])

    def test_preview_uses_sample_data_only(self):
        sample = (WEB / "app" / "sample.json").read_text(encoding="utf-8")
        for private in ("Users\\\\" + "hp", "/" + "home/", "/" + "tmp/", "@gmail", "sk-or-", "AIza", "gsk_", "ticket"):
            self.assertNotIn(private, sample)
        self.assertIn("Preview with sample data", site.preview())
        self.assertNotIn("/static/", site.preview())

    def test_markdown_is_escaped(self):
        out = site.convert("# A\n\nUse `<b>` & [x](javascript:alert) or [y](CONFIGURATION.md)\n- one\n\n```sh\na\n\n<i>\n```\n")
        self.assertIn("<code>&lt;b&gt;</code> &amp; x or", out)
        self.assertIn('<a href="configuration.html">y</a>', out)
        self.assertIn("a\n\n&lt;i&gt;</code>", out)

    def setUp(self):
        assets = ROOT / "scripts" / "ide_assets"
        self.page = (assets / "index.html").read_text(encoding="utf-8")
        self.code = "".join(p.read_text(encoding="utf-8") for p in sorted(assets.glob("*.js")))

    def test_app_loads_every_script_it_has(self):
        have = {p.name for p in (ROOT / "scripts" / "ide_assets").glob("*.js")}
        self.assertEqual(set(re.findall(r'<script src="/static/([\w.]+)"', self.page)), have)

    def test_every_control_has_an_action_and_every_address_a_page(self):
        both = self.page + self.code
        actions = set(re.findall(r"\bDO(?:\.([\w]+)|\['([\w-]+)'\]) = ", self.code))
        named = set(re.findall(r'data-(?:do|type|send)="([\w-]+)"', both))
        self.assertGreater(len(named), 40)
        self.assertEqual(named - {a or b for a, b in actions}, set())
        pages = set(re.findall(r"^PAGES\.(\w+) = ", self.code, re.M))
        linked = set(re.findall(r'href="#([a-z]+)[/"]', self.page)) - {"main"}
        self.assertGreater(len(linked), 10)
        self.assertEqual(linked - pages, set())

    def test_app_page_uses_every_element_its_code_needs(self):
        page, code = self.page, self.code
        known = set(re.findall(r"id=\"([\w-]+)\"", page + code))
        self.assertEqual(sorted(set(re.findall(r"\$\('([\w-]+)'\)", code)) - known), [])


if __name__ == "__main__":
    unittest.main()
