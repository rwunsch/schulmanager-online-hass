"""The homework switch controls the whole homework fetch; its label must say so."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import unittest

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components/schulmanager_online"
KEY = "include_homework"
# Both dialogs: the setup dialog's options step and the options flow.
DIALOGS = (("config", "step", "options"), ("options", "step", "init"))
OLD_LABEL_WORDS = ("kalender", "calendar", "calendrier", "calendario", "kalendarz", "календар", "kalenteri")


def _dialog_label(document: dict, path: tuple) -> str:
    node = document
    for part in path + ("data", KEY):
        node = node[part]
    return node


class HomeworkOptionLabelTests(unittest.TestCase):
    def documents(self):
        yield "strings.json", json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
        for path in sorted((COMPONENT / "translations").glob("*.json")):
            yield f"translations/{path.name}", json.loads(path.read_text(encoding="utf-8"))

    def test_german_label_in_both_dialogs(self):
        german = json.loads((COMPONENT / "translations/de.json").read_text(encoding="utf-8"))
        for dialog in DIALOGS:
            with self.subTest(dialog=dialog[0]):
                self.assertEqual(_dialog_label(german, dialog), "Hausaufgaben einbeziehen")

    def test_english_base_label_and_translation_in_both_dialogs(self):
        for name, document in self.documents():
            if name not in ("strings.json", "translations/en.json"):
                continue
            for dialog in DIALOGS:
                with self.subTest(file=name, dialog=dialog[0]):
                    self.assertEqual(_dialog_label(document, dialog), "Include homework")

    def test_no_translation_still_describes_a_calendar(self):
        for name, document in self.documents():
            for dialog in DIALOGS:
                with self.subTest(file=name, dialog=dialog[0]):
                    label = _dialog_label(document, dialog)
                    self.assertTrue(label.strip())
                    self.assertFalse(
                        any(word in label.lower() for word in OLD_LABEL_WORDS), label
                    )

    def test_both_dialogs_use_the_same_label_in_every_language(self):
        for name, document in self.documents():
            with self.subTest(file=name):
                self.assertEqual(
                    _dialog_label(document, DIALOGS[0]), _dialog_label(document, DIALOGS[1])
                )

    def test_option_key_and_defaults_are_unchanged(self):
        """The stored option key, its default and every reader keep working."""
        tree = ast.parse((COMPONENT / "config_flow.py").read_text(encoding="utf-8"))
        defaults = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "Optional" and node.args
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value == KEY):
                default = next(k.value for k in node.keywords if k.arg == "default")
                defaults.append(ast.unparse(default))
        # Setup dialog schema (True) and options flow (stored value, True when unset).
        self.assertEqual(sorted(defaults), ['True', "current_options.get('include_homework', True)"])
        for module in ("coordinator.py", "sensor.py", "calendar.py"):
            self.assertIn(f'.get("{KEY}", True)', (COMPONENT / module).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
