"""Tests for scripts/generate-changelog.py (stdlib unittest, no third-party deps).

Run:  python3 -m unittest scripts.test_generate_changelog
"""
import importlib.util
import pathlib
import re
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("generate_changelog", HERE / "generate-changelog.py")
gen = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gen)


class MarkdownTests(unittest.TestCase):
    def test_headings_shift_and_h1_is_callers(self):
        out = gen.markdown_to_html("## A\n\ntext\n\n### B\n\n#### C")
        self.assertEqual(out, "<h3>A</h3>\n<p>text</p>\n<h4>B</h4>\n<h5>C</h5>")

    def test_list_with_nested_level_and_lazy_continuation(self):
        out = gen.markdown_to_html("- one\n- two:\n  - two a\n  - two b\n    continued\n- three")
        self.assertEqual(
            out,
            "<ul>\n<li>\none\n</li>\n<li>\ntwo:\n<ul>\n<li>\ntwo a\n</li>\n<li>\ntwo b\n continued\n</li>\n</ul>\n</li>\n<li>\nthree\n</li>\n</ul>",
        )

    def test_table_with_alignment_and_header(self):
        out = gen.markdown_to_html("| a | b |\n|---|---:|\n| 1 | 2 |")
        self.assertIn("<th>a</th>\n<th style=\"text-align: right\">b</th>", out)
        self.assertIn('<th style="text-align: right">b</th>', out)
        self.assertIn('<td style="text-align: right">2</td>', out)

    def test_blockquote_joins_lines(self):
        out = gen.markdown_to_html("> Note: first\n> second line\n\nafter")
        self.assertEqual(out, "<blockquote>Note: first second line</blockquote>\n<p>after</p>")

    def test_inline_code_bold_italic_links_and_escaping(self):
        out = gen.markdown_to_html("Use `<dir>` & `a|b` with **bold `code`** and *it* — see [#9714](https://x/y) <script>")
        self.assertIn("<code>&lt;dir&gt;</code> &amp; <code>a|b</code>", out)
        self.assertIn("<strong>bold <code>code</code></strong>", out)
        self.assertIn("<em>it</em>", out)
        self.assertIn('<a href="https://x/y">#9714</a>', out)
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>", out)

    def test_ignores_asterisks_that_are_not_emphasis(self):
        out = gen.markdown_to_html("the glob `*` and a*b are literal")
        self.assertNotIn("<em>", out)

    def test_every_changes_file_renders_without_markup_leaks(self):
        rpi = gen.DEFAULT_RPI_REPO
        if not (rpi / "changes").is_dir():
            self.skipTest("sibling rpi repository not present")
        for path in sorted((rpi / "changes").glob("v*.md")):
            text = path.read_text(encoding="utf-8")
            body = text[text.index("\n") + 1:]
            out = gen.markdown_to_html(body)
            self.assertNotIn("<script", out, path.name)
            self.assertNotIn("<img", out, path.name)
            self.assertEqual(out.count("<ul>"), out.count("</ul>"), path.name)
            self.assertEqual(out.count("<li>"), out.count("</li>"), path.name)
            self.assertEqual(out.count("<table>"), out.count("</table>"), path.name)
            self.assertEqual(out.count("<blockquote>"), out.count("</blockquote>"), path.name)


class VersionTests(unittest.TestCase):
    def test_ordering_stable_after_its_candidates(self):
        versions = ["0.1.9", "0.1.10-rc.1", "0.1.10", "0.1.10-rc.10", "0.1.10-rc.2", "0.1.2"]
        ordered = [v for v in sorted(versions, key=gen.parse_version, reverse=True)]
        self.assertEqual(ordered, ["0.1.10", "0.1.10-rc.10", "0.1.10-rc.2", "0.1.10-rc.1", "0.1.9", "0.1.2"])

    def test_parse_rejects_garbage(self):
        with self.assertRaises(SystemExit):
            gen.parse_version("1.2")

    def test_split_fragment(self):
        heading, rest, zh, en = gen.split_fragment(
            '      <h2><span class="version-tag">9.9</span><span class="l-zh">标题</span><span class="l-en">Title</span></h2>\n      <p>x</p>\n'
        )
        self.assertIn('version-tag">9.9', heading)
        self.assertEqual(rest, '      <p>x</p>')
        self.assertEqual((zh, en), ("标题", "Title"))

    def test_first_sentence_skips_headings_and_lists(self):
        text = "# v1 (2020-01-01)\n\n## Heading\n\n- bullet\n\n**Bold** first sentence. Second one.\n"
        self.assertEqual(gen.first_sentence(text), "Bold first sentence.")


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (gen.DEFAULT_RPI_REPO / "changes").is_dir():
            raise unittest.SkipTest("sibling rpi repository not present")
        cls.versions = gen.load_versions(gen.DEFAULT_RPI_REPO)
        cls.pages = gen.generate(gen.DEFAULT_RPI_REPO)

    def test_main_page_lists_only_stable_versions_and_folds_after_three(self):
        page = self.pages["changelog.html"]
        tags = re.findall(r'version-tag">([^<]+)</span>', page)
        self.assertEqual([t for t in tags if "-rc." in t], [])
        stable = [item["version"] for item in self.versions if not item["rc"]]
        self.assertEqual(tags, stable)
        details = page.count("<details")
        self.assertEqual(details, max(0, len(stable) - gen.EXPANDED_STABLE))
        for version in stable[: gen.EXPANDED_STABLE]:
            self.assertNotIn(f"<summary><h2><span class=\"version-tag\">{version}</span>", page)
        for version in stable[gen.EXPANDED_STABLE:]:
            self.assertIn(f"<summary><h2><span class=\"version-tag\">{version}</span>", page)
        for version in stable:
            self.assertIn(f'href="/versions/v{version}"', page)
        self.assertIn('<a href="/versions/"><span class="l-zh">更多变更历史 →</span>', page)
        self.assertNotIn('class="sub"', page)

    def test_history_lists_every_version_newest_first(self):
        page = self.pages["versions/index.html"]
        order = re.findall(r'<tr class="(?:stable|rc)"><td class="version"><a href="/versions/v([^"]+)">', page)
        self.assertEqual(order, [item["version"] for item in self.versions])
        self.assertEqual(order[0], "0.1.11")
        self.assertEqual(order[1], "0.1.11-rc.1")
        self.assertEqual(page.count('<tr class="rc">'), sum(1 for item in self.versions if item["rc"]))
        self.assertEqual(page.count('<tr class="stable">'), sum(1 for item in self.versions if not item["rc"]))
        self.assertNotIn('class="sub"', page)
        self.assertNotIn("没有中文摘要", page)

    def test_one_page_per_version_with_the_complete_notes(self):
        for item in self.versions:
            page = self.pages[f"versions/v{item['version']}.html"]
            self.assertNotIn("{{", page, item["version"])
            self.assertIn(f"<code>{item['source']}</code>", page)
            self.assertIn('class="md"', page)
            self.assertIn("/versions/", page)
            self.assertIn('href="/changelog"', page)
            self.assertIn("<h1><span class=\"version-tag", page)
            self.assertNotIn("没有为站点编写双语摘要", page)
            self.assertIn(f"https://github.com/revpidev/rpi/blob/v{item['version']}/{item['source']}", page)

    def test_generated_pages_match_the_committed_ones(self):
        for relative, content in self.pages.items():
            committed = gen.SITE / relative
            self.assertTrue(committed.is_file(), relative)
            self.assertEqual(committed.read_text(encoding="utf-8"), content, relative)

    def test_no_template_placeholder_survives(self):
        for page in self.pages.values():
            self.assertNotRegex(page, r"\{\{[A-Z_]+\}\}")


if __name__ == "__main__":
    unittest.main()
