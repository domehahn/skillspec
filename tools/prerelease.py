"""Reference implementation of docs/prerelease.md (contract version 1). Pure functions, no I/O."""
import re

_NUM = r"0|[1-9]\d*"
_PRE_ID = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(rf"^(?:{_NUM})\.(?:{_NUM})\.(?:{_NUM})(?:-(?P<pre>{_PRE_ID}(?:\.{_PRE_ID})*))?(?P<build>\+[0-9A-Za-z.-]*)?$")
PRODUCTION_NAMES = ("production", "prod")


def is_production(environment: str, production_mode: bool = False) -> bool:
    return production_mode or (environment or "").strip().lower() in PRODUCTION_NAMES


def classify(version: str) -> str:
    """-> "stable" | "prerelease" | "invalid" (build metadata is invalid, section 1.2)."""
    m = SEMVER.fullmatch(version) if isinstance(version, str) else None
    if not m or m["build"] is not None:
        return "invalid"
    return "prerelease" if m["pre"] else "stable"


def check_config(authorized) -> str | None:
    if any(is_production(e) for e in authorized):
        return "config-production-authorized"
    return None


def admit(version, environment: str, authorized=(), production_mode: bool = False, signed_version=None,
          require_signed_version: bool = False) -> str:
    """-> "admit" or a reason code of section 6."""
    if (err := check_config(authorized)):
        return err
    prod = is_production(environment, production_mode)
    if version in (None, ""):
        return "version-missing" if prod else "admit"
    kind = classify(version)
    if kind == "invalid":
        return "version-invalid"
    if kind == "prerelease":
        if prod:
            return "prerelease-in-production"
        if environment not in authorized:
            return "prerelease-not-authorized"
    if signed_version is not None and signed_version != version:
        return "evidence-version-mismatch"
    if require_signed_version and signed_version is None:
        return "evidence-version-unsigned"
    return "admit"
