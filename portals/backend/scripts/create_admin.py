# ruff: noqa: E402

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLATFORM_ADMIN_CLI_PATH = PROJECT_ROOT / "scripts" / "platform_admin_cli.py"


class PlatformAdminCLIModule(Protocol):
    def main(self, argv: Sequence[str] | None = None) -> int: ...


def _load_platform_admin_cli_module() -> PlatformAdminCLIModule:
    spec = importlib.util.spec_from_file_location(
        "platform_admin_cli",
        PLATFORM_ADMIN_CLI_PATH,
    )
    assert spec is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(PlatformAdminCLIModule, module)


def main(argv: Sequence[str] | None = None) -> int:
    cli_module = _load_platform_admin_cli_module()
    forwarded_args = ["create", *(list(argv) if argv is not None else sys.argv[1:])]
    return cli_module.main(forwarded_args)


if __name__ == "__main__":
    raise SystemExit(main())
