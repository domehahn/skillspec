# Architecture decisions recorded in skillspec

Maintainer decisions that shape the shared contracts. Each entry names the decision, the options that were considered and what follows from
it.

## D1. The tree digest is a specification plus shared vectors, not shared code

- **Decided:** a normative spec ([tree-digest.md](tree-digest.md)) plus a shared vector file ([`vectors/tree-digest.json`](../vectors/tree-digest.json))
  in skillspec. Each repository implements the digest itself and pins a copy of the vectors in its own tests.
- **Rejected:** one Go package in sklib imported by skil, skrun, skeval, skwatch, skpm and SkillForge, plus a Python port in ADP. The repos
  deliberately share no code (skil `treedigest.go`). A shared package would also leave ADP's Python unpinned.
- **Consequences:**
  - The strict archive rules (refusals, cleaning, zip support) are part of the contract.
  - Where today's implementations disagree, the spec takes the safest rule (tree-digest.md §9), and every implementation must add those
    refusals. No digest of an accepted package changes, so the golden vector `sha256:0dc5d8a2…45c8` stays valid.
  - skillspec holds a small reference implementation (`tools/treedigest.py`) only to generate and self-check the vectors (`make validate`).
- **Repos that must change:** skil, skrun, skwatch, skeval, skpm, ADP, SkillForge. They pin the vectors; skgate, sktrace and skvault
  enforce the format. Details: tree-digest.md §9.

## D2. Execution receipts move to DSSE, version 2

- **Decided:** skrun receipts become DSSE envelopes with `payloadType` `application/vnd.skrun.receipt.v2+json`, signed by a
  `receipt-signer` key. The payload carries:
  - `key_id`;
  - `package_digest` and `tree_digest`;
  - `environment` and `tenant`;
  - `trace_parent`;
  - `started_at`, `finished_at` and `aborted_at`;
  - the exit status (`result`, `exit_code`, `timed_out`);
  - `decision_id`.
- **Rejected:** keeping raw Ed25519 over Go `json.Marshal` (v1). It has no payloadType, no key id, and its signed bytes are a
  re-serialization that depends on the struct definition.
- **Consequences:**
  - Schema: [`schemas/skrun-receipt-v2.schema.json`](../schemas/skrun-receipt-v2.schema.json). Registry entry and verifier checklist:
    [payload-types.md](payload-types.md) §4.
  - sktrace's v1 golden receipt is no longer the contract for new receipts. sktrace and ADP verify v2.
  - v1 is accepted only for receipts issued before the cut-over, and never as proof of a production run after it.
  - skrun refuses production runs without a receipt key, and the key does not come from an environment variable.
- **Repos that must change:** skrun (WP4), sktrace (WP9), ADP (WP13a), and skil, whose `SKRunReceiptV1` model has never matched skrun.

## D3. Hooks are an artifact kind of their own

- **Decided (operator decision 2026-12-25):** the supply chain knows the artifact kinds `skill` and `hook`. A hook package declares
  `kind: hook` and its hook contract (events, input and output contracts, command, timeout) in `skill.yaml`. The kind is signed into the
  security evidence (`subject.artifact_type`), into the admission decision and into the execution authorization (`artifact_kind`), and
  skrun refuses a kind mismatch. Normative text: [artifact-kinds.md](artifact-kinds.md).
- **Rejected:**
  - Keeping hooks as `kind: skill` packages bound only by digest in the consumer's hook manifest. Nothing in the chain could then tell an
    authorization to read instructions from an authorization to execute a program.
  - A second package format (SkillForge `artifact.yaml`) for hooks. skpm, skil, skgate and skrun work on one package layout and one
    tree digest.
  - New payload types for hook decisions and authorizations. The kind is one optional member, omitted for skills, so existing skill
    decisions do not change and a strict verifier that predates the contract refuses a hook.
- **Consequences:**
  - `skill` stays the default when `kind` is absent, so every existing package keeps its kind and its digests. `hook` is explicit only.
  - No admission rule depends on the kind. A policy admits hooks only when it lists the kind (`artifact_kinds`).
  - `manifest.json` does not carry the kind (one source: `skill.yaml`).
- **Repos that must change:** skillspec (this contract), skpm (package and install), skil (evidence), SkillForge (publish and evidence
  binding), skgate (decision, policy, authorization), skrun (verification and execution), then ADP (hook executor) and the strict verifiers
  of decisions and authorizations (skvault `pkg/gateauth`, sktrace, skeval) before they are given hook artifacts.
