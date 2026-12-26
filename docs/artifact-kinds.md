# Artifact kinds: `skill` and `hook`

Status: **normative** (decision D3, [decisions.md](decisions.md)). A package of the skill supply chain has exactly one **kind**. Two kinds
exist: `skill` (instructions an agent reads) and `hook` (a program a lifecycle runner executes in an isolated workload). Every tool of the
chain carries the kind from the package to the execution and refuses a package of one kind where the other is expected.

## 1. Declaration

The kind is declared in `skill.yaml` of the package ([`schemas/skill.schema.json`](../schemas/skill.schema.json)) and nowhere else. It is
covered by the package digest and the tree digest like every other file.

| `kind` in `skill.yaml` | kind of the package | `hook` member |
|---|---|---|
| absent | `skill` | refused |
| `skill` | `skill` | refused |
| `hook` | `hook` | required |
| anything else | the package is invalid | - |

`hook` is never a default. A package without `skill.yaml` is a `skill`. A tool that cannot read the kind of a package unambiguously (two
`kind` members, a manifest it cannot parse) refuses the package; it never guesses.

`manifest.json` ([`schemas/package-manifest.schema.json`](../schemas/package-manifest.schema.json)) does not repeat the kind. One file
states it, so two files cannot disagree.

## 2. The hook contract

```yaml
kind: hook
hook:
  events: [PreToolUse]              # hook points the hook may be bound to
  input_contracts: [PreToolUse/v1]  # versioned inputs it accepts
  output_contract: hook-decision/v1 # versioned answer
  command: [bin/hook]               # argv; command[0] is a file of the package
  timeout_seconds: 30               # upper bound of one invocation (1..3600)
```

Rules beyond the schema, checked by the packager (skpm) and the scanner (skil):

- `command[0]` is a relative path of a regular file of the package: not absolute, no `..` segment, no backslash, not a link.
- A consumer fires the hook only on a listed event, hands in an input of a listed contract, and reads the answer as the listed output
  contract. Event and contract names are the consumer's vocabulary (ADP: `adp/hooks.py`); this specification fixes only their form.
- `timeout_seconds` is a ceiling. The consumer and the runtime policy may set a shorter limit and never a longer one.

The contract declares; it grants nothing. Whether a hook runs is decided by the admission (skgate) and by the consumer's reviewed hook
manifest.

## 3. How the kind travels

| step | carrier | values | who sets it |
|---|---|---|---|
| package | `skill.yaml` `kind` | absent, `skill`, `hook` | author |
| scan | security evidence `subject.artifact_type` (signed, `application/vnd.skil.security-evidence.v1+json`) | `skill-package`, `hook-package` | skil, from the package it scanned |
| registry | SkillForge artifact kind (`/api/v1/artifacts/{kind}/...`) | `skill`, `hook` | SkillForge, checked against `skill.yaml` and the evidence |
| admission | decision `artifact_kind` (signed, decision v1 and v1.1) | absent (= `skill`), `hook` | skgate, from the signed evidence only |
| execution authorization | `artifact_kind` (signed) | absent (= `skill`), `hook` | skgate, from the decision |
| execution | `skrun exec --artifact-kind` | `skill` (default), `hook` | the caller states what it is about to execute |

The member `artifact_kind` is **omitted for a skill**. Decisions and authorizations of skills are therefore byte-compatible with every
verifier written before this contract. A verifier written before this contract parses strictly (payload-types.md, rule 3) and refuses a
decision or authorization that carries `artifact_kind`: an old consumer cannot run a hook as a skill.

`subject.artifact_type` values that mean `skill`: `skill-package`, the older `compiled-skill`, and an absent member. `hook-package` means
`hook`. Any other value is refused by skgate.

## 4. Refusals (both directions)

| situation | refused by |
|---|---|
| `kind: hook` without `hook`, `hook` without `kind: hook`, unknown `kind` | skpm (package), skil (evidence), SkillForge (publish) |
| hook package published as a skill, skill package published as a hook | SkillForge |
| evidence `artifact_type` does not match the registry kind | SkillForge |
| request states a kind other than the one the signed evidence carries | skgate (`SKGATE-ARTIFACT-KIND-MISMATCH`) |
| the policy does not admit the kind (`artifact_kinds`; default `["skill"]`) | skgate (`SKGATE-ARTIFACT-KIND-NOT-ADMITTED`) |
| execution authorization requested for a use other than the decision's kind | skgate (`SKGATE-ARTIFACT-KIND-MISMATCH`) |
| authorization kind differs from `--artifact-kind`, or from the kind the package directory declares | skrun |
| hook package installed as a skill | skpm |

## 5. What does not change with the kind

- The admission requirements. Every rule of the production baseline (signed complete evidence, verified evaluation, provenance, package
  signature, SBOM, tree digest, pinned specification) applies to a hook exactly as to a skill. No rule is relaxed for a kind.
- The separation of authorizations. An evaluation authorization (`application/vnd.skeval.evaluation-authorization.v1+json`) authorizes an
  evaluation run in an `assurance-*` environment for either kind and is never an execution authorization.
- Revocation, quarantine, status and consumption. They are keyed by the package digest, whatever the kind.

A hook execution authorization is additionally single-use (`max_uses` 1), valid for at most 300 seconds, and issued only when every
authorized command has an executable pin with a `sha256`.
