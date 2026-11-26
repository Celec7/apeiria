"""Build the checked-in runtime catalog from exact upstream JSON snapshots."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import ClassVar

from apeiria.files import write
from apeiria.models.catalog.types import CatalogBundle, build_catalog

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VERSIONS_PATH = Path(__file__).with_name("versions.json")
DEFAULT_OUTPUT = PROJECT_ROOT / "apeiria/models/data/catalog.json"


class CatalogGenerationError(Exception):
    """Report invalid snapshot inputs or an outdated generated catalog."""

    _messages: ClassVar[dict[str, str]] = {
        "source_too_large": "catalog source snapshot exceeds size limit",
        "pi_revision_mismatch": "Pi revision differs from the pinned catalog source",
        "output_mismatch": "generated model catalog differs from the checked-in file",
    }

    def __init__(self, code: str) -> None:
        """Choose one stable, non-sensitive maintenance diagnostic."""
        super().__init__(self._messages[code])


def _parser() -> argparse.ArgumentParser:
    """Define snapshot inputs and deterministic output controls."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dev", type=Path, required=True)
    parser.add_argument("--pi-catalog", type=Path, required=True)
    parser.add_argument("--pi-revision", required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true")
    return parser


def _read_json(path: Path) -> tuple[object, bytes]:
    """Read one bounded JSON snapshot without accepting non-UTF-8 content."""
    content = path.read_bytes()
    if len(content) > 32 * 1024 * 1024:
        raise CatalogGenerationError("source_too_large")
    return json.loads(content), content


def _pi_catalog_path(path: Path) -> Path:
    """Resolve a Pi output directory or direct models.all.json path."""
    if path.is_dir():
        return path / "models.all.json"
    return path


def _serialize(bundle: CatalogBundle) -> bytes:
    """Serialize the validated bundle in deterministic key order."""
    value = bundle.model_dump(mode="json")
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()


def generate(
    *,
    models_dev_path: Path,
    pi_catalog_path: Path,
    pi_revision: str,
    output_path: Path,
    check: bool = False,
) -> CatalogBundle:
    """Generate or verify the runtime catalog from pinned JSON inputs.

    Args:
        models_dev_path: Exact downloaded models.dev v2 JSON snapshot.
        pi_catalog_path: Pi public JSON output directory or models.all.json path.
        pi_revision: Full Pi source revision used to generate that output.
        output_path: Catalog file written into the runtime package.
        check: Compare against the existing output without writing it.

    Returns:
        The validated bundle represented by the output.

    Raises:
        ValueError: If source revisions or catalog data are invalid.
        OSError: If an input cannot be read or output cannot be published.
    """
    versions = json.loads(VERSIONS_PATH.read_text(encoding="utf-8"))
    if pi_revision != versions["pi_revision"]:
        raise CatalogGenerationError("pi_revision_mismatch")
    models_dev, models_dev_bytes = _read_json(models_dev_path)
    pi_catalog, pi_catalog_bytes = _read_json(_pi_catalog_path(pi_catalog_path))
    bundle = build_catalog(
        models_dev,
        pi_catalog,
        pi_revision=pi_revision,
        models_dev_sha256=hashlib.sha256(models_dev_bytes).hexdigest(),
        pi_catalog_sha256=hashlib.sha256(pi_catalog_bytes).hexdigest(),
    )
    content = _serialize(bundle)
    if check:
        if not output_path.exists() or output_path.read_bytes() != content:
            raise CatalogGenerationError("output_mismatch")
    else:
        write(output_path, content, replace=True)
    return bundle


def main() -> int:
    """Run the model-catalog maintenance command."""
    args = _parser().parse_args()
    try:
        bundle = generate(
            models_dev_path=args.models_dev,
            pi_catalog_path=args.pi_catalog,
            pi_revision=args.pi_revision,
            output_path=args.output,
            check=args.check,
        )
    except (CatalogGenerationError, OSError, ValueError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"Model catalog generation failed: {exc}\n")
        return 1
    sys.stdout.write(
        f"Validated {len(bundle.entries)} model candidates and "
        f"{len(bundle.presets)} supplier presets.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
