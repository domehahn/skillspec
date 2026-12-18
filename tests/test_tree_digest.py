"""Tree digest: reference implementation, vector file and the normative relations of docs/tree-digest.md."""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import gen_tree_digest_vectors as gen  # noqa: E402
import treedigest as td  # noqa: E402

VECTORS = json.loads((ROOT / "vectors" / "tree-digest.json").read_text())
# Pinned independently of every implementation: skil internal/artifact/treedigest_test.go, skrun internal/artifact/treedigest_golden_test.go.
GOLDEN = "sha256:0dc5d8a2fb332ca98a49a9d5ec09d1bf0c87a6e85a9c9ebac74e35ffdb6f45c8"


class Framing(unittest.TestCase):
    def test_golden_vector(self):
        self.assertEqual(td.frame(gen.GOLDEN_TREE), GOLDEN)
        self.assertEqual(VECTORS["golden_digest"], GOLDEN)

    def test_framing_bytes(self):
        # the framing written out by hand for one file
        import hashlib
        want = "sha256:" + hashlib.sha256(b"path\x00SKILL.md\x00# s\n\x00end\x00").hexdigest()
        self.assertEqual(td.frame([("SKILL.md", b"# s\n")]), want)

    def test_order_is_utf8_bytewise(self):
        a = td.frame([("\uff61", b"1"), ("\U0001F600", b"2")])
        b = td.frame([("\U0001F600", b"2"), ("\uff61", b"1")])
        self.assertEqual(a, b)

    def test_unframed_collision_is_avoided(self):
        self.assertNotEqual(td.frame([("ab", b"")]), td.frame([("a", b"b")]))


class Vectors(unittest.TestCase):
    def test_schema(self):
        import jsonschema
        schema = json.loads((ROOT / "schemas" / "tree-digest-vectors.schema.json").read_text())
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(VECTORS, schema)

    def test_every_vector_matches_the_reference_implementation(self):
        for v in VECTORS["vectors"]:
            with self.subTest(v["id"]):
                self.assertEqual(gen.evaluate(v), v["expect"])

    def test_ids_unique_and_codes_known(self):
        ids = [v["id"] for v in VECTORS["vectors"]]
        self.assertEqual(len(ids), len(set(ids)))
        for v in VECTORS["vectors"]:
            if "refusal" in v["expect"]:
                self.assertIn(v["expect"]["refusal"], VECTORS["refusal_codes"])

    def test_every_refusal_code_is_exercised(self):
        used = {v["expect"]["refusal"] for v in VECTORS["vectors"] if "refusal" in v["expect"]}
        self.assertEqual(set(VECTORS["refusal_codes"]) - used, {"unsupported_format"})  # covered by Refusals.test_unsupported_format

    def test_golden_in_every_container(self):
        golden = [v for v in VECTORS["vectors"] if v["expect"] == {"digest": GOLDEN}]
        self.assertEqual({v["form"] for v in golden}, {"tree", "tgz", "zip"})
        self.assertGreaterEqual(len(golden), 10)

    def test_relations(self):
        e = {v["id"]: v["expect"] for v in VECTORS["vectors"]}
        self.assertNotEqual(e["unicode-nfc-only"], e["unicode-nfd-only"])  # no normalization
        self.assertNotEqual(e["framing-boundary-1"], e["framing-boundary-2"])
        self.assertEqual(e["root-stripped-once"], e["root-stripped-equals-flat"])
        self.assertEqual(e["directory-empty-subdir-ignored"], e["directory-no-empty-subdir"])
        self.assertNotEqual(e["root-not-stripped-lowercase-skill-md"].get("digest"), None)

    def test_committed_file_is_current(self):
        self.assertEqual(gen.check(), 0)


class Rules(unittest.TestCase):
    def test_clean(self):
        c = td.clean_member_path
        self.assertEqual(c("./a//b/./c", directory=False), "a/b/c")
        self.assertEqual(c("./", directory=True), "")
        for bad in ("../a", "a/../b", "/a", "a\\b", "C:/a", "a\nb", "a\x00b", "a/", ".", ""):
            with self.subTest(bad), self.assertRaises(td.Refused):
                c(bad, directory=False)

    def test_collision_key(self):
        self.assertEqual(td.collision_key("\u0130.md"), td.collision_key("i.md"))
        self.assertEqual(td.collision_key("cafe\u0301"), td.collision_key("CAF\u00c9"))
        self.assertNotEqual(td.collision_key("a"), td.collision_key("b"))


class Refusals(unittest.TestCase):
    def test_unsupported_format(self):
        with self.assertRaises(td.Refused) as cm:
            td.digest_archive("package.rar", b"Rar!")
        self.assertEqual(cm.exception.code, "unsupported_format")

    def test_root_symlink_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            real.mkdir()
            (real / "SKILL.md").write_text("x")
            link = Path(tmp) / "link"
            os.symlink(real, link)
            self.assertEqual(td.digest_directory(real), td.frame([("SKILL.md", b"x")]))
            with self.assertRaises(td.Refused) as cm:
                td.digest_directory(link)
            self.assertEqual(cm.exception.code, "non_regular")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs mkfifo")
    def test_fifo_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "SKILL.md").write_text("x")
            os.mkfifo(Path(tmp) / "pipe")
            with self.assertRaises(td.Refused) as cm:
                td.digest_directory(tmp)
            self.assertEqual(cm.exception.code, "non_regular")

    def test_archive_size_limit(self):
        data = base64.b64decode(next(v for v in VECTORS["vectors"] if v["id"] == "golden-tgz-flat")["archive_b64"])
        with self.assertRaises(td.Refused) as cm:
            td.digest_tgz(data, td.Limits(max_archive_bytes=len(data) - 1))
        self.assertEqual(cm.exception.code, "limit_exceeded")
        self.assertEqual(td.digest_tgz(data, td.Limits(max_archive_bytes=len(data))), GOLDEN)


if __name__ == "__main__":
    unittest.main()
