#!/usr/bin/env python3
"""Generate and self-check vectors/tree-digest.json (docs/tree-digest.md §8).

    python3 tools/gen_tree_digest_vectors.py            # rewrite vectors/tree-digest.json
    python3 tools/gen_tree_digest_vectors.py --check    # verify the committed file (make validate-vectors)

--check does three things and fails on any difference:
  1. every committed vector is run through the reference implementation (tools/treedigest.py) and must give its expected digest or refusal;
  2. the vectors are regenerated in memory: same ids, same inputs' expectations (archive bytes may differ between zlib builds and are not compared);
  3. the golden digest is the constant pinned by skil and skrun, independently of this code.

Every archive is built byte by byte here (own tar writer, fixed timestamps) so that each vector contains exactly the members it describes.
"""
from __future__ import annotations

import base64
import gzip
import io
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import treedigest as td  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "vectors" / "tree-digest.json"

# The cross-repo vector of S-18, pinned in skil internal/artifact/treedigest_test.go and skrun internal/artifact/treedigest_golden_test.go.
GOLDEN_DIGEST = "sha256:0dc5d8a2fb332ca98a49a9d5ec09d1bf0c87a6e85a9c9ebac74e35ffdb6f45c8"
GOLDEN_TREE = [
    ("SKILL.md", b"# skill\n"),
    ("scripts/run.sh", b"#!/bin/sh\necho hi\n"),
    ("a/b/c.txt", b"deep\n"),
    ("empty.txt", b""),
    ("B.md", b"upper"),
    ("\u00dcn\u00ef.txt", b"unicode name"),
    ("bin.dat", b"\x00\x01\x02\xff\r\n"),
]

# ------------------------------------------------------------------------------------------------------------------------------- tar writer

USTAR = b"ustar\x0000"
GNU = b"ustar  \x00"


def _num(v: int, width: int) -> bytes:
    return (b"%0*o" % (width - 1, v)) + b"\x00"


def tar_header(name: bytes, typeflag: bytes, size: int = 0, *, magic: bytes = USTAR, prefix: bytes = b"", linkname: bytes = b"",
               mode: int = 0o644, bad_checksum: bool = False) -> bytes:
    if len(name) > 100 or len(prefix) > 155 or len(linkname) > 100:
        raise ValueError("field too long; use pax or GNU long names")
    h = bytearray(512)
    h[0:len(name)] = name
    h[100:108] = _num(mode, 8)
    h[108:116] = _num(0, 8)
    h[116:124] = _num(0, 8)
    h[124:136] = _num(size, 12)
    h[136:148] = _num(0, 12)
    h[148:156] = b" " * 8
    h[156:157] = typeflag
    h[157:157 + len(linkname)] = linkname
    h[257:265] = magic
    if magic == USTAR:
        h[329:337] = _num(0, 8)
        h[337:345] = _num(0, 8)
        h[345:345 + len(prefix)] = prefix
    chk = sum(h) + (1 if bad_checksum else 0)
    h[148:156] = b"%06o\x00 " % chk
    return bytes(h)


def _pad(data: bytes) -> bytes:
    return data + b"\x00" * ((512 - len(data) % 512) % 512)


def pax_records(records: dict[bytes, bytes]) -> bytes:
    out = b""
    for k, v in records.items():
        body = b" " + k + b"=" + v + b"\n"
        n = len(body) + 1
        while len(str(n).encode()) + len(body) != n:
            n += 1
        out += str(n).encode() + body
    return out


def member(name: str | bytes, data: bytes = b"", typeflag: bytes = b"0", *, long: str = "auto", **kw) -> bytes:
    """One tar member. Names that are not 7-bit or longer than 100 bytes go into a pax 'path' record (long='pax') or a GNU 'L' entry
    (long='gnu'); long='raw' writes the bytes into the ustar name field as they are."""
    raw = name.encode("utf-8") if isinstance(name, str) else name
    out = b""
    if long == "auto":
        long = "raw" if len(raw) <= 100 and raw.isascii() else "pax"
    if long == "pax":
        recs = pax_records({b"path": raw})
        out += tar_header(b"PaxHeaders/x", b"x", len(recs)) + _pad(recs)
        raw = raw[:100] if raw.isascii() else b"placeholder"
    elif long == "gnu":
        body = raw + b"\x00"
        out += tar_header(b"././@LongLink", b"L", len(body), magic=GNU) + _pad(body)
        raw = raw[:100]
        kw.setdefault("magic", GNU)
    size = kw.pop("size", len(data))
    force_data = kw.pop("force_data", False)
    out += tar_header(raw, typeflag, size, **kw)
    if typeflag in (b"0", b"\x00", b"7") or force_data:
        out += _pad(data)
    return out


def tgz(*members: bytes, end: bytes = b"\x00" * 1024, trailer: bytes = b"") -> bytes:
    return gzip.compress(b"".join(members) + end, compresslevel=9, mtime=0) + trailer


def golden_members(prefix: str = "", typeflag: bytes = b"0", dirs: bool = False) -> list[bytes]:
    out = []
    if dirs:
        seen = set()
        if prefix:
            out.append(member(prefix + "/", typeflag=b"5"))
        for p, _ in GOLDEN_TREE:
            parts = p.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                d = "/".join(parts[:i])
                if d not in seen:
                    seen.add(d)
                    out.append(member((prefix + "/" if prefix else "") + d + "/", typeflag=b"5"))
    for p, data in GOLDEN_TREE:
        out.append(member((prefix + "/" if prefix else "") + p, data, typeflag))
    return out


# ------------------------------------------------------------------------------------------------------------------------------- zip writer

def zip_bytes(entries: list[tuple], *, method: int = zipfile.ZIP_STORED) -> bytes:
    """entries: (name, data) or (ZipInfo-kwargs dict, data)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=method) as zf:
        for name, data in entries:
            if isinstance(name, dict):
                spec = dict(name)
                zi = zipfile.ZipInfo(spec.pop("name"), date_time=(1980, 1, 1, 0, 0, 0))
                zi.compress_type = spec.pop("compress_type", method)
                for k, v in spec.items():
                    setattr(zi, k, v)
            else:
                zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                zi.compress_type = method
                zi.create_system = 3
                zi.external_attr = ((stat.S_IFDIR | 0o755) << 16 | 0x10) if name.endswith("/") else (stat.S_IFREG | 0o644) << 16
            zf.writestr(zi, data)
    return buf.getvalue()


def set_zip_flag(data: bytes, name: bytes, bit: int) -> bytes:
    """Set a general-purpose flag bit on the entry called name, in its local header and its central directory header."""
    b = bytearray(data)
    hits = 0
    for sig, flag_off, name_off in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        i = 0
        while (i := b.find(sig, i)) >= 0:
            if bytes(b[i + name_off:i + name_off + len(name)]) == name:
                b[i + flag_off] |= bit
                hits += 1
            i += 4
    assert hits == 2, hits
    return bytes(b)


def patch(data: bytes, old: bytes, new: bytes, count: int = -1) -> bytes:
    assert len(old) == len(new) and data.count(old) >= 1, (old, new)
    return data.replace(old, new, count)


def clear_utf8_flag(data: bytes) -> bytes:
    """Clear general-purpose flag bit 11 (0x0800, "names are UTF-8"): bit 3 of the flag's high byte, at offset 7 of a local header and
    offset 9 of a central directory header."""
    b = bytearray(data)
    for sig, off in ((b"PK\x03\x04", 7), (b"PK\x01\x02", 9)):
        i = 0
        while (i := b.find(sig, i)) >= 0:
            b[i + off] &= ~0x08 & 0xFF
            i += 4
    return bytes(b)


# ------------------------------------------------------------------------------------------------------------------------------- vectors

def b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def golden_zip(prefix: str = "", method: int = zipfile.ZIP_STORED) -> bytes:
    return zip_bytes([((prefix + "/" if prefix else "") + p, d) for p, d in GOLDEN_TREE], method=method)


def tree(*entries) -> list[dict]:
    out = []
    for e in entries:
        if isinstance(e, dict):
            out.append(e)
        else:
            p, d = e
            out.append({"path": p, "type": "file", "data_b64": b64(d)})
    return out


def cases() -> list[dict]:
    """Every case: id, description, form (tree|tgz|zip), input, optional limits, and the intended outcome (digest == GOLDEN, a fresh
    digest, or a refusal code). The intended outcome is asserted against the reference implementation while generating."""
    C = []

    def add(id, description, form, data, intent, limits=None, requires=None):
        C.append({"id": id, "description": description, "form": form, "data": data, "intent": intent, "limits": limits,
                  "requires": requires or []})

    G = ("golden",)
    D = ("digest",)

    def R(code):
        return ("refuse", code)

    # --- positive: the golden tree in every container ---------------------------------------------------------------------------
    add("golden-directory", "The S-18 golden tree as a directory on disk.", "tree", tree(*GOLDEN_TREE), G)
    add("golden-tgz-flat", "Golden tree, flat .tgz, ustar regular members (typeflag '0').", "tgz", tgz(*golden_members()), G)
    add("golden-tgz-root", "Golden tree under one packaging directory my-skill/ with directory members; my-skill/SKILL.md exists, so the "
        "root is stripped.", "tgz", tgz(*golden_members("my-skill", dirs=True)), G)
    add("golden-tgz-dot-prefix", "Golden tree as produced by `tar -C dir .`: a './' directory member and './'-prefixed names (cleaned).",
        "tgz", tgz(*golden_members(".", dirs=True)), G)
    add("golden-tgz-typeflag-nul", "Golden tree with old V7 regular members (typeflag NUL); a NUL member whose name ends in '/' is a "
        "directory.", "tgz", tgz(member("scripts/", typeflag=b"\x00", size=0), *golden_members(typeflag=b"\x00")), G)
    add("golden-tgz-unclean-names", "Golden tree with empty and '.' segments ('a//b/./c.txt', './scripts//run.sh'): names are cleaned, "
        "not refused.", "tgz", tgz(*[member({"a/b/c.txt": "a//b/./c.txt", "scripts/run.sh": "./scripts//run.sh"}.get(p, p), d)
                                     for p, d in GOLDEN_TREE]), G)
    add("golden-tgz-gnu-longname", "Golden tree where every member name is carried in a GNU 'L' long-name entry.", "tgz",
        tgz(*[member(p, d, long="gnu") for p, d in GOLDEN_TREE]), G)
    add("golden-tgz-ustar-prefix", "Golden tree under root my-skill/ where the root is carried in the ustar prefix field.", "tgz",
        tgz(*[member(p, d, prefix=b"my-skill", long="raw") if p.isascii() else member("my-skill/" + p, d) for p, d in GOLDEN_TREE]), G)
    add("golden-tgz-multimember-gzip", "Golden tree in a gzip stream made of two concatenated gzip members.", "tgz",
        (lambda raw: gzip.compress(raw[:1536], mtime=0) + gzip.compress(raw[1536:], mtime=0))(b"".join(golden_members()) + b"\x00" * 1024),
        G)
    add("golden-tgz-trailing-after-end", "Golden tree; data after the tar end-of-archive marker is not read.", "tgz",
        tgz(*golden_members(), end=b"\x00" * 1024 + b"ignored trailing bytes"), G)
    add("golden-zip-flat", "Golden tree, flat .zip, stored.", "zip", golden_zip(), G)
    add("golden-zip-root", "Golden tree under pkg/ in a deflated .zip; pkg/SKILL.md exists, so the root is stripped.", "zip",
        golden_zip("pkg", zipfile.ZIP_DEFLATED), G)
    add("golden-zip-dir-entries", "Golden tree in a .zip with explicit directory entries (ignored).", "zip",
        zip_bytes([("scripts/", b""), ("a/", b""), ("a/b/", b"")] + list(GOLDEN_TREE)), G)

    # --- positive: other digests ------------------------------------------------------------------------------------------------
    add("single-empty-file", "A tree of one empty SKILL.md.", "tree", tree(("SKILL.md", b"")), D)
    add("framing-boundary-1", "Framing keeps path and content apart: {'ab': ''} ...", "tree", tree(("ab", b"")), D)
    add("framing-boundary-2", "... and {'a': 'b'} must differ (an unframed sha256(path||bytes) would collide).", "tree", tree(("a", b"b")), D)
    add("sort-utf8-bytewise", "Paths are sorted by their UTF-8 bytes: U+FF61 (EF BD A1) sorts before U+1F600 (F0 9F 98 80); UTF-16 "
        "order would reverse them.", "tree", tree(("\U0001F600.md", b"emoji"), ("\uFF61.md", b"halfwidth"), ("SKILL.md", b"x")), D)
    add("sort-case-bytewise", "Uppercase sorts before lowercase (bytewise), not case-insensitively.", "tgz",
        tgz(member("b.md", b"1"), member("SKILL.md", b"2"), member("A.md", b"3")), D)
    add("unicode-nfc-only", "A name in NFC (U+00E9). No Unicode normalization: compare unicode-nfd-only.", "tree",
        tree(("caf\u00e9.md", b"x")), D)
    add("unicode-nfd-only", "The same name in NFD (e + U+0301) gives a different digest.", "tree", tree(("cafe\u0301.md", b"x")), D)
    add("root-not-stripped-lowercase-skill-md", "All files under pkg/, but the entrypoint is pkg/skill.md (wrong case): the root is NOT "
        "stripped (exact-case SKILL.md only).", "tgz", tgz(member("pkg/skill.md", b"# s\n"), member("pkg/x.txt", b"x")), D)
    add("root-not-stripped-nested-entrypoint", "All files under pkg/, but SKILL.md is only at pkg/sub/SKILL.md: not stripped.", "tgz",
        tgz(member("pkg/sub/SKILL.md", b"# s\n"), member("pkg/x.txt", b"x")), D)
    add("root-not-stripped-two-tops", "Two top-level directories: not stripped.", "zip", zip_bytes([("a/SKILL.md", b"# s\n"), ("b/x", b"x")]),
        D)
    add("root-not-stripped-top-level-file", "A top-level file next to pkg/: not stripped.", "tgz",
        tgz(member("pkg/SKILL.md", b"# s\n"), member("README.md", b"r")), D)
    add("root-stripped-once", "outer/SKILL.md and outer/inner/SKILL.md: exactly one level is stripped (SKILL.md, inner/SKILL.md).", "tgz",
        tgz(member("outer/SKILL.md", b"1"), member("outer/inner/SKILL.md", b"2")), D)
    add("root-stripped-equals-flat", "outer/SKILL.md + outer/inner/SKILL.md stripped equals the flat tree SKILL.md + inner/SKILL.md.",
        "tree", tree(("SKILL.md", b"1"), ("inner/SKILL.md", b"2")), D)
    add("directory-empty-subdir-ignored", "A tree with an empty directory: directories are not part of the digest.", "tree",
        tree(("SKILL.md", b"x"), {"path": "empty", "type": "dir"}), D)
    add("directory-no-empty-subdir", "The same tree without the empty directory has the same digest.", "tree", tree(("SKILL.md", b"x")), D)
    add("tgz-pax-long-path", "A 150-byte path carried in a pax 'path' record.", "tgz",
        tgz(member("SKILL.md", b"x"), member("d/" + "n" * 140 + ".txt", b"long")), D)
    add("limits-at-bound", "A 4-byte file with max_file_bytes=4 is accepted (limits refuse only above the bound).", "tgz",
        tgz(member("SKILL.md", b"1234")), D, limits={"max_file_bytes": 4})

    # --- negative: member types ------------------------------------------------------------------------------------------------
    add("tgz-symlink", "A symlink member is refused, never skipped.", "tgz",
        tgz(member("SKILL.md", b"x"), member("link", typeflag=b"2", linkname=b"SKILL.md")), R("non_regular"))
    add("tgz-symlink-escape", "A symlink pointing outside the tree.", "tgz",
        tgz(member("SKILL.md", b"x"), member("etc", typeflag=b"2", linkname=b"/etc")), R("non_regular"))
    add("tgz-hardlink", "A hard link member.", "tgz", tgz(member("SKILL.md", b"x"), member("h", typeflag=b"1", linkname=b"SKILL.md")),
        R("non_regular"))
    add("tgz-char-device", "A character device member.", "tgz", tgz(member("SKILL.md", b"x"), member("dev", typeflag=b"3")), R("non_regular"))
    add("tgz-block-device", "A block device member.", "tgz", tgz(member("SKILL.md", b"x"), member("blk", typeflag=b"4")), R("non_regular"))
    add("tgz-fifo", "A FIFO member.", "tgz", tgz(member("SKILL.md", b"x"), member("fifo", typeflag=b"6")), R("non_regular"))
    add("tgz-contiguous", "Typeflag '7' (contiguous file) is not a regular member here (Python's tarfile.isreg() would accept it).",
        "tgz", tgz(member("SKILL.md", b"x"), member("c", b"data", typeflag=b"7")), R("non_regular"))
    add("tgz-pax-global-header", "A pax global header ('g', as written by `git archive`) is refused: its records could rename every "
        "following member in some readers.", "tgz",
        tgz(tar_header(b"pax_global_header", b"g", len(pax_records({b"comment": b"x"}))) + _pad(pax_records({b"comment": b"x"})),
            member("SKILL.md", b"x")), R("pax_global_header"))
    add("tgz-dir-with-data", "A directory member that declares data.", "tgz",
        tgz(member("SKILL.md", b"x"), member("d/", b"abc", typeflag=b"5", size=3, force_data=True)), R("unsafe_path"))
    add("tgz-regular-trailing-slash", "A regular member (typeflag '0') whose name ends in '/'.", "tgz",
        tgz(member("SKILL.md", b"x"), member("x/", b"")), R("unsafe_path"))
    # --- negative: paths -------------------------------------------------------------------------------------------------------
    add("tgz-absolute", "An absolute member path.", "tgz", tgz(member("SKILL.md", b"x"), member("/etc/passwd", b"x")), R("unsafe_path"))
    add("tgz-dotdot-escape", "A path escaping the root.", "tgz", tgz(member("SKILL.md", b"x"), member("../evil", b"x")), R("unsafe_path"))
    add("tgz-dotdot-inner-escape", "'a/../../evil' escapes after cleaning.", "tgz",
        tgz(member("SKILL.md", b"x"), member("a/../../evil", b"x")), R("unsafe_path"))
    add("tgz-dotdot-inside", "'a/../b' stays inside after cleaning but any '..' segment is refused.", "tgz",
        tgz(member("SKILL.md", b"x"), member("a/../b", b"x")), R("unsafe_path"))
    add("tgz-dotdot-dir-member", "A directory member '../' is validated and refused even though directories are not digested.", "tgz",
        tgz(member("../", typeflag=b"5"), member("SKILL.md", b"x")), R("unsafe_path"))
    add("tgz-backslash", "A backslash in a name (a separator on Windows).", "tgz", tgz(member("SKILL.md", b"x"), member("a\\b.txt", b"x")),
        R("unsafe_path"))
    add("tgz-drive-letter", "A drive-letter path.", "tgz", tgz(member("SKILL.md", b"x"), member("C:/x.txt", b"x")), R("unsafe_path"))
    add("tgz-control-char", "A newline in a name.", "tgz", tgz(member("SKILL.md", b"x"), member("a\nb.txt", b"x")), R("unsafe_path"))
    add("tgz-dot-only", "A regular member named '.'.", "tgz", tgz(member("SKILL.md", b"x"), member(".", b"x")), R("unsafe_path"))
    add("tgz-invalid-utf8", "A name that is not valid UTF-8.", "tgz", tgz(member("SKILL.md", b"x"), member(b"bad\xff.txt", b"x", long="raw")),
        R("invalid_name_encoding"))
    add("tgz-pax-nul", "A pax path containing NUL.", "tgz",
        tgz(member("SKILL.md", b"x"), tar_header(b"PaxHeaders/x", b"x", len(pax_records({b"path": b"a\x00b"}))) +
            _pad(pax_records({b"path": b"a\x00b"})) + tar_header(b"ab", b"0", 1) + _pad(b"x")), R("unsafe_path"))
    # --- negative: collisions --------------------------------------------------------------------------------------------------
    add("tgz-duplicate", "The same path twice (a tar extractor keeps the last one).", "tgz",
        tgz(member("SKILL.md", b"x"), member("SKILL.md", b"y")), R("collision"))
    add("tgz-duplicate-after-cleaning", "'a/b' and 'a//b' are the same path after cleaning.", "tgz",
        tgz(member("SKILL.md", b"x"), member("a/b", b"1"), member("a//b", b"2")), R("collision"))
    add("tgz-case-collision", "README.md and readme.md collide on case-insensitive file systems.", "tgz",
        tgz(member("SKILL.md", b"x"), member("README.md", b"1"), member("readme.md", b"2")), R("collision"))
    add("tgz-case-collision-unicode", "\u00c4.md and \u00e4.md collide (simple lowercase mapping).", "tgz",
        tgz(member("SKILL.md", b"x"), member("\u00c4.md", b"1"), member("\u00e4.md", b"2")), R("collision"))
    add("tgz-case-collision-dotted-i", "U+0130 (\u0130) lowercases to 'i' under the simple mapping, so \u0130.md and i.md collide.", "tgz",
        tgz(member("SKILL.md", b"x"), member("\u0130.md", b"1"), member("i.md", b"2")), R("collision"))
    add("tgz-nfc-nfd-collision", "caf\u00e9.md (NFC) and cafe\u0301.md (NFD) collide on normalizing file systems.", "tgz",
        tgz(member("SKILL.md", b"x"), member("caf\u00e9.md", b"1"), member("cafe\u0301.md", b"2")), R("collision"))
    add("tgz-file-dir-conflict", "'a' is a file and the parent directory of 'a/b'.", "tgz",
        tgz(member("SKILL.md", b"x"), member("a", b"1"), member("a/b", b"2")), R("file_dir_conflict"))
    add("tgz-file-dir-conflict-case", "'A' is a file and 'a/b' needs directory 'a'.", "tgz",
        tgz(member("SKILL.md", b"x"), member("A", b"1"), member("a/b", b"2")), R("file_dir_conflict"))
    add("tgz-file-dir-member-conflict", "'d' is a file and also a directory member 'd/'.", "tgz",
        tgz(member("SKILL.md", b"x"), member("d/", typeflag=b"5"), member("d", b"1")), R("file_dir_conflict"))
    # --- negative: empty, malformed, limits ------------------------------------------------------------------------------------
    add("tgz-empty", "An archive with only directory members has no regular file.", "tgz", tgz(member("pkg/", typeflag=b"5")),
        R("empty_tree"))
    add("tgz-no-members", "An archive with no members at all.", "tgz", tgz(), R("empty_tree"))
    add("directory-empty", "An empty directory.", "tree", [], R("empty_tree"))
    add("tgz-bad-checksum", "A member header with a wrong checksum after a valid member.", "tgz",
        tgz(member("SKILL.md", b"x"), tar_header(b"x.txt", b"0", 1, bad_checksum=True) + _pad(b"x")), R("invalid_archive"))
    add("tgz-truncated-member", "A member whose data is cut off.", "tgz",
        tgz(member("SKILL.md", b"x"), tar_header(b"x.txt", b"0", 2000) + b"y" * 100, end=b""), R("invalid_archive"))
    add("tgz-not-gzip", "A .tgz that is not gzip.", "tgz", b"PK\x03\x04 not gzip", R("invalid_archive"))
    add("limit-file-size", "A 5-byte file with max_file_bytes=4.", "tgz", tgz(member("SKILL.md", b"12345")), R("limit_exceeded"),
        limits={"max_file_bytes": 4})
    add("limit-total-size", "Two 3-byte files with max_total_bytes=5.", "tgz", tgz(member("SKILL.md", b"123"), member("b", b"456")),
        R("limit_exceeded"), limits={"max_total_bytes": 5})
    add("limit-entries", "Three members (one a directory) with max_entries=2: directory members count.", "tgz",
        tgz(member("d/", typeflag=b"5"), member("SKILL.md", b"1"), member("d/x", b"2")), R("limit_exceeded"), limits={"max_entries": 2})
    # --- negative: zip -----------------------------------------------------------------------------------------------------------
    add("zip-symlink", "A zip entry whose Unix mode is a symlink.", "zip",
        zip_bytes([("SKILL.md", b"x"), ({"name": "link", "create_system": 3, "external_attr": (stat.S_IFLNK | 0o777) << 16}, b"SKILL.md")]),
        R("non_regular"))
    add("zip-dos-dir-attribute", "A zip entry without a trailing '/' but with the MS-DOS directory attribute.", "zip",
        zip_bytes([("SKILL.md", b"x"), ({"name": "d", "create_system": 0, "external_attr": 0x10}, b"")]), R("non_regular"))
    add("zip-dir-with-data", "A zip directory entry ('d/') that carries data.", "zip",
        patch(zip_bytes([("SKILL.md", b"x"), ("dX", b"abc")]), b"dX", b"d/"), R("unsafe_path"))
    add("zip-encrypted", "An entry flagged as encrypted.", "zip",
        set_zip_flag(zip_bytes([("SKILL.md", b"x"), ("e.txt", b"x")]), b"e.txt", 0x1), R("zip_encrypted"))
    add("zip-bzip2", "An entry compressed with bzip2 (only stored and deflate are allowed).", "zip",
        zip_bytes([("SKILL.md", b"x"), ({"name": "b.txt", "compress_type": zipfile.ZIP_BZIP2, "create_system": 3}, b"x" * 10)]),
        R("zip_unsupported_method"))
    add("zip-absolute", "An absolute zip entry name.", "zip", patch(zip_bytes([("SKILL.md", b"x"), ("Xetc/x", b"x")]), b"Xetc/x", b"/etc/x"),
        R("unsafe_path"))
    add("zip-dotdot", "A zip entry escaping the root.", "zip", zip_bytes([("SKILL.md", b"x"), ("../x", b"x")]), R("unsafe_path"))
    add("zip-nul", "A NUL byte in a zip entry name (Python's zipfile silently truncates there).", "zip",
        patch(zip_bytes([("SKILL.md", b"x"), ("aXb.txt", b"x")]), b"aXb.txt", b"a\x00b.txt"), R("unsafe_path"))
    add("zip-name-mismatch", "The local header names a different file than the central directory.", "zip",
        patch(zip_bytes([("SKILL.md", b"x"), ("aaaa.md", b"x")]), b"aaaa.md", b"bbbb.md", 1), R("zip_name_mismatch"))
    add("zip-non-ascii-without-utf8-flag", "A non-ASCII name without the UTF-8 flag (readers disagree: CP437 or raw bytes).", "zip",
        clear_utf8_flag(zip_bytes([("SKILL.md", b"x"), ("\u00e9.md", b"x")])), R("invalid_name_encoding"))
    add("zip-case-collision", "README.md and readme.md in a zip.", "zip", zip_bytes([("SKILL.md", b"x"), ("README.md", b"1"), ("readme.md", b"2")]),
        R("collision"))
    add("zip-not-zip", "A .zip that is not a zip archive.", "zip", b"\x1f\x8b not a zip", R("invalid_archive"))
    # --- negative: directory form ----------------------------------------------------------------------------------------------
    add("directory-symlink", "A symlink inside the directory.", "tree",
        tree(("SKILL.md", b"x"), {"path": "link.md", "type": "symlink", "target": "SKILL.md"}), R("non_regular"))
    add("directory-symlink-dir", "A symlink to a directory.", "tree",
        tree(("SKILL.md", b"x"), {"path": "sub", "type": "dir"}, {"path": "alias", "type": "symlink", "target": "sub"}), R("non_regular"))
    add("directory-case-collision", "README.md and readme.md side by side (only creatable on a case-sensitive file system).", "tree",
        tree(("SKILL.md", b"x"), ("README.md", b"1"), ("readme.md", b"2")), R("collision"), requires=["case_sensitive_fs"])
    add("directory-nfc-nfd-collision", "NFC and NFD spellings side by side (only creatable on a normalization-preserving file system).",
        "tree", tree(("SKILL.md", b"x"), ("caf\u00e9.md", b"1"), ("cafe\u0301.md", b"2")), R("collision"),
        requires=["normalization_preserving_fs"])
    add("directory-backslash", "A file name containing a backslash (only creatable on POSIX file systems).", "tree",
        tree(("SKILL.md", b"x"), ("a\\b.txt", b"1")), R("unsafe_path"), requires=["posix_fs"])
    return C


# ------------------------------------------------------------------------------------------------------------------------------- run

def limits_of(v: dict) -> td.Limits:
    return td.Limits(**(v.get("limits") or {}))


def materialize(entries: list[dict], root: Path) -> None:
    for e in entries:
        p = root / e["path"]
        p.parent.mkdir(parents=True, exist_ok=True)
        if e["type"] == "dir":
            p.mkdir(exist_ok=True)
        elif e["type"] == "symlink":
            os.symlink(e["target"], p)
        else:
            p.write_bytes(base64.b64decode(e["data_b64"]))


def evaluate(v: dict) -> dict:
    """Run one vector (committed JSON form) through the reference implementation."""
    lim = limits_of(v)
    try:
        if v["form"] == "tree":
            with tempfile.TemporaryDirectory() as tmp:
                materialize(v["tree"], Path(tmp))
                return {"digest": td.digest_directory(tmp, lim)}
        data = base64.b64decode(v["archive_b64"])
        return {"digest": td.digest_archive("package." + v["form"], data, lim)}
    except td.Refused as e:
        return {"refusal": e.code}


def build() -> dict:
    vectors = []
    seen = set()
    for c in cases():
        assert c["id"] not in seen, c["id"]
        seen.add(c["id"])
        v = {"id": c["id"], "description": c["description"], "form": c["form"]}
        if c["form"] == "tree":
            v["tree"] = c["data"]
        else:
            v["archive_b64"] = b64(c["data"])
        if c["limits"]:
            v["limits"] = c["limits"]
        if c["requires"]:
            v["requires"] = c["requires"]
        got = evaluate(v)
        kind = c["intent"][0]
        if kind == "golden" and got != {"digest": GOLDEN_DIGEST}:
            raise SystemExit(f"{c['id']}: expected the golden digest, got {got}")
        if kind == "digest" and "digest" not in got:
            raise SystemExit(f"{c['id']}: expected a digest, got {got}")
        if kind == "refuse" and got != {"refusal": c["intent"][1]}:
            raise SystemExit(f"{c['id']}: expected refusal {c['intent'][1]}, got {got}")
        v["expect"] = got
        vectors.append(v)
    by_id = {v["id"]: v["expect"] for v in vectors}
    # cross-vector relations the spec states
    assert by_id["framing-boundary-1"] != by_id["framing-boundary-2"]
    assert by_id["unicode-nfc-only"] != by_id["unicode-nfd-only"]
    assert by_id["root-stripped-once"] == by_id["root-stripped-equals-flat"]
    assert by_id["directory-empty-subdir-ignored"] == by_id["directory-no-empty-subdir"]
    return {
        "$schema": "../schemas/tree-digest-vectors.schema.json",
        "title": "skill tree digest test vectors",
        "spec": "docs/tree-digest.md",
        "spec_version": 1,
        "generated_by": "tools/gen_tree_digest_vectors.py",
        "golden_digest": GOLDEN_DIGEST,
        "default_limits": {
            "max_archive_bytes": td.Limits.max_archive_bytes, "max_file_bytes": td.Limits.max_file_bytes,
            "max_total_bytes": td.Limits.max_total_bytes, "max_entries": td.Limits.max_entries,
            "max_header_bytes": td.Limits.max_header_bytes,
        },
        "refusal_codes": sorted(td.Refused.CODES),
        "vectors": vectors,
    }


def render(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=True) + "\n"


def check() -> int:
    committed = json.loads(OUT.read_text())
    errors = []
    if committed.get("golden_digest") != GOLDEN_DIGEST:
        errors.append("golden_digest differs from the skil/skrun constant")
    for v in committed["vectors"]:
        got = evaluate(v)
        want = v["expect"]
        if got != want:
            errors.append(f"{v['id']}: reference implementation gives {got}, vector expects {want}")
    fresh = build()
    want_map = {v["id"]: v["expect"] for v in fresh["vectors"]}
    have_map = {v["id"]: v["expect"] for v in committed["vectors"]}
    if want_map != have_map:
        missing = sorted(set(want_map) - set(have_map))
        extra = sorted(set(have_map) - set(want_map))
        changed = sorted(k for k in set(want_map) & set(have_map) if want_map[k] != have_map[k])
        errors.append(f"committed vectors are stale: missing={missing} extra={extra} changed={changed} (run make vectors)")
    for k in ("default_limits", "refusal_codes", "spec_version"):
        if committed.get(k) != fresh[k]:
            errors.append(f"{k} differs from the generator")
    for e in errors:
        print("FAIL", e, file=sys.stderr)
    if not errors:
        print(f"tree-digest vectors: OK ({len(committed['vectors'])} vectors)")
    return 1 if errors else 0


def main(argv: list[str]) -> int:
    if argv == ["--check"]:
        return check()
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(render(build()))
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
