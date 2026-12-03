"""Tests for SPEC.md criterion 14.11 (deploy files)."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def is_ignored(name: str) -> bool:
    result = subprocess.run(["git", "check-ignore", "-q", name], cwd=ROOT)
    assert result.returncode in (0, 1), "git check-ignore failed"
    return result.returncode == 0


@pytest.mark.parametrize(
    "name",
    ["rag-key.pem", "rag.tar.gz", "qdrant_data.tgz", "study_data.tgz", "backups/old.tar.gz", "keys/other.pem"],
)
def test_gitignore_ignores_keys_and_backups(name: str) -> None:
    assert is_ignored(name)


@pytest.mark.parametrize("name", ["README.md", "app/main.py", "Caddyfile", "pem.txt", "notes.gz"])
def test_gitignore_does_not_ignore_normal_files(name: str) -> None:
    # Guards behaviour that must not change.
    assert not is_ignored(name)


def caddy_lines() -> list[str]:
    text = (ROOT / "Caddyfile").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if not line.strip().startswith("#")]


def header_value(name: str) -> str | None:
    for line in caddy_lines():
        match = re.fullmatch(rf'(?:header\s+)?\+?"?{re.escape(name)}"?\s+(.+)', line, re.IGNORECASE)
        if match:
            return match.group(1).strip().strip('"')
    return None


def test_caddyfile_sends_strict_transport_security() -> None:
    value = header_value("Strict-Transport-Security")
    assert value is not None
    assert "max-age=" in value


def test_caddyfile_sends_x_frame_options_deny() -> None:
    assert header_value("X-Frame-Options") == "DENY"


def test_caddyfile_sends_nosniff() -> None:
    assert header_value("X-Content-Type-Options") == "nosniff"


def test_caddyfile_sends_referrer_policy_same_origin() -> None:
    assert header_value("Referrer-Policy") == "same-origin"


def test_caddyfile_still_proxies_to_the_app_and_caps_uploads() -> None:
    # Guards behaviour that must not change.
    text = "\n".join(caddy_lines())
    assert "reverse_proxy app:8000" in text
    assert "max_size 11MB" in text
