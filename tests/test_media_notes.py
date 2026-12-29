import unittest

from source import latex


class MediaNoteTest(unittest.TestCase):
    def test_note_starting_with_a_link(self):
        self.assertEqual(
            latex.format_media_note("https://records.example/scan%201#page_3\nCopied by Ada & Theo"),
            r"Link to source: \href{https://records.example/scan\%201\#page_3}{\nolinkurl{records.example}}"
            "\n" r"Copied by Ada \& Theo",
        )

    def test_multiple_links_in_text(self):
        self.assertEqual(
            latex.format_media_note("See (http://a.example/book_(1)) and https://b.example?id=2#scan."),
            r"See (\href{http://a.example/book_(1)}{\nolinkurl{a.example}}) and "
            r"\href{https://b.example?id=2\#scan}{\nolinkurl{b.example}}.",
        )

    def test_punctuation_and_brackets_stay_in_the_note(self):
        self.assertEqual(
            latex.format_media_note("https://a.example/entry. See [http://b.example/p] and <https://c.example/p!>."),
            r"Link to source: \href{https://a.example/entry}{\nolinkurl{a.example}}. "
            r"See {[}\href{http://b.example/p}{\nolinkurl{b.example}}{]} and "
            r"<\href{https://c.example/p!}{\nolinkurl{c.example}}>.",
        )

    def test_text_without_a_web_address(self):
        self.assertEqual(latex.format_media_note("The http protocol & 50%"), r"The http protocol \& 50\%")

    def test_standalone_source(self):
        self.assertEqual(
            latex.format_media_note("https://archive.example:8080/path!"),
            r"Link to source: \href{https://archive.example:8080/path!}{\nolinkurl{archive.example:8080}}",
        )
