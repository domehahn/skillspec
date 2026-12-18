#!/usr/bin/env python3
"""Reference implementation of the skill tree digest (docs/tree-digest.md).

This module is the executable form of the normative text. It exists to generate and self-check vectors/tree-digest.json; it is not a library
the toolchain imports (decision D1: every implementer carries its own code and pins the shared vectors). Standard library only.

Usage:
    python3 tools/treedigest.py <package.tgz|package.tar.gz|package.zip|directory>
"""
from __future__ import annotations

import hashlib
import os
import stat
import struct
import sys
import unicodedata
import zlib
from dataclasses import dataclass, field

__all__ = ["Limits", "Refused", "frame", "digest_archive", "digest_tgz", "digest_zip", "digest_directory", "collision_key"]


@dataclass(frozen=True)
class Limits:
    """Policy limits (docs/tree-digest.md §6). Exceeding one is a refusal, never a truncation."""

    max_archive_bytes: int = 100 << 20
    max_file_bytes: int = 4 << 20
    max_total_bytes: int = 100 << 20
    max_entries: int = 10_000
    max_header_bytes: int = 1 << 20  # one pax extended header or GNU long name


class Refused(Exception):
    """The input does not denote a tree; `code` is one of the refusal codes of docs/tree-digest.md §7."""

    CODES = frozenset({
        "invalid_archive", "unsupported_format", "non_regular", "unsafe_path", "invalid_name_encoding", "collision",
        "file_dir_conflict", "empty_tree", "limit_exceeded", "pax_global_header", "zip_name_mismatch", "zip_encrypted",
        "zip_unsupported_method",
    })

    def __init__(self, code: str, detail: str = ""):
        assert code in self.CODES, code
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


# ------------------------------------------------------------------------------------------------------------------------------- framing

def frame(files: list[tuple[str, bytes]]) -> str:
    """§2: sha256 over the files sorted bytewise by the UTF-8 encoding of their path, each framed "path\\0<p>\\0" + bytes + "\\0end\\0"."""
    h = hashlib.sha256()
    for p, data in sorted(files, key=lambda f: f[0].encode("utf-8")):
        h.update(b"path\x00" + p.encode("utf-8") + b"\x00")
        h.update(data)
        h.update(b"\x00end\x00")
    return "sha256:" + h.hexdigest()


# ------------------------------------------------------------------------------------------------------------------------------- names

def _simple_lower(s: str) -> str:
    """Per code point simple lowercase mapping (UnicodeData field 13), which is what Go's strings.ToLower does. Python's str.lower applies the
    full mapping (SpecialCasing); the only unconditional difference is U+0130, whose simple lowercase is U+0069."""
    out = []
    for ch in s:
        if ch == "\u0130":
            out.append("i")
            continue
        low = ch.lower()
        out.append(low if len(low) == 1 else ch)
    return "".join(out)


def collision_key(path: str) -> str:
    """§4.4: two paths collide when their keys are equal. key = simple-lowercase(NFC(path))."""
    return _simple_lower(unicodedata.normalize("NFC", path))


def _is_control(ch: str) -> bool:
    o = ord(ch)
    return o < 0x20 or 0x7F <= o <= 0x9F


def clean_member_path(name: str, *, directory: bool) -> str:
    """§4.2: validate and clean one member name. Returns the cleaned relative slash path ("" only for a directory member that names the root)."""
    if any(0xD800 <= ord(c) <= 0xDFFF for c in name):
        raise Refused("invalid_name_encoding", repr(name))
    if "\x00" in name or any(_is_control(c) for c in name):
        raise Refused("unsafe_path", f"control character in {name!r}")
    if "\\" in name:
        raise Refused("unsafe_path", f"backslash in {name!r}")
    if name.startswith("/"):
        raise Refused("unsafe_path", f"absolute path {name!r}")
    if len(name) >= 2 and name[1] == ":" and name[0].isascii() and name[0].isalpha():
        raise Refused("unsafe_path", f"drive-letter path {name!r}")
    if not directory and name.endswith("/"):
        raise Refused("unsafe_path", f"regular member with a trailing slash {name!r}")
    segments = []
    for seg in name.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise Refused("unsafe_path", f"'..' segment in {name!r}")
        segments.append(seg)
    if not segments and not directory:
        raise Refused("unsafe_path", f"empty path {name!r}")
    return "/".join(segments)


# ------------------------------------------------------------------------------------------------------------------------------- tree

def _finish(files: list[tuple[str, bytes]], dirs: list[str], *, strip_root: bool) -> str:
    """§4.4–§4.6 on the collected members, then §2."""
    if not files:
        raise Refused("empty_tree")
    keys: dict[str, str] = {}
    for p, _ in files:
        k = collision_key(p)
        if k in keys:
            raise Refused("collision", f"{keys[k]!r} and {p!r}")
        keys[k] = p
    for p, _ in files:
        parts = p.split("/")
        for i in range(1, len(parts)):
            prefix = collision_key("/".join(parts[:i]))
            if prefix in keys:
                raise Refused("file_dir_conflict", f"{keys[prefix]!r} is a file and a directory of {p!r}")
    for d in dirs:
        if d and collision_key(d) in keys:
            raise Refused("file_dir_conflict", f"{d!r} is a directory member and a file")
    if strip_root:
        files = _strip_packaging_root(files)
    return frame(files)


def _strip_packaging_root(files: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """§4.6: one shared top-level directory is removed when every file lies below it and <dir>/SKILL.md (exact case) is one of the files."""
    first = {p.split("/", 1)[0] if "/" in p else None for p, _ in files}
    if len(first) != 1 or None in first:
        return files
    (root,) = first
    if not any(p == root + "/SKILL.md" for p, _ in files):
        return files
    return [(p[len(root) + 1:], d) for p, d in files]


class _Collector:
    def __init__(self, limits: Limits):
        self.limits = limits
        self.files: list[tuple[str, bytes]] = []
        self.dirs: list[str] = []
        self.total = 0
        self.entries = 0

    def count_entry(self):
        self.entries += 1
        if self.entries > self.limits.max_entries:
            raise Refused("limit_exceeded", "too many archive members")

    def check_size(self, path: str, size: int):
        if size < 0 or size > self.limits.max_file_bytes:
            raise Refused("limit_exceeded", f"member too large: {path!r}")
        self.total += size
        if self.total > self.limits.max_total_bytes:
            raise Refused("limit_exceeded", "total size")


# ------------------------------------------------------------------------------------------------------------------------------- tar

class _GzipStream:
    """Streaming gunzip over all gzip members (like Go's gzip.Reader in multistream mode). Only what the tar reader asks for is inflated, so
    nothing after the tar end-of-archive marker is ever read (docs/tree-digest.md §5.1)."""

    def __init__(self, data: bytes):
        self._rest = data
        self._buf = b""
        self._d = None
        self._started = False

    def read(self, n: int) -> bytes:
        while len(self._buf) < n:
            if self._d is None:
                if not self._rest:
                    if not self._started:
                        raise Refused("invalid_archive", "empty gzip stream")
                    break
                if self._rest[:2] != b"\x1f\x8b":
                    raise Refused("invalid_archive", "not gzip data")
                self._d = zlib.decompressobj(wbits=31)
                self._started = True
            if self._d.unconsumed_tail:
                inp = self._d.unconsumed_tail
            else:
                inp, self._rest = self._rest[:65536], self._rest[65536:]
            try:
                out = self._d.decompress(inp, n - len(self._buf) + 65536)
            except zlib.error as e:
                raise Refused("invalid_archive", f"gzip: {e}") from None
            self._buf += out
            if self._d.eof:
                self._rest = self._d.unused_data + self._rest
                self._d = None
            elif not inp and not out:
                raise Refused("invalid_archive", "truncated gzip stream")
        out, self._buf = self._buf[:n], self._buf[n:]
        return out


def _octal(field: bytes, what: str) -> int:
    if field and field[0] & 0x80:  # base-256 (GNU/star)
        if field[0] & 0x40:
            raise Refused("invalid_archive", f"negative {what}")
        v = field[0] & 0x3F
        for b in field[1:]:
            v = (v << 8) | b
        return v
    s = field.split(b"\x00", 1)[0].strip(b" ")
    if not s:
        return 0
    try:
        return int(s, 8)
    except ValueError:
        raise Refused("invalid_archive", f"bad {what} field") from None


def _nts(field: bytes) -> bytes:
    return field.split(b"\x00", 1)[0]


def _decode_name(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("invalid_name_encoding", repr(raw)) from None


def _parse_pax(data: bytes) -> dict[bytes, bytes]:
    out = {}
    pos = 0
    while pos < len(data):
        sp = data.find(b" ", pos)
        if sp < 0:
            raise Refused("invalid_archive", "malformed pax record")
        try:
            length = int(data[pos:sp])
        except ValueError:
            raise Refused("invalid_archive", "malformed pax record") from None
        rec = data[pos:pos + length]
        if length <= sp - pos + 1 or len(rec) != length or not rec.endswith(b"\n") or b"=" not in rec[sp - pos + 1:]:
            raise Refused("invalid_archive", "malformed pax record")
        key, value = rec[sp - pos + 1:-1].split(b"=", 1)
        out[key] = value
        pos += length
    return out


def digest_tgz(data: bytes, limits: Limits = Limits()) -> str:
    """§5.1."""
    if len(data) > limits.max_archive_bytes:
        raise Refused("limit_exceeded", "archive size")
    gz = _GzipStream(data)
    c = _Collector(limits)
    pending_name: bytes | None = None
    pending_size: int | None = None
    while True:
        hdr = gz.read(512)
        if not hdr:
            break  # end of stream at a block boundary: tolerated like a missing end-of-archive marker
        if len(hdr) < 512:
            raise Refused("invalid_archive", "truncated tar header")
        if hdr == b"\x00" * 512:
            nxt = gz.read(512)
            if nxt and nxt != b"\x00" * 512:
                raise Refused("invalid_archive", "zero block followed by a non-zero block")
            break  # end-of-archive; nothing after it is read
        want = _octal(hdr[148:156], "checksum")
        unsigned = sum(hdr[:148]) + 8 * 32 + sum(hdr[156:])
        signed = sum(struct.unpack("148b", hdr[:148])) + 8 * 32 + sum(struct.unpack("356b", hdr[156:]))
        if want not in (unsigned, signed):
            raise Refused("invalid_archive", "tar header checksum mismatch")
        typeflag = hdr[156:157]
        size = _octal(hdr[124:136], "size")
        magic = hdr[257:265]
        name = _nts(hdr[0:100])
        if magic[:6] == b"ustar\x00":
            prefix = _nts(hdr[345:500])
            if prefix:
                name = prefix + b"/" + name
        if typeflag in (b"x", b"L"):
            if size > limits.max_header_bytes:
                raise Refused("limit_exceeded", "extended header too large")
            body = gz.read(size)
            if len(body) != size:
                raise Refused("invalid_archive", "truncated extended header")
            gz.read((512 - size % 512) % 512)
            if typeflag == b"L":
                pending_name = _nts(body)
            else:
                rec = _parse_pax(body)
                if b"path" in rec:
                    pending_name = rec[b"path"]
                if b"size" in rec:
                    try:
                        pending_size = int(rec[b"size"])
                    except ValueError:
                        raise Refused("invalid_archive", "bad pax size") from None
            continue
        if typeflag == b"g":
            raise Refused("pax_global_header")
        if pending_name is not None:
            name, pending_name = pending_name, None
        if pending_size is not None:
            size, pending_size = pending_size, None
        text = _decode_name(name)
        if typeflag == b"\x00" and text.endswith("/"):
            typeflag = b"5"
        if typeflag == b"5":
            c.count_entry()
            if size != 0:
                raise Refused("unsafe_path", f"directory member with data {text!r}")
            c.dirs.append(clean_member_path(text, directory=True))
            continue
        if typeflag not in (b"0", b"\x00"):
            raise Refused("non_regular", f"type {typeflag!r} member {text!r}")
        c.count_entry()
        path = clean_member_path(text, directory=False)
        c.check_size(path, size)
        body = gz.read(size)
        if len(body) != size:
            raise Refused("invalid_archive", f"truncated member {path!r}")
        gz.read((512 - size % 512) % 512)
        c.files.append((path, body))
    if pending_name is not None or pending_size is not None:
        raise Refused("invalid_archive", "extended header without a member")
    return _finish(c.files, c.dirs, strip_root=True)


# ------------------------------------------------------------------------------------------------------------------------------- zip

def digest_zip(data: bytes, limits: Limits = Limits()) -> str:
    """§5.2."""
    import io
    import zipfile

    if len(data) > limits.max_archive_bytes:
        raise Refused("limit_exceeded", "archive size")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError, UnicodeDecodeError) as e:
        if isinstance(e, UnicodeDecodeError):
            raise Refused("invalid_name_encoding", "zip name flagged UTF-8 is not UTF-8") from None
        raise Refused("invalid_archive", str(e)) from None
    c = _Collector(limits)
    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_entries:
            raise Refused("limit_exceeded", "too many archive members")
        for info in infos:
            raw = info.orig_filename.encode("utf-8") if info.flag_bits & 0x800 else info.orig_filename.encode("cp437")
            if not info.flag_bits & 0x800 and any(b >= 0x80 for b in raw):
                raise Refused("invalid_name_encoding", f"non-ASCII name without the UTF-8 flag {raw!r}")
            local = data[info.header_offset:info.header_offset + 30]
            if len(local) != 30 or local[:4] != b"PK\x03\x04":
                raise Refused("invalid_archive", "bad local header")
            nlen = struct.unpack("<H", local[26:28])[0]
            if data[info.header_offset + 30:info.header_offset + 30 + nlen] != raw:
                raise Refused("zip_name_mismatch", repr(raw))
            text = _decode_name(raw)
            c.count_entry()
            unix_type = stat.S_IFMT(info.external_attr >> 16) if info.create_system in (3, 19) else None
            dos_dir = info.create_system in (0, 11, 14) and bool(info.external_attr & 0x10)
            if text.endswith("/"):
                if (unix_type not in (None, 0, stat.S_IFDIR)) or info.file_size != 0:
                    raise Refused("unsafe_path", f"directory member with data or a non-directory type {text!r}")
                c.dirs.append(clean_member_path(text, directory=True))
                continue
            if unix_type not in (None, 0, stat.S_IFREG) or dos_dir:
                raise Refused("non_regular", text)
            if info.flag_bits & 0x1:
                raise Refused("zip_encrypted", text)
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise Refused("zip_unsupported_method", f"{text!r} method {info.compress_type}")
            path = clean_member_path(text, directory=False)
            c.check_size(path, info.file_size)
            try:
                with zf.open(info) as fh:
                    body = fh.read(limits.max_file_bytes + 1)
            except (zipfile.BadZipFile, OSError, zlib.error, EOFError, RuntimeError, NotImplementedError) as e:
                raise Refused("invalid_archive", f"{path!r}: {e}") from None
            if len(body) != info.file_size:
                raise Refused("invalid_archive", f"size mismatch {path!r}")
            c.files.append((path, body))
    return _finish(c.files, c.dirs, strip_root=True)


def digest_archive(name: str, data: bytes, limits: Limits = Limits()) -> str:
    """§5: the format is chosen by the (case-insensitive) suffix, never sniffed."""
    lower = name.lower()
    if lower.endswith(".tgz") or lower.endswith(".tar.gz"):
        return digest_tgz(data, limits)
    if lower.endswith(".zip"):
        return digest_zip(data, limits)
    raise Refused("unsupported_format", name)


# ------------------------------------------------------------------------------------------------------------------------------- directory

def digest_directory(root: str | os.PathLike, limits: Limits = Limits()) -> str:
    """§5.3: an unpacked tree on disk. The packaging-root rule does not apply (the directory is the tree)."""
    st = os.lstat(root)
    if not stat.S_ISDIR(st.st_mode):
        raise Refused("non_regular", "root is not a directory (or is a symlink)")
    c = _Collector(limits)
    rootb = os.fsencode(root)

    def walk(dirb: bytes, rel: list[str]):
        for entry in sorted(os.listdir(dirb)):
            try:
                seg = entry.decode("utf-8")
            except UnicodeDecodeError:
                raise Refused("invalid_name_encoding", repr(entry)) from None
            relpath = "/".join(rel + [seg])
            clean_member_path(relpath, directory=False)
            full = os.path.join(dirb, entry)
            est = os.lstat(full)
            c.count_entry()
            if stat.S_ISDIR(est.st_mode):
                c.dirs.append(relpath)
                walk(full, rel + [seg])
            elif stat.S_ISREG(est.st_mode):
                c.check_size(relpath, est.st_size)
                fd = os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise Refused("non_regular", relpath)
                    with os.fdopen(fd, "rb", closefd=False) as fh:
                        body = fh.read(limits.max_file_bytes + 1)
                finally:
                    os.close(fd)
                if len(body) > limits.max_file_bytes:
                    raise Refused("limit_exceeded", relpath)
                c.files.append((relpath, body))
            else:
                raise Refused("non_regular", relpath)

    walk(rootb, [])
    return _finish(c.files, c.dirs, strip_root=False)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    target = argv[0]
    try:
        if os.path.isdir(target) and not os.path.islink(target):
            print(digest_directory(target))
        else:
            with open(target, "rb") as fh:
                print(digest_archive(target, fh.read()))
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
