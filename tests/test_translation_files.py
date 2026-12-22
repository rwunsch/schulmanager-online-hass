"""Translation files must not repeat a key: JSON keeps only the last one, silently."""
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "schulmanager_online"


def _no_duplicates(pairs):
    keys = [key for key, _ in pairs]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    if duplicates:
        raise ValueError(f"duplicate keys: {duplicates}")
    return dict(pairs)


class TranslationFileTests(unittest.TestCase):
    def test_no_duplicate_keys(self):
        files = [ROOT / "strings.json", *sorted((ROOT / "translations").glob("*.json"))]
        for path in files:
            with self.subTest(file=path.name):
                json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)

    def test_english_and_german_name_every_entity(self):
        names = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))["entity"]
        for lang in ("en", "de"):
            entity = json.loads((ROOT / "translations" / f"{lang}.json").read_text(encoding="utf-8"))["entity"]
            for platform, keys in names.items():
                with self.subTest(lang=lang, platform=platform):
                    self.assertEqual(set(keys), set(entity.get(platform, {})))


if __name__ == "__main__":
    unittest.main()
