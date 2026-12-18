# Skill tree digest (normative)

Status: **normative, version 1**. Decision D1 ([decisions.md](decisions.md)): the tree digest is a specification plus shared test vectors.
It is not shared code. Every implementer writes its own code and pins [`vectors/tree-digest.json`](../vectors/tree-digest.json).
[`tools/treedigest.py`](../tools/treedigest.py) is the reference implementation. It generates and self-checks the vectors (`make validate`).
Where it and this text disagree, this text wins and the reference implementation is a bug.

The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## 1. What the tree digest is

A skill package is an archive (`.tgz`/`.tar.gz` or `.zip`). The chain uses two different digests of it:

| digest | over | format | used by |
|---|---|---|---|
| **package digest** | the archive bytes | `sha256:<hex>` (bare hex in the lockfile `sha256` field and in SkillForge) | evidence subject, skgate admission key, revocation, quarantine, status |
| **tree digest** | the **unpacked** tree: regular files, their relative paths and their bytes | `sha256:<64 lowercase hex>` | skil `subject.tree_digest`, skgate decision `artifact_digest`, skrun (recomputed over the directory it runs), skwatch (drift), skpm (install verification), lockfile `tree_digest` |

The tree digest identifies the content that will run, whatever archive it came in. The golden tree (§8) gives the same tree digest as a flat
`.tgz`, a `.tgz` with a packaging root, a `.zip` and a directory on disk.

## 2. Framing

Over a **tree**, which is a set of regular files. Each file has a relative path (§4) and its bytes:

```
files  = the files, sorted by the UTF-8 bytes of their path (bytewise, unsigned; NOT by code point, UTF-16 or locale)
h      = SHA-256()
for each file:
    h.update("path" 0x00 <path as UTF-8> 0x00)
    h.update(<file bytes>)
    h.update(0x00 "end" 0x00)
digest = "sha256:" + lowercase_hex(h.final())
```

These are not part of the digest: directories (empty or not), file modes (the executable bit too), owners, timestamps, extended attributes and
archive member order. Two different trees MUST NOT be made equal by any transformation that this document does not list. In particular, no
Unicode normalization, no case folding and no newline conversion is applied to paths or bytes.

The framing is the one skil, skrun, skeval, skwatch and ADP compute today (the "skrun framing", S-18). An unframed `sha256(path ‖ bytes ‖ …)`
(skpm `computeArtifactDigest`) is **not** this digest: `{"ab": ""}` and `{"a": "b"}` collide under it (vectors `framing-boundary-1/2`).

## 3. Digest string

`sha256:` followed by exactly 64 lowercase hexadecimal characters (`^sha256:[0-9a-f]{64}$`). A consumer that receives a tree digest (lockfile,
decision, evidence, receipt, event) MUST refuse any other form, including uppercase hex, a missing prefix and other algorithms. It MUST NOT
normalize the value before comparing it. Comparison is exact string equality.

## 4. From archive members to the tree

An input is a sequence of **members**: tar headers, zip entries, or directory entries on disk. §5 says how each form yields members. This
section applies to all of them, in this order.

### 4.1 Member kinds

- **Regular file**: becomes a file of the tree.
- **Directory**: its path is validated (§4.2) and then ignored. It does not appear in the digest. It takes part in the file/directory
  conflict check (§4.4).
- **Anything else** (symbolic link, hard link, character or block device, FIFO, socket, contiguous file, sparse file, door, volume label, …):
  the input MUST be **refused**. It MUST NOT be skipped, followed or resolved. Code `non_regular`.

### 4.2 Paths

Each member name is a string of Unicode scalar values (§4.3). The following steps validate and clean it, in order:

1. A name containing U+0000, another C0 control (U+0001–U+001F), U+007F or a C1 control (U+0080–U+009F) is refused (`unsafe_path`).
2. A name containing a backslash `\` is refused (`unsafe_path`). On Windows it is a separator, so extractors disagree about the tree.
3. A name starting with `/` (absolute) is refused. So is a name starting with an ASCII letter followed by `:` (drive letter). Code
   `unsafe_path`. The leading `/` MUST NOT be stripped.
4. A **regular-file** name ending in `/` is refused (`unsafe_path`).
5. The name is split at `/`. Empty segments and `.` segments are removed (`./a//b/./c` → `a/b/c`). This is how `tar -C dir .` output, with
   its `./` prefixes, is read.
6. A `..` segment **anywhere** is refused (`unsafe_path`). That includes `a/../b`, which would stay inside the root.
7. If no segment remains, a regular file is refused (`unsafe_path`). A directory member that names the root (`./`, `.`) is ignored.
8. The path is the remaining segments joined with `/`.

The cleaned path is the path used in the framing. No other change is made: no case change, no Unicode normalization, no trimming of spaces
or dots.

### 4.3 Name encoding

A path MUST be valid UTF-8. A name whose bytes are not valid UTF-8 is refused (`invalid_name_encoding`). §5.2 has the zip rule for names
without the UTF-8 flag.

### 4.4 Collisions and conflicts

The **collision key** of a path is `simple_lowercase(NFC(path))`:

- `NFC` is Unicode Normalization Form C.
- `simple_lowercase` maps each code point by its *simple* lowercase mapping (UnicodeData.txt field 13). This is Go's `strings.ToLower` /
  `unicode.ToLower`. It is **not** Python's `str.lower()`, which applies SpecialCasing: U+0130 `İ` maps to `i` (U+0069), not to `i̇`.

The key is used only for the checks below. It is never hashed. Then:

- Two regular files with equal keys are refused (`collision`). This covers exact duplicates, which a tar extractor would silently overwrite
  (last wins), and names that are equal after cleaning (`a/b`, `a//b`). It also covers case variants (`README.md`/`readme.md`) and NFC/NFD
  spellings (`café`/`café`), which collide on case-insensitive or normalizing file systems (macOS, Windows).
- A regular file whose key equals the key of a proper ancestor directory of another file (`a` and `a/b`, also `A` and `a/b`) is refused
  (`file_dir_conflict`). So is a regular file whose key equals that of a directory member (`d/` and `d`). No file system can hold such a tree.

### 4.5 Empty tree

A tree with no regular file is refused (`empty_tree`). This applies to every form, including an empty directory on disk. The framing of zero
files (`sha256:e3b0…b855`) is therefore never a valid tree digest. One reason: a directory-form implementation that is handed a symlink as
its root and walks nothing would otherwise produce it.

### 4.6 Packaging root (archives only)

After §4.1–§4.5, a single top-level packaging directory is removed **if and only if**:

- every regular file path contains a `/`;
- all of them share the same first segment `P`;
- **and** a regular file with exactly the path `P/SKILL.md` exists. The comparison is byte-exact and case-sensitive: `P/skill.md` or
  `P/Skill.md` does not count, and `P/sub/SKILL.md` does not count.

Then `P/` is removed from every path, **once**. `outer/SKILL.md` + `outer/inner/SKILL.md` becomes `SKILL.md` + `inner/SKILL.md`. Directory
members play no part in the decision. The rule never applies to the directory form (§5.3), because a directory on disk already is the
unpacked tree. Removing the root cannot create a collision, since every path loses the same prefix.

### 4.7 Not part of the input

An implementation MUST digest everything in the tree, dotfiles and dot-directories included. It MUST NOT exclude files by name. A tool
that writes state next to an installed skill (skpm's `.skpm-installed.json`) MUST write it **outside** the tree.

## 5. Input forms

The form of an archive is chosen from its file name suffix (case-insensitive): `.tgz` and `.tar.gz` are tar+gzip, and `.zip` is zip.
Implementations MUST NOT sniff content. Any other suffix is refused (`unsupported_format`). An implementation MAY support only some forms,
for example skeval has no zip support. It MUST refuse the forms it does not support, and MUST NOT treat them as something else.

### 5.1 `.tgz` / `.tar.gz`

- **gzip**: one or more concatenated gzip members are read as one stream (multistream). A corrupt or truncated gzip stream is refused
  (`invalid_archive`). Only as much is inflated as the tar reader consumes. Data after the tar end-of-archive marker is **not read** and does
  not affect the digest (vector `golden-tgz-trailing-after-end`).
- **headers**: 512-byte headers with a valid checksum (unsigned or signed sum, as POSIX and GNU tar write it). A bad checksum anywhere before
  the end-of-archive marker refuses the archive (`invalid_archive`). The archive MUST NOT be treated as ended there. Python's `tarfile` stops
  silently at such a header and yields a truncated tree (vector `tgz-bad-checksum`).
- **end**: a zero block ends the archive if the next block is also zero or the stream ends. A zero block followed by a non-zero block is
  refused. A stream that ends exactly at a header boundary without the marker is accepted.
- **names**: the ustar `prefix` field (offset 345) is prepended (`prefix/name`) only for POSIX ustar magic (`ustar\0`, version `00`). A
  pax extended header (`x`) record `path` replaces the name of the next member, and `size` replaces its size. Other pax keys are ignored. A
  GNU long name (`L`) replaces the name of the next member. An extended header or long name larger than `max_header_bytes`, or a malformed
  pax record, is refused.
- **types**:

  | typeflag | meaning | treatment |
  |---|---|---|
  | `0` | regular file | file |
  | NUL (`\0`) | old V7 regular file | file. If its (final) name ends in `/` it is a **directory** (V7 convention; Go and Python agree) |
  | `5` | directory | directory. A non-zero size is refused (`unsafe_path`) |
  | `x`, `L` | pax extended header, GNU long name | metadata for the next member |
  | `g` | pax **global** header (`git archive` writes one) | **refused** (`pax_global_header`). Python's `tarfile` applies a global `path` record to every following member: verified with ADP `read_tgz`, which reads `other.md` as `SKILL.md`. Go returns it as a member. |
  | `1`, `2`, `3`, `4`, `6`, `7`, `K`, `S`, `V`, `M`, `D`, anything else | links, devices, FIFO, contiguous, GNU types | **refused** (`non_regular`). `7` and `S` count as regular for Python's `TarInfo.isreg()`. That MUST NOT be used. |

- A regular member whose data is shorter than its size is refused (`invalid_archive`).

### 5.2 `.zip`

- The central directory is authoritative for the entry list, names, sizes and attributes. The **local header name MUST equal the central
  directory name byte for byte**, otherwise the archive is refused (`zip_name_mismatch`). Go's `archive/zip` reads only the central name, and
  some extractors use the local one.
- **Names**: if general-purpose flag bit 11 (UTF-8) is set, the name MUST be valid UTF-8. If it is not set, the name MUST be pure ASCII.
  Readers disagree on legacy names (CP437 or raw bytes), so a non-ASCII name without the flag is refused (`invalid_name_encoding`). A NUL in
  a name is refused by §4.2. Python's `zipfile` silently truncates the name at the NUL; the raw name MUST be checked.
- **Directory**: an entry whose name ends in `/`. Its recorded Unix type (creator Unix/macOS) MUST be directory or unset, and its
  uncompressed size MUST be 0. Otherwise the archive is refused (`unsafe_path`).
- **Regular file**: every other entry. If the creator is Unix (3) or macOS (19), the Unix file type in the high 16 bits of the external
  attributes MUST be unset or regular (`S_IFREG`): a symlink, device or directory type is refused (`non_regular`). If the creator is
  MS-DOS/FAT (0), NTFS (11) or VFAT (14), the MS-DOS directory attribute (0x10) MUST NOT be set (`non_regular`). Go treats such an entry as a
  directory and skips it, and Python extracts it as a file.
- **Encryption** (flag bit 0) is refused (`zip_encrypted`). Only compression methods 0 (stored) and 8 (deflate) are allowed; others are
  refused (`zip_unsupported_method`). A CRC or size mismatch is refused (`invalid_archive`).

### 5.3 Directory on disk

The directory digest of an unpacked tree (skrun `DigestDirectory`, skwatch `ComputeDirectoryDigest`, skeval `Directory`, skpm after install):

- The root MUST be a real directory, not a symlink (checked with `lstat`). Otherwise the input is refused (`non_regular`).
- Entries are examined with `lstat`. A directory is descended into. A regular file is a file of the tree. Anything else, including a symlink
  to a file or a directory, is refused (`non_regular`).
- The relative path is built from the entry names joined with `/`. Entry names MUST be valid UTF-8, and §4.2 (control characters,
  backslash, drive letter) and §4.4 (collisions, conflicts) apply. On a case-sensitive or normalization-preserving file system, two names
  that collide refuse the tree.
- §4.6 does **not** apply.
- Implementations SHOULD open each file with `O_NOFOLLOW` and check the open descriptor (`fstat`) is still a regular file. They SHOULD
  digest a private read-only snapshot (skrun `MaterializeSnapshot`) rather than a directory another process can change.

### 5.4 In-memory file sets

An implementation that receives files already extracted (ADP `tree_digest(files)`, skil `DigestFiles`) MUST have applied §4 and §5 to the
archive it read them from. A subset reader is conforming: for example ADP accepts only seven flat names. It MUST still refuse everything this
document refuses, and give the same digest for everything it accepts.

## 6. Limits

Limits are **policy**, not part of the algorithm. Exceeding one refuses the input (`limit_exceeded`). An implementation MUST NOT truncate a
file, skip a member or digest a partial tree because of a limit. So two conforming implementations with different limits never produce
different digests: one of them refuses.

| limit | default (skil, skrun) | counts |
|---|---|---|
| `max_archive_bytes` | 100 MiB | compressed archive size |
| `max_file_bytes` | 4 MiB | size of one regular file |
| `max_total_bytes` | 100 MiB | sum of regular file sizes |
| `max_entries` | 10 000 | every file **and directory** member (tar `x`/`L` metadata headers are not counted). A tar stream of directory headers is not unbounded work |
| `max_header_bytes` | 1 MiB | one pax extended header or GNU long name |

skeval uses 512 MiB / 20 000 today. That is allowed, because it refuses rather than diverges. A limit is checked against the declared size
before reading, **and** the read is bounded.

## 7. Refusal codes

An implementation MUST refuse every input the vectors mark as refused. It SHOULD report the code below. The code is informative and
conformance only requires the refusal.

| code | meaning |
|---|---|
| `invalid_archive` | not gzip/tar/zip, bad checksum, truncated member or stream, malformed pax record, zero block then data, CRC/size mismatch |
| `unsupported_format` | suffix not `.tgz`/`.tar.gz`/`.zip`, or a form this implementation does not support |
| `non_regular` | link, device, FIFO, socket, contiguous/sparse file, zip entry with a non-regular type or the MS-DOS directory attribute, symlink or non-directory root |
| `unsafe_path` | absolute, drive letter, `..`, backslash, control character, NUL, empty name, regular name with a trailing `/`, directory member with data or a non-directory type |
| `invalid_name_encoding` | name not valid UTF-8; non-ASCII zip name without the UTF-8 flag |
| `collision` | two files with the same collision key (§4.4) |
| `file_dir_conflict` | a path is both a file and a directory (§4.4) |
| `empty_tree` | no regular file |
| `limit_exceeded` | a §6 limit |
| `pax_global_header` | tar typeflag `g` |
| `zip_name_mismatch` | local header name ≠ central directory name |
| `zip_encrypted` | zip encryption flag |
| `zip_unsupported_method` | zip compression method other than stored/deflate |

## 8. Test vectors

[`vectors/tree-digest.json`](../vectors/tree-digest.json) (schema: [`schemas/tree-digest-vectors.schema.json`](../schemas/tree-digest-vectors.schema.json)):

- `golden_digest`: `sha256:0dc5d8a2fb332ca98a49a9d5ec09d1bf0c87a6e85a9c9ebac74e35ffdb6f45c8`. It is the S-18 golden tree of 7 files: nested
  paths, an empty file, a Unicode name and binary content. skil and skrun pinned it before this spec existed. The generator checks it against
  that constant, not against its own output.
- `vectors[]`: `id`, `description`, `form` (`tree` | `tgz` | `zip`), the input (`tree` entries to create on disk, or `archive_b64`),
  optional `limits` overrides, optional `requires` (file-system properties a `tree` vector needs; skip and report where they do not hold),
  and `expect`: either `{"digest": …}` or `{"refusal": <code>}`.
- How to run a vector: an archive vector is digested as a file named `package.<form>`. A `tree` vector is created under an empty
  directory, and the directory digest (§5.3) is computed. Use the vector's limits, falling back to `default_limits`.

**How each repository pins them.** Copy `vectors/tree-digest.json` into the repository's test data and record the skillspec commit it came
from. Run every vector the implementation's forms support. A vector for an unsupported form MUST give `unsupported_format` if attempted.
Fail on any digest that differs, on any refusal where a digest is expected, and on any digest where a refusal is expected. Do not "fix"
the expected values by running your own code. A mismatch means the chain has split.

Regenerate with `make vectors` (only after changing this document). `make validate` runs `tools/gen_tree_digest_vectors.py --check`. That
check re-runs every committed vector through the reference implementation, regenerates the set in memory and compares ids and expectations.

## 9. Where today's implementations disagree, and what must change

The vectors were run against the code on `origin/main` at the commits named below. The verdicts are what that run showed. **No
implementation gives a different digest for a package that this spec accepts**, except skeval in one case (below). Every change here adds
a refusal and leaves every existing accepted digest unchanged. The golden digest stays valid.

| disagreement | implementations | rule chosen (safest) |
|---|---|---|
| non-clean names (`./x`, `a//b`, `a/./b`) | skil/skrun clean; skeval `Unpack` refuses all but one leading `./` | **clean** (§4.2.5). `tar -C dir .` output is normal input, and refusing it is a refusal-vs-digest split |
| `..` inside a name that stays inside (`a/../b`) | skil/skrun accept as `b` | **refuse** (§4.2.6) |
| packaging root with lowercase `skill.md` | skeval strips case-insensitively, skil/skrun do not | **exact case** (§4.6). skeval's digest differs today (vector `root-not-stripped-lowercase-skill-md`) |
| directory member names (`../`) | skil/skrun/skeval skip them unvalidated | **validate, then ignore** (§4.1) |
| backslash in a name | skeval refuses, skil/skrun keep it as a literal character | **refuse** (§4.2.2) |
| tar `7` (contiguous), GNU sparse | Go refuses (not `TypeReg`); ADP `read_tgz` accepts (`isreg()`) | **refuse** |
| pax global header `g` | Go refuses; ADP applies it (renames members) | **refuse** |
| corrupt header mid-archive | Go refuses; ADP stops silently (truncated tree) | **refuse** |
| NFC/NFD pair, case-insensitive file/dir conflict, file vs. directory member | all accept | **refuse** (§4.4) |
| empty tree | archives refused everywhere; directories digested as `sha256:e3b0…` by skrun/skwatch/skeval | **refuse** (§4.5) |
| zip encryption, MS-DOS directory attribute on a file name, directory entry with data, local/central name mismatch, non-ASCII name without UTF-8 flag | skil/skrun accept | **refuse** (§5.2) |
| control characters, invalid UTF-8, drive letters | all accept | **refuse** (§4.2, §4.3) |
| `max_entries` | skil/skrun tar count files only; zip counts all entries | **count directories too** (§6) |

**Required changes per repository** (each MUST also vendor the vectors and run them in CI):

| repo (commit inspected) | must change |
|---|---|
| **skil** (`c7b57ce`) `internal/artifact/treedigest.go`, `load.go:safeArchivePath` | 16 vectors accepted that must be refused: `..` segments, trailing-slash regular members, unvalidated directory members, backslash, drive letter, control characters, invalid UTF-8, NFC/NFD collision key (`golang.org/x/text/unicode/norm`), file/dir conflicts, zip MS-DOS dir attribute, zip directory entry with data, zip encryption flag, zip local/central name mismatch, zip non-ASCII without UTF-8 flag. Tar directory members count toward `max_entries`. |
| **skrun** (`2734abc6`) `internal/artifact/archive.go` `DigestArchive`, `digest.go` `DigestDirectory` | the same 16 archive refusals. In `DigestDirectory`: refuse an empty tree, a symlink root, colliding names and names with backslash, control characters or invalid UTF-8. |
| **skwatch** (`c6118ff`) `pkg/drift/drift.go` `ComputeDirectoryDigest` | the directory-form refusals (empty tree, symlink root, collisions, name rules). Correct the comment and README claim that SkillForge implements the algorithm. |
| **skeval** (`7463502`) `pkg/treedigest` `Unpack`, `Directory` | `Unpack`: **clean** non-clean names instead of refusing them, and strip the packaging root only for exact-case `SKILL.md` (today a different digest). Also validate directory members, drive letters, control characters, invalid UTF-8, the NFC collision key and file/dir conflicts. `Directory`: as skrun. Pin the golden vector, which is missing today. Zip: either add it or refuse `.zip` with `unsupported_format` explicitly. |
| **skpm** (`cbc470e1`) `internal/installer/installer.go` `computeArtifactDigest` | replace it entirely (WP5). Today the framing differs (the golden tree gives `sha256:6f86d2fc…`), it follows symlinks, ignores errors (`artDigest, _ :=`) and excludes its own marker file. Write `.skpm-installed.json` outside the tree, compare the result with the admitted `artifact_digest` and the lockfile `tree_digest`, and roll back on mismatch. |
| **ADP** `adp/skillchain.py` `read_tgz`, `tree_digest` | stays a subset reader (§5.4), but: accept only typeflags `0`/NUL (not `isreg()`); refuse pax global headers; refuse a corrupt header instead of stopping; pin the golden vector and the `tgz` vectors in `tests/`. |
| **SkillForge** (main `58ba81c8`, PR #54) | computes no tree digest. It MUST recompute the tree digest of an uploaded package (§5) and refuse evidence whose `subject.tree_digest` differs, instead of copying skil's value into its evidence digest. It SHOULD expose the tree digest in the version metadata and the lockfile source data. |
| **skgate, sktrace, skvault** | compare only. They MUST enforce the §3 string format wherever they accept a tree digest. |

## 10. Informative notes

- Windows-reserved names (`CON`, `aux.txt`), trailing dots and spaces, and very long paths are not refused by this version. A consumer that
  extracts on Windows SHOULD refuse them itself, which is a refusal, never a different digest.
- Hard links on disk (several directory entries for one inode) are regular files and each one is digested.
- A change to §2 is a new digest algorithm. It MUST get a new prefix or field and MUST NOT reuse `sha256:` tree digests. Adding a refusal is
  a new `spec_version` of the vectors.
