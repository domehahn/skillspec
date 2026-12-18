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
