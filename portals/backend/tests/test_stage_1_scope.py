from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_stage_1_skeleton_does_not_copy_source_domain_modules() -> None:
    app_files = [
        path
        for path in (PROJECT_ROOT / "src" / "app").rglob("*")
        if path.is_file() and path.suffix == ".py"
    ]
    joined_paths = "\n".join(str(path.relative_to(PROJECT_ROOT)).lower() for path in app_files)

    forbidden_terms = (
        "aml",
        "cashdesk",
        "order",
        "psp",
        "settlement",
        "sumsub",
        "merchant_compliance",
    )
    for term in forbidden_terms:
        assert term not in joined_paths
