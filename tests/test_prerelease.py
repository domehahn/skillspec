"""Pre-release contract (docs/prerelease.md): the vectors are valid and the reference implementation passes every one."""
import json
import sys
import unittest
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import prerelease as pr  # noqa: E402

DOC = json.loads((ROOT / "vectors" / "prerelease-admission.json").read_text())


class Vectors(unittest.TestCase):
    def test_schema(self):
        jsonschema.validate(DOC, json.loads((ROOT / "schemas" / "prerelease-admission-vectors.schema.json").read_text()))

    def test_reference_passes_every_vector(self):
        for v in DOC["vectors"]:
            with self.subTest(v["name"]):
                got = pr.admit(v["version"], v["environment"], v["authorized"], v["production_mode"], v.get("signed_version"),
                               v.get("require_signed_version", False))
                self.assertEqual(got, v["expect"])

    def test_every_reason_code_is_covered(self):
        codes = set(json.loads((ROOT / "schemas" / "prerelease-admission-vectors.schema.json").read_text())
                    ["properties"]["vectors"]["items"]["properties"]["expect"]["enum"])
        self.assertEqual({v["expect"] for v in DOC["vectors"]}, codes)

    def test_production_names_match_doc_and_reference(self):
        self.assertEqual(tuple(DOC["production_names"]), pr.PRODUCTION_NAMES)
        text = (ROOT / "docs" / "prerelease.md").read_text()
        for name in pr.PRODUCTION_NAMES:
            self.assertIn(f"`{name}`", text)

    def test_reason_codes_are_documented(self):
        text = (ROOT / "docs" / "prerelease.md").read_text()
        for v in DOC["vectors"]:
            self.assertIn(f"`{v['expect']}`", text) if v["expect"] != "admit" else None

    def test_skill_schema_version_pattern_agrees(self):
        import re
        pattern = json.loads((ROOT / "schemas" / "skill.schema.json").read_text())["properties"]["version"]["pattern"]
        for v in DOC["vectors"]:
            if v["version"]:
                with self.subTest(v["version"]):
                    self.assertEqual(re.search(pattern, v["version"]) is not None, pr.classify(v["version"]) != "invalid")


if __name__ == "__main__":
    unittest.main()
