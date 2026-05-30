from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services.cache_recovery import ManagedArtifactCache


class ManagedArtifactCacheTests(unittest.TestCase):
    def _validator(self, path: Path) -> None:
        if path.read_bytes() != b"valid":
            raise RuntimeError("corrupt")

    def test_ensure_valid_file_replaces_invalid_cached_artifact(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            cache = ManagedArtifactCache(
                root_getter=lambda: root,
                min_free_bytes=0,
                min_valid_files=1,
                namespace="test-cache",
            )
            destination = root / "artifact.bin"
            destination.write_bytes(b"bad")
            download_count = 0

            def _writer(path: Path) -> None:
                nonlocal download_count
                download_count += 1
                path.write_bytes(b"valid")

            resolved = cache.ensure_valid_file(
                canonical_name="artifact.bin",
                legacy_globs=(),
                patterns=("*.bin",),
                validator=self._validator,
                writer=_writer,
                product_id="artifact",
                error_message="failed",
            )
            resolved_name = resolved.name
            resolved_bytes = resolved.read_bytes()

        self.assertEqual(resolved_name, "artifact.bin")
        self.assertEqual(download_count, 1)
        self.assertEqual(resolved_bytes, b"valid")

    def test_write_atomic_cleans_partial_file_after_failure(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            cache = ManagedArtifactCache(
                root_getter=lambda: root,
                min_free_bytes=0,
                min_valid_files=1,
                namespace="test-cache",
            )
            destination = root / "artifact.bin"

            with self.assertRaises(RuntimeError):
                cache.write_atomic(
                    destination,
                    writer=lambda path: (_ for _ in ()).throw(RuntimeError("boom")),
                )

            self.assertFalse(destination.exists())
            self.assertFalse(cache.part_path(destination).exists())
            self.assertFalse(any(root.glob("*.part")))

    def test_temp_part_path_is_unique_per_write_attempt(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            cache = ManagedArtifactCache(
                root_getter=lambda: root,
                min_free_bytes=0,
                min_valid_files=1,
                namespace="test-cache",
            )
            destination = root / "artifact.bin"

            first = cache.temp_part_path(destination)
            second = cache.temp_part_path(destination)

        self.assertNotEqual(first, second)
        self.assertTrue(first.name.startswith("artifact.bin."))
        self.assertTrue(first.name.endswith(".part"))

    def test_prune_removes_oldest_cache_entries_and_stays_inside_same_root(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            other_root = root / "other"
            other_root.mkdir()
            cache = ManagedArtifactCache(
                root_getter=lambda: root,
                min_free_bytes=1,
                min_valid_files=2,
                namespace="test-cache",
            )
            invalid = root / "broken.bin"
            invalid.write_bytes(b"bad")
            os.utime(invalid, (5, 5))
            keep_new = root / "valid-new.bin"
            keep_old = root / "valid-old.bin"
            prune_old = root / "valid-prune.bin"
            keep_new.write_bytes(b"valid")
            keep_old.write_bytes(b"valid")
            prune_old.write_bytes(b"valid")
            os.utime(keep_new, (30, 30))
            os.utime(keep_old, (20, 20))
            os.utime(prune_old, (10, 10))
            sibling = other_root / "outside.bin"
            sibling.write_bytes(b"valid")

            original_disk_free = cache.disk_free_bytes
            cache.disk_free_bytes = lambda _path=None: 0  # type: ignore[method-assign]
            try:
                cache.prune(patterns=("*.bin",), validator=self._validator)
            finally:
                cache.disk_free_bytes = original_disk_free  # type: ignore[method-assign]

            remaining = {path.name for path in root.glob("*.bin")}
            self.assertNotIn("broken.bin", remaining)
            self.assertEqual(remaining, {"valid-new.bin", "valid-old.bin"})
            self.assertTrue(sibling.exists())

    def test_prune_removes_only_stale_part_files(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            cache = ManagedArtifactCache(
                root_getter=lambda: root,
                min_free_bytes=0,
                min_valid_files=1,
                namespace="test-cache",
                part_max_age_seconds=60,
            )
            stale_part = root / "artifact.bin.older.part"
            fresh_part = root / "artifact.bin.newer.part"
            data_path = root / "artifact.bin"
            stale_part.write_bytes(b"stale")
            fresh_part.write_bytes(b"fresh")
            data_path.write_bytes(b"valid")
            os.utime(stale_part, (1, 1))
            os.utime(fresh_part, None)

            cache.prune(patterns=("*.bin",), validator=self._validator)

            self.assertFalse(stale_part.exists())
            self.assertTrue(fresh_part.exists())
            self.assertTrue(data_path.exists())

    def test_resolve_existing_accepts_legacy_filename(self) -> None:
        with TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            cache = ManagedArtifactCache(
                root_getter=lambda: root,
                min_free_bytes=0,
                min_valid_files=1,
                namespace="test-cache",
            )
            legacy = root / "legacy-product-v1.bin"
            legacy.write_bytes(b"valid")

            resolved = cache.resolve_existing(
                canonical_name="canonical.bin",
                legacy_globs=("legacy-product*.bin",),
                validator=self._validator,
                product_id="legacy-product",
            )

        self.assertEqual(resolved, legacy)


if __name__ == "__main__":
    unittest.main()
