from __future__ import annotations

import json
import tomllib
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]


def _read(relative_path: str) -> str:
    return (WORKSPACE / relative_path).read_text(encoding="utf-8")


def test_backend_final_gate_owns_strict_type_and_coverage_checks() -> None:
    backend_config = tomllib.loads(_read("backend/pyproject.toml"))
    final_gate = _read("backend/scripts/final_gate.sh")

    assert backend_config["tool"]["coverage"]["run"]["branch"] is True
    assert backend_config["tool"]["coverage"]["report"]["fail_under"] == 90
    assert backend_config["tool"]["mypy"]["files"] == ["src/app", "scripts"]
    assert backend_config["tool"]["mypy"]["disallow_untyped_defs"] is True
    assert "pytest -p no:cacheprovider --cov=app --cov-branch" in final_gate
    assert "mypy src/app scripts" in final_gate
    assert "poetry check --lock" in final_gate


def test_both_portals_enforce_all_four_coverage_metrics() -> None:
    expected = "thresholds: { statements: 90, branches: 90, functions: 90, lines: 90 }"

    assert expected in _read("admin-portal/vite.config.ts")
    assert expected in _read("client-portal/vite.config.ts")


def test_browser_acceptance_is_deterministic_and_has_no_accessibility_waiver() -> None:
    package = json.loads(_read("qa/package.json"))
    playwright_config = _read("qa/playwright.config.ts")
    accessibility = _read("qa/tests/support/accessibility.ts")
    secure_test = _read("qa/tests/support/secureTest.ts")
    scenarios = _read("qa/tests/admin.spec.ts") + _read("qa/tests/client.spec.ts")

    assert "@playwright/test" in package["devDependencies"]
    assert "@axe-core/playwright" in package["devDependencies"]
    assert "workers: 1" in playwright_config
    assert "retries: 0" in playwright_config
    assert "forbidOnly: true" in playwright_config
    assert "screenshot: 'off'" in playwright_config
    assert "trace: 'off'" in playwright_config
    assert ".disableRules(" not in accessibility
    assert "wcag2aa" in accessibility
    assert "expectNoAccessibilityViolations" in scenarios
    assert "expectSensitiveValuesAbsentFromBrowserState" in scenarios
    assert "x-csrf-token" in scenarios.lower()
    assert "StrongPassword1" not in scenarios
    assert "secureFailureTeardown" in secure_test
    assert "page.goto('about:blank'" in secure_test


def test_release_orchestrator_is_bounded_and_cleans_every_disposable_resource() -> None:
    release_gate = _read("scripts/release_qa.sh")
    browser_gate = _read("qa/scripts/run_browser_acceptance.sh")

    assert "trap cleanup EXIT INT TERM HUP" in release_gate
    assert "docker image rm --force" in release_gate
    assert "docker compose" in release_gate
    assert release_gate.count("docker build --file") == 3
    assert "scripts/final_gate.sh" in release_gate
    assert "run_browser_acceptance.sh" in release_gate
    assert "npm --prefix" in release_gate and "--dry-run --offline" in release_gate

    assert "trap cleanup EXIT INT TERM HUP" in browser_gate
    assert "kill \"$process_id\"" in browser_gate
    assert "playwright test" in browser_gate
    assert "tsc --noEmit" in browser_gate


def test_release_orchestrator_refuses_unexpected_cleanup_paths() -> None:
    for script_path, prefix in (
        ("scripts/release_qa.sh", "otc-release-qa."),
        ("qa/scripts/run_browser_acceptance.sh", "otc-browser-qa."),
    ):
        script = _read(script_path)
        assert "mktemp -d" in script
        assert prefix in script
        assert "Refusing to remove unexpected" in script
