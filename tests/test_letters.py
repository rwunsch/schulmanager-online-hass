"""Parent letter helpers: plain text, event fields, merged details (synthetic, offline)."""
import importlib.util
from pathlib import Path
import unittest

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "schulmanager_online"
spec = importlib.util.spec_from_file_location("letters", COMPONENT / "letters.py")
letters = importlib.util.module_from_spec(spec)
spec.loader.exec_module(letters)


class PlainTextTests(unittest.TestCase):
    def test_html_becomes_readable_text(self):
        html = "<p>Liebe Eltern,</p><p>am <b>12.&nbsp;Januar</b> ist Wandertag.</p><ul><li>Brotzeit</li><li>Regenjacke</li></ul>"
        self.assertEqual(
            letters.plain_text(html),
            "Liebe Eltern,\n\nam 12. Januar ist Wandertag.\n\n- Brotzeit\n- Regenjacke",
        )

    def test_scripts_and_styles_are_dropped(self):
        self.assertEqual(letters.plain_text("<style>p{}</style><script>x()</script>Text"), "Text")

    def test_plain_text_is_kept(self):
        self.assertEqual(letters.plain_text("Nur Text\nzweite Zeile"), "Nur Text\nzweite Zeile")

    def test_empty_or_missing_text_is_none(self):
        for value in (None, "", "   ", "<p></p>", 42, ["x"]):
            self.assertIsNone(letters.plain_text(value))


class LetterDataTests(unittest.TestCase):
    LETTER = {
        "id": 7, "title": "Wandertag", "sentDate": "2027-01-11T08:00:00",
        "answerDeadline": "2027-01-15", "attachments": [{"id": 1}, {"id": 2}],
        "text": "<p>Hallo</p>",
        "studentStatuses": [{"student": {"firstname": "Anna", "lastname": "Test"}}],
    }

    def test_event_data_has_no_text_and_no_names(self):
        data = letters.letter_event_data(1, self.LETTER)
        self.assertEqual(data, {
            "institution_id": 1, "letter_id": 7, "title": "Wandertag",
            "sent": "2027-01-11T08:00:00", "answer_deadline": "2027-01-15", "attachments": 2,
        })
        self.assertNotIn("Anna", repr(data))
        self.assertNotIn("Hallo", repr(data))

    def test_key_needs_an_id(self):
        self.assertEqual(letters.letter_key(1, {"id": 7}), "1_7")
        self.assertIsNone(letters.letter_key(1, {"title": "x"}))
        self.assertIsNone(letters.letter_key(1, "x"))

    def test_details_merge_list_and_widget_entries(self):
        listed = {"id": 7, "title": "Wandertag", "sentDate": "2027-01-11"}
        widget = {"id": 7, "title": "", "text": "<p>Hallo</p>", "answerDeadline": "2027-01-15"}
        details = letters.letter_details(1, [listed, widget])
        self.assertEqual(details["title"], "Wandertag")
        self.assertEqual(details["text"], "Hallo")
        self.assertEqual(details["answer_deadline"], "2027-01-15")
        self.assertFalse(details["text_truncated"])
        self.assertNotIn("studentStatuses", details)

    def test_details_without_text(self):
        details = letters.letter_details(1, [{"id": 7, "title": "Wandertag"}])
        self.assertIsNone(details["text"])
        self.assertFalse(details["text_truncated"])

    def test_long_text_is_cut_and_marked(self):
        details = letters.letter_details(1, [{"id": 7, "text": "a" * (letters.MAX_TEXT_LENGTH + 5)}])
        self.assertEqual(len(details["text"]), letters.MAX_TEXT_LENGTH)
        self.assertTrue(details["text_truncated"])


if __name__ == "__main__":
    unittest.main()
