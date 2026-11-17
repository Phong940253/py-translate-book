"""Guards that are still in place after the HTML tag-equality check was removed.

``_is_html_tag_missing`` is the only structural guard left in the chunk
pipeline (plus the paragraph-completeness ratio): it rejects an answer that
drops *every* tag while the source has some. The tag-sequence comparison
(``_has_html_structure_mismatch``) is gone -- it rejected valid translations
whenever the model merged or re-wrapped paragraphs, and segment mode makes it
unnecessary by construction.

The ``_repair_bare_p_close`` cases stay because they document the mangling a
model produces when it writes ``.”p>`` instead of ``.”</p>``.

Run with: python -m unittest tests.test_html_tag_missing -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from translator.translator import Translator


class TestHtmlTagMissing(unittest.TestCase):
    def test_source_tag_output_none(self):
        self.assertTrue(Translator._is_html_tag_missing("<p>x</p>", "x"))

    def test_both_have_tags(self):
        self.assertFalse(Translator._is_html_tag_missing("<p>x</p>", "<div>y</div>"))

    def test_both_tagless(self):
        self.assertFalse(Translator._is_html_tag_missing("x", "y"))

    def test_output_has_more_tags_ok(self):
        # Only checks that the *source* tag is not lost; extra tags are fine here.
        self.assertFalse(Translator._is_html_tag_missing("<p>x</p>",
                                                          "<p>x</p><div>y</div>"))


class TestBarePCloseRepair(unittest.TestCase):
    SRC = '<p>“Hi.”</p><p>Second paragraph.</p>'

    def test_raw_form_repaired(self):
        from translator.translator import _repair_bare_p_close

        out = '<p>“Chào.”p><p>Đoạn hai.</p>'
        self.assertEqual(
            _repair_bare_p_close(self.SRC, out),
            '<p>“Chào.”</p><p>Đoạn hai.</p>')

    def test_entity_form_repaired(self):
        from translator.translator import _repair_bare_p_close

        out = '<p>“Chào.”p&gt;<p>Đoạn hai.</p>'
        self.assertEqual(
            _repair_bare_p_close(self.SRC, out),
            '<p>“Chào.”</p><p>Đoạn hai.</p>')

    def test_mangled_closer_at_chunk_end_repaired(self):
        from translator.translator import _repair_bare_p_close

        out = '<p>Đoạn cuối cùng.”p>'
        self.assertEqual(
            _repair_bare_p_close(self.SRC, out),
            '<p>Đoạn cuối cùng.”</p>')

    def test_open_and_close_tags_untouched(self):
        from translator.translator import _repair_bare_p_close

        out = '<p>a</p><p>b</p>'
        self.assertEqual(_repair_bare_p_close(self.SRC, out), out)

    def test_escaped_literal_tag_text_untouched(self):
        # "&lt;p&gt;" is source text, not a mangled closer (lookbehind on ";").
        from translator.translator import _repair_bare_p_close

        out = '<p>&lt;p&gt; là văn bản&lt;/p&gt;</p>'
        self.assertEqual(_repair_bare_p_close(self.SRC, out), out)

    def test_paragraph_free_source_untouched(self):
        # No <p> in the source -> the letters "p>" are left alone.
        from translator.translator import _repair_bare_p_close

        out = 'Nhiệt độ 30p> bình thường'
        self.assertEqual(_repair_bare_p_close("plain source text", out), out)

    def test_normalize_model_output_repairs(self):
        out = Translator._normalize_model_output(
            '<p>“Chào.”p><p>Đoạn hai.</p>', self.SRC)
        self.assertEqual(out, '<p>“Chào.”</p><p>Đoạn hai.</p>')


if __name__ == "__main__":
    unittest.main(verbosity=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
