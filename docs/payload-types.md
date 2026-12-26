# DSSE payload types and key purposes (registry)

Status: **normative registry**. Every signed statement in the skill supply chain is a DSSE envelope
([`schemas/dsse-envelope.schema.json`](../schemas/dsse-envelope.schema.json)) with Ed25519 over `PAE(payloadType, payload)`, except the
legacy and transitional formats listed in §3. This page names each `payloadType`, which key purpose may sign it, and who verifies it.

Rules for every verifier:

1. Compare `payloadType` for exact equality with the **one** type expected at that point before decoding anything. A statement is never
   accepted under a type it was not signed with, because the type is inside PAE.
2. Select the key by `keyid` **and purpose**. A key has exactly one purpose, and the same key material MUST NOT appear under two purposes
   (skgate `attestation.go` enforces this). A valid signature by a key of the wrong purpose is a refusal.
3. Verify over the payload bytes received, then decode them strictly: unknown fields and duplicate JSON keys are refused, and the
   `schema`/`schema_version` member is checked.
4. A new incompatible payload is a new type (`…v2+json`). A type string is never reused with other content.

## 1. Key purposes

| purpose | holder (signer) | custody today → target (D8) | signs |
|---|---|---|---|
| `evidence-provider` | skil trusted signing service (TSS) | file / TSS hardened mode → OpenBao Transit (`TransitSigner` exists) | security evidence |
| `builder` | skil (`package`/provenance), SkillForge provenance | file → Transit | in-toto provenance statements |
| `ci-runner` | registered CI runner (skil TSS runner registry) | runner-local file | pipeline-run proofs presented to the TSS |
| `decision` | skgate | `--decision-key-file` (hex file) → Transit | decisions, status answers, execution authorizations, consumption results |
| `evaluation-authorizer` | skgate Evaluation Issuer | `--evaluation-authorizer-key-file`, distinct from the decision key → Transit | evaluation authorizations |
| `evaluation-runner` | skeval runner | file → Transit | evaluation records |
| `evaluation-verifier` | skeval independent verifier | file → Transit | verified evaluations |
| `approver` | a human approver, through skdesk or ADP | none today (skdesk cannot produce it) → per-person key in Transit or a hardware token | approvals |
| `trust-root` | offline root (key ceremony, HUM) | offline | the skgate trust registry |
| `receipt-signer` | skrun | `--sign-key-file` or **`SKRUN_SIGNING_KEY` env** (to be removed) → Transit | execution receipts |
| `event-signer` | skwatch (and other chain event producers) | none yet → file, then Transit | security events |
| `model-call` | ADP model gateway | ADP | model-call attestations |

Names in this table are the chain-wide vocabulary. skgate's `KeyUse.Purpose` values today are `evidence-provider`, `builder`, `approver` and
`evaluation-verifier`. The other purposes are enforced by configuration: separate flags and separate key lists. Each verifier MUST keep
them in separate trust lists.

## 2. Registered payload types

| payloadType | schema / struct | signer purpose | produced by | verified by | status |
|---|---|---|---|---|---|
| `application/vnd.skil.security-evidence.v1+json` | skil `internal/evidence/v1.go` (`SecurityEvidenceV1`; `subject.tree_digest` per [tree-digest.md](tree-digest.md)) | `evidence-provider` | skil TSS | skgate, skpm, SkillForge (PR #54), ADP `skgate_client` | in use |
| `application/vnd.in-toto+json` | in-toto Statement v1 (SLSA provenance) | `builder` | skil, SkillForge | skgate (builder keys), SkillForge, ADP `skillchain.verify_artifact`, skpm | in use |
| `application/vnd.skil.pipeline-run-proof.v1+json` | skil `internal/evidence/tss/tss.go` | `ci-runner` | CI runner | skil TSS | in use |
| `application/vnd.skil.pipeline-run-proof.v2+json` | skil `internal/evidence/tss/hardened.go` | `ci-runner` | CI runner | skil TSS (hardened mode) | in use |
| `application/vnd.skil.execution-authorization.v1+json` | skil `internal/receipt/authorization.go` | (skil-internal) | skil | skil | legacy, superseded by the skgate execution authorization |
| `application/vnd.skil.operation-receipt.v1+json` | skil `internal/receipt/authorization.go` | (skil-internal) | skil | skil | legacy |
| `application/vnd.skgate.decision.v1+json` | skgate `internal/contract/contract.go` (`skgate.decision/v1`), [DECISION_CONTRACT.md](https://github.com/domehahn/skgate/blob/main/docs/DECISION_CONTRACT.md) | `decision` | skgate | skrun, skpm, skeval, sktrace, ADP | in use |
| `application/vnd.skgate.status.v1+json` | skgate `internal/contract/authorization.go` (`skgate.status/v1`) | `decision` | skgate `GET /decisions/{id}/status` | skrun `gate.Monitor`, skpm, ADP | in use |
| `application/vnd.skgate.execution-authorization.v1+json` | skgate `internal/contract/authorization.go` (`skgate.execution-authorization/v1`) | `decision` | skgate | skrun, skvault `pkg/gateauth`, sktrace, ADP | in use |
| `application/vnd.skgate.consumption.v1+json` | skgate `internal/contract/authorization.go` (`skgate.consumption/v1`) | `decision` | skgate `…/consume` | skrun, skvault | in use |
| `application/vnd.skgate.approval.v1+json` | [`schemas/skgate-approval-v1.schema.json`](../schemas/skgate-approval-v1.schema.json) (reference copy of skgate `internal/admission/approval.go`) | `approver` | approver tooling: **skdesk must produce it** (WP11); ADP forwards it | skgate `verifyApproval` (SoD: signer ≠ requester) | in use (verifier); no production producer |
| `application/vnd.skgate.trust-registry.v1+json` | skgate `internal/trustbundle` | `trust-root` | offline root | skgate, skpm, skrun, skeval | in use (root ceremony pending) |
| `application/vnd.skgate.revocation-feed.v1+json` | (reserved) | `decision` | skgate | skvault, skwatch, SkillForge relay, ADP | **reserved**, not implemented. Revocations and quarantines are only readable through authenticated, unsigned `GET /api/v1/revocations` and `/quarantines`, plus the signed per-decision status. One signed feed is needed for skvault lease revocation (D5) |
| `application/vnd.skeval.evaluation-authorization.v1+json` | skeval `pkg/evalauth`, skgate `internal/api/evaluation.go` | `evaluation-authorizer` | skgate Evaluation Issuer | skeval runner, skrun `exec --evaluation` | in use |
| `application/vnd.skeval.evaluation-record.v1+json` | skeval `pkg/record` | `evaluation-runner` | skeval runner | skeval verifier, skgate | in use |
| `application/vnd.skeval.verified-evaluation.v1+json` | skeval `pkg/record` | `evaluation-verifier` | skeval verifier | skgate, skil (evidence) | in use |
| `application/vnd.adp.model-call.v1+json` | skeval `pkg/modelattest` | `model-call` | ADP | skeval, skgate (production adp-harness rule) | in use |
| `application/vnd.skrun.receipt.v1+json` | skil `internal/receipt/skrun.go` (`SKRunReceiptV1`) | — | **never emitted**: skrun v1 receipts are not DSSE (§3) | — | registered only so it is never reused; skil's struct does not match skrun's v1 receipt |
| `application/vnd.skrun.receipt.v2+json` | [`schemas/skrun-receipt-v2.schema.json`](../schemas/skrun-receipt-v2.schema.json) (decision D2) | `receipt-signer` | skrun (WP4) | sktrace (WP9), ADP | **specified**, to implement |
| `application/vnd.skillchain.security-event.v1+json` | [`schemas/security-event-v1.schema.json`](../schemas/security-event-v1.schema.json) | `event-signer` | skwatch (WP8); skgate, skil, skeval, skvault MAY use it | ADP Security Center (once it verifies signatures), SIEM | **specified**, to implement |
| `application/vnd.skwatch.event.v1+json` | skwatch `docs/DESIGN_WATCHER.md` (`skwatch.event/v1`) | — | — | — | **withdrawn before use**: its fields (`event_id`, `kind: drift`, `timestamp`) are refused by ADP's ingest (422). Use the security event type above |

Artifact kind ([artifact-kinds.md](artifact-kinds.md), decision D3): the security evidence carries the kind of the package in
`subject.artifact_type` (`skill-package`, `hook-package`). The decision (v1, v1.1) and the execution authorization carry the optional
member `artifact_kind`, present with the value `hook` for a hook and omitted for a skill. No payload type changes: a verifier that does
not know the member refuses the statement under rule 3, so it never treats a hook as a skill.

## 3. Signatures that are not DSSE (to be removed)

| what | format | replacement |
|---|---|---|
| skrun receipt v1 (`schema_version` `1.0.0`) | raw Ed25519 over Go `json.Marshal` of the struct, hex. No payloadType, no key id. Verified by sktrace `pkg/receipt` (golden receipt) | receipt v2 (D2). Verifiers accept v1 only for receipts issued before the cut-over and never as proof of a production execution after it |
| skdesk approvals | raw Ed25519 over `sha256(payload)` | `application/vnd.skgate.approval.v1+json` (WP11) |
| skil legacy `attest` / `package sign` (`attestation.json`, `package-signature.json`) | canonical JSON `builtin.ed25519`, required by ADP `skillchain.verify_artifact` | security evidence v1 + provenance (decision D9) |
| SkillForge `packaging.LocalSignature` | `sha256("skillforge-local-signer:"+digest)`. This is not a signature | removed (WP2) |

## 4. Receipt v2 (decision D2)

Envelope: DSSE, `payloadType` `application/vnd.skrun.receipt.v2+json`, exactly one signature by a `receipt-signer` key. Payload: see
[`schemas/skrun-receipt-v2.schema.json`](../schemas/skrun-receipt-v2.schema.json) and the example
[`examples/skrun-receipt-v2.dsse.json`](../examples/skrun-receipt-v2.dsse.json). The example is signed by a **published example key**, and
`tests/test_contracts.py` derives that key from a public string. Never trust it.

A verifier (sktrace, ADP) MUST check:

- the signature is valid for a `receipt-signer` key, `key_id` equals the signature `keyid`, and the key is valid at `finished_at` (not
  revoked, inside `not_before`/`not_after`);
- `package_digest`, `tree_digest`, `decision_id`, `environment` and `tenant` match the decision and the execution authorization
  (`authorization_id`) the run consumed, and the receipt's `tree_digest` equals the decision's `artifact_digest`;
- `mode` is absent before the receipt is taken as evidence of a production run;
- `result`, `aborted_at`, `abort_reason`, `timed_out` and `exit_code` are consistent (the schema states the relations).

skrun MUST refuse to run in production without a receipt key (finding 6). The receipt key MUST NOT come from an environment variable.

## 5. Security events

[`schemas/security-event-v1.schema.json`](../schemas/security-event-v1.schema.json) is the body ADP's Security Center accepts at
`POST /v1/security/events/{source}` (`adp/security_center.py` `normalize`):

- required: `id`, `kind`, `severity` and `occurred` with a zone;
- optional: `project`, and `subject`, which is the package digest for skill events;
- `kind` must be one declared for the source in ADP `SOURCES`. The schema encodes that table, and `tests/test_contracts.py` checks every
  schema-valid event against a port of ADP's rules.

The other members are digests and ids, kept by the producer and hashed by ADP (`body_sha256`). Free text is not allowed.

Mapping from the withdrawn `skwatch.event/v1`:

| `skwatch.event/v1` | `skillchain.security-event/v1` |
|---|---|
| `event_id` | `id` |
| `kind: drift` | `kind: drift_detected`, with `subject` = package digest, `tree_digest` (observed) and `expected_tree_digest` (admitted) |
| `timestamp` | `occurred` |

ADP does not declare these kinds yet, so the events cannot be sent today: `threat`, `resolved` and `inventory_unavailable`. They need new
kinds in ADP `SOURCES` (for example `threat_detected`, `inventory_unavailable`) and in this schema together. Until then skwatch MUST NOT map
them onto `drift_detected`.
