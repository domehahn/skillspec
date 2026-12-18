# Lockfile versions and the tree digest

Schema: [`schemas/agent-skills-lock.schema.json`](../schemas/agent-skills-lock.schema.json). Go model: sklib `spec.AgentSkillsLock` /
`spec.LockedSkill`.

## Fields that pin content

| field | what | format |
|---|---|---|
| `sha256` | package digest: SHA-256 of the archive bytes skpm downloaded | 64 lowercase hex, **no prefix** (unchanged since version 1) |
| `tree_digest` | tree digest of the unpacked package ([tree-digest.md](tree-digest.md)): what skil signs as `subject.tree_digest`, what skgate admits as `artifact_digest`, and what skpm, skrun and skwatch recompute over the installed directory | `sha256:` + 64 lowercase hex |

The prefixes differ because `sha256` is a version 1 field and keeps its format. New digest fields always carry the algorithm prefix.

## Versions

| `version` | `tree_digest` | meaning |
|---|---|---|
| `1` | optional; if present it MUST match `^sha256:[0-9a-f]{64}$` | legacy lockfile, content pinned by archive only |
| `2` | **required** in every entry | content pinned by archive and by unpacked tree |
| anything else | — | refused |

## Compatibility rules

1. **Writers.** A writer that records a `tree_digest` for any entry MUST write `version: 2` and MUST record it for every entry. A version 1
   reader (the version 1 schema has `version: const 1` and `additionalProperties: false`) then refuses the file. Without the version bump, an
   older reader could drop the digest and verify less than the file promises.
2. **Readers.** A reader MUST refuse a version it does not know. It MUST validate `tree_digest` wherever it appears, in version 1 too.
3. **Version 1 input.** A version 1 lockfile stays readable. A consumer that depends on the tree digest MUST NOT treat a missing value as
   "nothing to check": skpm install verification, skwatch drift and the `skpm exec` hand-off to skrun are such consumers. In production it
   MUST either refuse the entry or obtain the digest from a verified source (the skgate decision `artifact_digest` or the evidence
   `subject.tree_digest`) and write a version 2 lockfile.
4. **Verification.** After unpacking, skpm MUST compute the tree digest of the installed directory (§5.3 of tree-digest.md). It MUST
   compare the result with the lockfile `tree_digest`, the admitted decision `artifact_digest` and the evidence `subject.tree_digest`, and
   roll the install back on any mismatch. Its install marker MUST live outside the installed tree.
5. **Upgrading** a version 1 lockfile to version 2 is a re-resolution. The tree digest is taken from verified evidence or a decision, never
   from the bytes on disk alone.
