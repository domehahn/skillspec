"""Schemas and examples of the shared contracts: lockfile, DSSE envelope, skrun receipt v2, security event, skgate approval v1, payload types."""
import base64
import copy
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent


def schema(name):
    return json.loads((ROOT / "schemas" / name).read_text())


def example(name):
    p = ROOT / "examples" / name
    return yaml.safe_load(p.read_text()) if p.suffix in (".yaml", ".yml") else json.loads(p.read_text())


class Base(unittest.TestCase):
    SCHEMA = None

    def ok(self, doc, s=None):
        jsonschema.validate(doc, s or schema(self.SCHEMA))

    def bad(self, doc, s=None):
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(doc, s or schema(self.SCHEMA))


class AllSchemas(unittest.TestCase):
    def test_schemas_are_valid_2020_12(self):
        files = sorted((ROOT / "schemas").glob("*.schema.json"))
        self.assertGreaterEqual(len(files), 9)
        for f in files:
            with self.subTest(f.name):
                s = json.loads(f.read_text())
                self.assertEqual(s["$schema"], "https://json-schema.org/draft/2020-12/schema")
                jsonschema.Draft202012Validator.check_schema(s)
                for i, ex in enumerate(s.get("examples", [])):
                    with self.subTest(example=i):
                        jsonschema.validate(ex, s)

    def test_examples(self):
        cases = [
            ("skill.yaml", "skill.schema.json"),
            ("hook.yaml", "skill.schema.json"),
            ("package/skill.yaml", "skill.schema.json"),
            ("agent-skills.yaml", "agent-skills.schema.json"),
            ("agent-skills.lock.yaml", "agent-skills-lock.schema.json"),
            ("agent-skills.lock.v2.yaml", "agent-skills-lock.schema.json"),
            ("skrun-receipt-v2.json", "skrun-receipt-v2.schema.json"),
            ("skrun-receipt-v2.dsse.json", "dsse-envelope.schema.json"),
            ("security-event-drift.json", "security-event-v1.schema.json"),
            ("skgate-approval-v1.json", "skgate-approval-v1.schema.json"),
        ]
        for data, s in cases:
            with self.subTest(data):
                jsonschema.validate(example(data), schema(s))


class ArtifactKind(Base):
    """docs/artifact-kinds.md: `skill` is the default, `hook` is explicit and carries the hook contract; neither is accepted as the other."""
    SCHEMA = "skill.schema.json"
    HOOK = {"events": ["PreToolUse"], "input_contracts": ["PreToolUse/v1"], "output_contract": "hook-decision/v1", "command": ["bin/hook"],
            "timeout_seconds": 30}

    def skill(self, **kw):
        d = {"name": "my-skill", "version": "1.0.0", "description": "x", "compatible_with": ["generic"], "entrypoint": "SKILL.md"}
        d.update(kw)
        return {k: v for k, v in d.items() if v is not None}

    def test_a_skill_without_kind_stays_valid_and_explicit_skill_is_the_same(self):
        self.ok(self.skill())
        self.ok(self.skill(kind="skill"))
        self.ok(example("skill.yaml"))
        self.assertNotIn("kind", example("skill.yaml"))               # existing packages do not change

    def test_hook_example_and_contract(self):
        self.ok(example("hook.yaml"))
        self.ok(self.skill(kind="hook", hook=self.HOOK))

    def test_kind_confusion_is_refused_in_both_directions(self):
        self.bad(self.skill(kind="hook"))                             # a hook without its contract
        self.bad(self.skill(hook=self.HOOK))                          # a hook contract in a package that is a skill by default
        self.bad(self.skill(kind="skill", hook=self.HOOK))            # ... or by declaration
        for k in ("Hook", "hooks", "plugin", "", "skill-package"):
            self.bad(self.skill(kind=k))
            self.bad(self.skill(kind=k, hook=self.HOOK))

    def test_hook_contract_members_are_all_required_and_bounded(self):
        for missing in self.HOOK:
            self.bad(self.skill(kind="hook", hook={k: v for k, v in self.HOOK.items() if k != missing}))
        bad = [("events", []), ("events", ["PreToolUse", "PreToolUse"]), ("events", ["pre tool"]), ("events", ["1st"]),
               ("input_contracts", []), ("input_contracts", ["PreToolUse"]), ("input_contracts", ["PreToolUse/v0"]),
               ("output_contract", "hook-decision"), ("output_contract", ""), ("command", []), ("command", [""]), ("command", "bin/hook"),
               ("timeout_seconds", 0), ("timeout_seconds", 3601), ("timeout_seconds", "30"), ("timeout_seconds", 1.5)]
        for member, value in bad:
            with self.subTest(member=member, value=value):
                self.bad(self.skill(kind="hook", hook={**self.HOOK, member: value}))
        self.bad(self.skill(kind="hook", hook={**self.HOOK, "secret_refs": {"A": "b"}}))   # the contract grants nothing: no extra members
        for ok in (1, 3600):
            self.ok(self.skill(kind="hook", hook={**self.HOOK, "timeout_seconds": ok}))

    def test_the_spec_names_every_carrier_of_the_kind(self):
        doc = (ROOT / "docs" / "artifact-kinds.md").read_text()
        for needle in ("subject.artifact_type", "hook-package", "skill-package", "artifact_kind", "--artifact-kind",
                       "SKGATE-ARTIFACT-KIND-MISMATCH", "SKGATE-ARTIFACT-KIND-NOT-ADMITTED"):
            self.assertIn(needle, doc)
        self.assertNotIn("kind", schema("package-manifest.schema.json")["properties"])     # one source of the kind: skill.yaml


class PackageManifest(Base):
    SCHEMA = "package-manifest.schema.json"
    DOC = {"spec_version": 1, "name": "my-skill", "namespace": "default", "version": "1.1.0-rc.1", "package_type": "zip",
           "files": ["CHANGELOG.md", "SKILL.md", "VERSION", "checksums.txt", "manifest.json", "skill.yaml"]}

    def test_what_skpm_writes_is_valid_without_sha256(self):
        # manifest.json sits inside the archive and cannot carry the digest of that archive (regression: sha256 was required)
        self.ok(self.DOC)

    def test_a_pre_release_version_is_valid_and_malformed_versions_are_not(self):
        for v in ("1.0.0", "1.1.0-rc.1", "1.0.0-alpha.beta.1"):
            self.ok({**self.DOC, "version": v})
        for v in ("1.0.0-", "1.0.0-01", "1.0", "v1.0.0"):
            self.bad({**self.DOC, "version": v})

    def test_files_stay_required_and_sha256_keeps_its_format_when_present(self):
        self.bad({k: v for k, v in self.DOC.items() if k != "files"})
        self.bad({**self.DOC, "files": []})
        self.ok({**self.DOC, "sha256": "a" * 64})
        self.bad({**self.DOC, "sha256": "sha256:" + "a" * 64})


class Lockfile(Base):
    SCHEMA = "agent-skills-lock.schema.json"
    TD = "sha256:0dc5d8a2fb332ca98a49a9d5ec09d1bf0c87a6e85a9c9ebac74e35ffdb6f45c8"

    def entry(self, **kw):
        e = {"name": "my-skill", "version": "1.0.0", "source": "reg", "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}
        e.update(kw)
        return e

    def test_v1_without_tree_digest_still_valid(self):
        self.ok({"version": 1, "skills": [self.entry()]})

    def test_v1_with_tree_digest_valid(self):
        self.ok({"version": 1, "skills": [self.entry(tree_digest=self.TD)]})

    def test_v2_requires_tree_digest_in_every_entry(self):
        self.ok({"version": 2, "skills": [self.entry(tree_digest=self.TD)]})
        self.bad({"version": 2, "skills": [self.entry()]})
        self.bad({"version": 2, "skills": [self.entry(tree_digest=self.TD), self.entry(name="other")]})

    def test_tree_digest_format(self):
        for bad in (self.TD[7:], self.TD.upper(), "SHA256:" + self.TD[7:], self.TD[:-1], self.TD + "0", "sha512:" + self.TD[7:], "sha256:" + "g" * 64):
            with self.subTest(bad):
                self.bad({"version": 2, "skills": [self.entry(tree_digest=bad)]})
                self.bad({"version": 1, "skills": [self.entry(tree_digest=bad)]})

    def test_unknown_versions_refused(self):
        for v in (0, 3, "2"):
            with self.subTest(v):
                self.bad({"version": v, "skills": [self.entry(tree_digest=self.TD)]})

    def test_package_digest_stays_bare_hex(self):
        self.bad({"version": 2, "skills": [self.entry(sha256="sha256:" + "a" * 64, tree_digest=self.TD)]})


class ReceiptV2(Base):
    SCHEMA = "skrun-receipt-v2.schema.json"

    def setUp(self):
        self.r = example("skrun-receipt-v2.json")

    def mut(self, **kw):
        r = copy.deepcopy(self.r)
        for k, v in kw.items():
            if v is None:
                r.pop(k, None)
            else:
                r[k] = v
        return r

    def test_example(self):
        self.ok(self.r)

    def test_d2_fields_required(self):
        for f in ("key_id", "package_digest", "tree_digest", "environment", "tenant", "trace_parent", "started_at", "finished_at",
                  "exit_code", "result", "decision_id"):
            with self.subTest(f):
                self.bad(self.mut(**{f: None}))

    def test_no_raw_output(self):
        self.bad(self.mut(stdout="secret"))
        self.bad(self.mut(stderr="secret"))

    def test_abort_consistency(self):
        self.bad(self.mut(aborted_at=None))
        self.bad(self.mut(abort_reason=None))
        self.bad(self.mut(abort_reason="because I said so"))
        self.bad(self.mut(result="SUCCESS", exit_code=0))  # still has aborted_at
        self.ok(self.mut(result="SUCCESS", exit_code=0, aborted_at=None, abort_reason=None))
        self.bad(self.mut(result="SUCCESS", exit_code=1, aborted_at=None, abort_reason=None))

    def test_timeout_consistency(self):
        base = dict(aborted_at=None, abort_reason=None)
        self.ok(self.mut(result="TIMED_OUT", timed_out=True, exit_code=-1, **base))
        self.bad(self.mut(result="TIMED_OUT", timed_out=False, exit_code=-1, **base))
        self.bad(self.mut(result="FAILED", timed_out=True, exit_code=1, **base))

    def test_modes(self):
        self.bad(self.mut(authorization_id=None))  # production needs the execution authorization
        ev = self.mut(mode="evaluation", authorization_id=None)
        self.bad(ev)
        ev.update(evaluation_authorization_id="eval-1", evaluation_authorization_digest="sha256:" + "1" * 64)
        self.ok(ev)
        self.bad(self.mut(mode="production"))
        self.bad(self.mut(evaluation_authorization_id="eval-1"))  # production receipt naming an evaluation authorization

    def test_formats(self):
        self.bad(self.mut(schema_version="1.0.0"))
        self.bad(self.mut(tree_digest="0dc5d8a2"))
        self.bad(self.mut(trace_parent="00-00000000000000000000000000000000-00f067aa0ba902b7-01"))
        self.bad(self.mut(started_at="2026-12-18T10:15:00+02:00"))
        self.bad(self.mut(exit_code=256))


class Envelope(Base):
    SCHEMA = "dsse-envelope.schema.json"
    TYPE = "application/vnd.skrun.receipt.v2+json"

    def setUp(self):
        self.env = example("skrun-receipt-v2.dsse.json")
        self.payload = base64.b64decode(self.env["payload"])

    @staticmethod
    def pae(t: str, body: bytes) -> bytes:
        return b"DSSEv1 %d %s %d %s" % (len(t), t.encode(), len(body), body)

    def test_envelope_and_payload(self):
        self.ok(self.env)
        self.assertEqual(self.env["payloadType"], self.TYPE)
        receipt = json.loads(self.payload)
        jsonschema.validate(receipt, schema("skrun-receipt-v2.schema.json"))
        self.assertEqual(receipt["key_id"], self.env["signatures"][0]["keyid"])

    def test_envelope_shape(self):
        e = copy.deepcopy(self.env)
        e["signatures"] = []
        self.bad(e)
        e = copy.deepcopy(self.env)
        del e["signatures"][0]["keyid"]
        self.bad(e)
        e = copy.deepcopy(self.env)
        e["signatures"][0]["sig"] = "c2lnbmF0dXJl"
        self.bad(e)

    def test_signature(self):
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        except ImportError:
            self.skipTest("cryptography not installed")
        import hashlib
        # Example key: derived from a public, documented string. It is not a secret and must never be trusted anywhere.
        key = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"skillspec example receipt key - NOT A SECRET, NEVER TRUST").digest())
        pub = key.public_key()
        sig = base64.b64decode(self.env["signatures"][0]["sig"])
        pub.verify(sig, self.pae(self.TYPE, self.payload))
        with self.assertRaises(InvalidSignature):
            pub.verify(sig, self.pae("application/vnd.skrun.receipt.v1+json", self.payload))  # payloadType is signed
        with self.assertRaises(InvalidSignature):
            pub.verify(sig, self.pae(self.TYPE, self.payload.replace(b"ABORTED", b"SUCCESS")))


class SecurityEvent(Base):
    SCHEMA = "security-event-v1.schema.json"
    # The ingest rules of ADP adp/security_center.py (SOURCES, EVENT_ID, SUBJECT, iam.PROJECT_KEY, MAX_BODY, normalize()).
    ADP_SOURCES = {
        "skgate": {"admission_denied", "skill_revoked"}, "skil": {"lint_blocked"}, "skeval": {"evaluation_failed"},
        "skwatch": {"drift_detected", "skill_revoked"}, "skvault": {"unauthorized_access", "credential_revoked"},
    }

    def setUp(self):
        self.ev = example("security-event-drift.json")

    def adp_normalize(self, source: str, body: dict):
        """A port of adp.security_center.normalize: raises ValueError where ADP answers 4xx."""
        raw = json.dumps(body).encode()
        if len(raw) > 16384:
            raise ValueError("413")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", str(body.get("id"))):
            raise ValueError("id")
        if body.get("kind") not in self.ADP_SOURCES[source]:
            raise ValueError("kind")
        if body.get("severity") not in ("INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("severity")
        if body.get("project") is not None and not re.fullmatch(r"[a-z][a-z0-9-]{0,40}[a-z0-9]", body["project"]):
            raise ValueError("project")
        if body.get("subject") is not None and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", body["subject"]):
            raise ValueError("subject")
        occurred = datetime.fromisoformat(str(body.get("occurred")).replace("Z", "+00:00"))
        if occurred.tzinfo is None or occurred > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("occurred")

    def test_example_is_accepted_by_adp_rules(self):
        self.ok(self.ev)
        self.adp_normalize(self.ev["source"], self.ev)

    def test_schema_kinds_equal_adp_kinds(self):
        s = schema(self.SCHEMA)
        self.assertEqual(set(s["properties"]["source"]["enum"]), set(self.ADP_SOURCES))
        self.assertEqual(set(s["properties"]["kind"]["enum"]), set().union(*self.ADP_SOURCES.values()))
        for rule in s["allOf"]:
            src = rule["if"]["properties"].get("source", {}).get("const")
            if src:
                self.assertEqual(set(rule["then"]["properties"]["kind"]["enum"]), self.ADP_SOURCES[src], src)

    def test_every_schema_valid_event_passes_adp(self):
        for src, kinds in self.ADP_SOURCES.items():
            for kind in kinds:
                ev = {"schema": "skillchain.security-event/v1", "id": f"{src}-1", "source": src, "kind": kind, "severity": "WARNING",
                      "occurred": "2026-12-01T10:00:00+01:00", "subject": "sha256:" + "a" * 64}
                if kind == "drift_detected":
                    ev.update(tree_digest="sha256:" + "b" * 64, expected_tree_digest="sha256:" + "c" * 64)
                with self.subTest(src=src, kind=kind):
                    self.ok(ev)
                    self.adp_normalize(src, ev)

    def test_refusals(self):
        def m(**kw):
            e = copy.deepcopy(self.ev)
            for k, v in kw.items():
                if v is None:
                    e.pop(k, None)
                else:
                    e[k] = v
            return e
        self.bad(m(kind="lint_blocked"))                       # not declared for skwatch
        self.bad(m(kind="drift"))                              # the old skwatch.event/v1 kind
        self.bad(m(expected_tree_digest=None))                 # drift names what was expected
        self.bad(m(message="free text"))                       # no free text
        self.bad(m(occurred="2026-12-18T10:20:00"))           # naive time
        self.bad(m(subject="user@example.com"))                # addresses are not ids
        self.bad(m(project="Payments"))
        self.bad(m(severity="HIGH"))
        old = {"schema": "skwatch.event/v1", "event_id": "x", "kind": "drift", "timestamp": "2026-12-18T10:20:00Z"}
        self.bad(old)
        with self.assertRaises((ValueError, KeyError)):
            self.adp_normalize("skwatch", old)


class Approval(Base):
    SCHEMA = "skgate-approval-v1.schema.json"

    def test_example_and_strictness(self):
        ap = example("skgate-approval-v1.json")
        self.ok(ap)
        for f in list(ap):
            with self.subTest(missing=f):
                bad = dict(ap)
                del bad[f]
                self.bad(bad)
        self.bad(dict(ap, approver="alice"))  # the approver is the signing key, never a payload field
        self.bad(dict(ap, subject_digest="b875cc1f"))

    def test_fields_match_skgate_struct(self):
        # skgate internal/admission/approval.go ApprovalPayload json tags (decoded with DisallowUnknownFields)
        want = {"approval_id", "subject_digest", "environment", "capability", "policy_digest", "approved_at", "expires_at"}
        s = schema(self.SCHEMA)
        self.assertEqual(set(s["properties"]), want)
        self.assertEqual(set(s["required"]), want)


class PayloadTypes(unittest.TestCase):
    def test_registry_lists_every_type_used_here(self):
        doc = (ROOT / "docs" / "payload-types.md").read_text()
        registered = re.findall(r"^\| `(application/vnd\.[a-z0-9.+-]+)` \|", doc, re.M)
        self.assertEqual(len(registered), len(set(registered)), "duplicate registry rows")
        used = set()
        for f in list((ROOT / "schemas").glob("*.json")) + list((ROOT / "examples").glob("*.json")):
            used |= set(re.findall(r"application/vnd\.(?:skrun|skgate|skil|skeval|skwatch|skillchain|adp|skdesk)\.[a-z0-9.-]+\+json", f.read_text()))
        self.assertTrue(used)
        self.assertLessEqual(used, set(registered))
        for t in ("application/vnd.skrun.receipt.v2+json", "application/vnd.skgate.approval.v1+json", "application/vnd.skil.security-evidence.v1+json",
                  "application/vnd.skeval.verified-evaluation.v1+json", "application/vnd.skgate.decision.v1+json", "application/vnd.in-toto+json",
                  "application/vnd.skillchain.security-event.v1+json", "application/vnd.skrun.receipt.v1+json"):
            self.assertIn(t, registered)


if __name__ == "__main__":
    unittest.main()
