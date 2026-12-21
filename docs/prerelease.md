# Skill versions, pre-releases and production (normative)

Status: normative, contract version 1. Applies to every component that publishes, resolves, admits or installs a skill version:
`skil` (signs the version it scanned), SkillForge (registry: publishes and resolves), `sklib` (shared parsing), `skgate` (admits), `skpm`
(installs) and the platform that consumes them (ADP). The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

The shared test vectors are in [`vectors/prerelease-admission.json`](../vectors/prerelease-admission.json) (schema:
[`schemas/prerelease-admission-vectors.schema.json`](../schemas/prerelease-admission-vectors.schema.json)), with a reference implementation in
[`tools/prerelease.py`](../tools/prerelease.py). Every implementation MUST pass all vectors; a vector that an implementation cannot represent is a
defect of that implementation, not of the vector.

## 1. Version grammar

1. A skill version is a [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) version, parsed strictly: no leading `v`, no
   surrounding whitespace, no leading zeros in numeric identifiers, non-empty identifiers.
2. **Build metadata (`+...`) is refused everywhere** (`version-invalid`). SemVer ignores build metadata for precedence, so `1.0.0+a` and
   `1.0.0+b` would be two artifacts under one version; a version names exactly one immutable artifact (rule 3 of
   [package-layout.md, Versioning rules](package-layout.md#versioning-rules)).
3. A **pre-release** is a version with a pre-release part (`1.1.0-rc.1`). A **stable** version is `MAJOR.MINOR.PATCH` and nothing else.

## 2. Production

1. An environment is a **production environment** when its name, trimmed and compared case-insensitively, is `production` or `prod`. A path
   that runs in production mode (for example a gate policy with `production: true`) is production whatever its environment name.
2. Production admits and installs **stable versions only** (`prerelease-in-production`).
3. Production MUST know the version it admits (`version-missing`): an admission request without a version is refused in production.
   Outside production a request without a version is not refused by this contract (other gates may refuse it).

## 3. Pre-releases in non-production

1. A pre-release is admitted only in a non-production environment that is **explicitly authorized** for pre-releases
   (`prerelease-not-authorized`). The default authorization list is empty.
2. The list is configuration of the operator, never of the skill or of the request (examples: `SKPM_PRERELEASE_ENVIRONMENTS`,
   `ADP_SKILLS_PRERELEASE_ENVIRONMENTS`, `skgate` policy `assurance.prerelease_environments`).
3. A list that names a production environment is a **configuration error** (`config-production-authorized`): the component MUST refuse to
   start or to evaluate, it MUST NOT ignore the entry. A production gate policy MUST NOT carry such a list at all.
4. Stable versions are admitted in any environment (subject to every other gate).

## 4. Binding the version into signed evidence

1. The scanner signs the version it scanned (`skil` security evidence `subject.version`).
2. When signed evidence carries a version, a gate MUST compare it with the admitted version and refuse a mismatch
   (`evidence-version-mismatch`). A signature over another version is not evidence for this one.
3. A gate MAY require signed evidence to carry the version (`skgate` `require_signed_version`, `evidence-version-unsigned`); production
   policies SHOULD set it.

## 5. Resolution (registry and resolver)

1. Floating references (`""`, `*`, `latest`) never resolve to a pre-release.
2. A range matches a pre-release only when the range's own base is a pre-release of the same `MAJOR.MINOR.PATCH`
   (`^1.1.0-rc.1` matches `1.1.0-rc.2`, never `1.2.0-rc.1`).
3. The `latest` dist-tag never names a pre-release; publishers use another channel (`next`, `rc`, `beta`) for pre-releases.
4. A lockfile MAY pin a pre-release by its exact version; installing such a lock in production is refused by rule 2.2.

Checks apply in this order, and the first failing one is the result: configuration (3.3), missing version (2.3), grammar (1), production (2.2),
authorization (3.1), signed version (4.2, then 4.3).

## 6. Reason codes

| Code | Meaning | Component codes (examples) |
|---|---|---|
| `version-invalid` | not strict SemVer 2.0.0, or build metadata present | `SKGATE-SUBJECT-VERSION-INVALID`, ADP `version_not_semver` / `build_metadata_refused` |
| `version-missing` | production admission without a version | `SKGATE-SUBJECT-VERSION-MISSING` |
| `prerelease-in-production` | pre-release in a production environment or production mode | `SKGATE-PRERELEASE-IN-PRODUCTION`, `SKPM-PRERELEASE-IN-PRODUCTION`, ADP `prerelease_in_production` |
| `prerelease-not-authorized` | pre-release in a non-production environment that is not on the list | `SKGATE-PRERELEASE-NOT-AUTHORIZED`, `SKPM-PRERELEASE-NOT-AUTHORIZED`, ADP `prerelease_not_authorized` |
| `config-production-authorized` | the authorization list names a production environment | policy validation error, ADP `prerelease_environment_is_production` |
| `evidence-version-mismatch` | signed version differs from the admitted version | `SKGATE-EVIDENCE-SUBJECT-MISMATCH` |
| `evidence-version-unsigned` | the policy requires a signed version and the evidence carries none | `SKGATE-SUBJECT-VERSION-UNSIGNED` |

## 7. Compatibility and migration

* Versions with build metadata or a leading `v` were accepted by some components before contract version 1. They are now refused; a package
  published that way is republished under a strict version (a new, higher version: published versions are immutable).
* The environment name `prod` is production in every component from contract version 1 on. A deployment that used `prod` as a
  non-production name renames it.
* Components that did not compare the signed version before MUST start comparing it; evidence without a version stays acceptable unless the
  policy requires a signed version (section 4.3).
