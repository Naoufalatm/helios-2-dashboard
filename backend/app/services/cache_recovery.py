from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from threading import Lock
from typing import Callable, Iterable
from uuid import uuid4

logger = logging.getLogger(__name__)

PathValidator = Callable[[Path], None]
PathWriter = Callable[[Path], None]
CompanionResolver = Callable[[Path], Iterable[Path]]
CacheInvalidator = Callable[[str, str | None], None]

_registered_invalidators: list[CacheInvalidator] = []
_invalidator_lock = Lock()


def register_cache_invalidator(invalidator: CacheInvalidator) -> None:
    with _invalidator_lock:
        if invalidator in _registered_invalidators:
            return
        _registered_invalidators.append(invalidator)


def notify_cache_mutation(namespace: str, product_id: str | None = None) -> None:
    with _invalidator_lock:
        invalidators = tuple(_registered_invalidators)
    for invalidator in invalidators:
        try:
            invalidator(namespace, product_id)
        except Exception as exc:  # pragma: no cover - best-effort invalidation
            logger.warning("cache_invalidator_failed namespace=%s product_id=%s error=%s", namespace, product_id, exc)


class ManagedArtifactCache:
    def __init__(
        self,
        *,
        root_getter: Callable[[], Path],
        min_free_bytes: int,
        min_valid_files: int,
        namespace: str,
        max_cached_files: int | None = None,
        part_max_age_seconds: int = 6 * 60 * 60,
    ) -> None:
        self._root_getter = root_getter
        self._min_free_bytes = min_free_bytes
        self._min_valid_files = min_valid_files
        self._namespace = namespace
        self._max_cached_files = max_cached_files
        self._part_max_age_seconds = part_max_age_seconds

    @property
    def root(self) -> Path:
        root = self._root_getter()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def safe_name(self, value: str) -> str:
        return (
            value.replace(":", "_")
            .replace("/", "_")
            .replace("\\", "_")
            .replace(".", "_")
            .replace(" ", "_")
        )

    def canonical_path(self, name: str) -> Path:
        return self.root / name

    def part_path(self, path: Path) -> Path:
        return path.with_name(f"{path.name}.part")

    def temp_part_path(self, path: Path) -> Path:
        return path.with_name(f"{path.name}.{uuid4().hex}.part")

    def part_candidates(self, path: Path) -> list[Path]:
        candidates = [self.part_path(path), *path.parent.glob(f"{path.name}.*.part")]
        deduped: list[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            marker = str(candidate)
            if marker in seen:
                continue
            seen.add(marker)
            deduped.append(candidate)
        return deduped

    def disk_free_bytes(self, path: Path | None = None) -> int:
        target = path or self.root
        resolved = target if target.exists() else target.parent
        return int(shutil.disk_usage(resolved).free)

    def candidate_paths(
        self,
        *,
        canonical_name: str | None = None,
        legacy_globs: Iterable[str] = (),
    ) -> list[Path]:
        candidates: list[Path] = []
        if canonical_name:
            candidates.append(self.canonical_path(canonical_name))
        for pattern in legacy_globs:
            candidates.extend(self.root.glob(pattern))
        deduped: list[Path] = []
        seen: set[str] = set()
        for path in candidates:
            marker = str(path)
            if marker in seen:
                continue
            seen.add(marker)
            deduped.append(path)
        existing = [path for path in deduped if path.exists()]
        missing = [path for path in deduped if not path.exists()]
        existing.sort(key=self._mtime_for_sort, reverse=True)
        return [*existing, *missing]

    def resolve_existing(
        self,
        *,
        validator: PathValidator,
        canonical_name: str | None = None,
        legacy_globs: Iterable[str] = (),
        product_id: str | None = None,
        companion_resolver: CompanionResolver | None = None,
    ) -> Path | None:
        for candidate in self.candidate_paths(canonical_name=canonical_name, legacy_globs=legacy_globs):
            if self.validate_candidate(
                candidate,
                validator=validator,
                product_id=product_id,
                companion_resolver=companion_resolver,
            ):
                return candidate
        return None

    def validate_candidate(
        self,
        path: Path,
        *,
        validator: PathValidator,
        product_id: str | None = None,
        companion_resolver: CompanionResolver | None = None,
    ) -> bool:
        if not path.exists():
            return False
        try:
            validator(path)
            return True
        except Exception as exc:
            logger.warning(
                "cache_invalid namespace=%s product_id=%s path=%s error=%s",
                self._namespace,
                product_id,
                path.name,
                exc,
            )
            self.delete_paths(path, product_id=product_id, companion_resolver=companion_resolver)
            return False

    def delete_paths(
        self,
        *paths: Path,
        product_id: str | None = None,
        companion_resolver: CompanionResolver | None = None,
        notify: bool = True,
    ) -> None:
        resolved_paths = self._expanded_paths(paths, companion_resolver=companion_resolver)
        removed = False
        for path in resolved_paths:
            if not path.exists():
                continue
            try:
                path.unlink(missing_ok=True)
                removed = removed or not path.exists()
            except FileNotFoundError:
                continue
            except OSError:
                if not path.exists():
                    continue
                logger.warning("cache_delete_failed namespace=%s path=%s", self._namespace, path)
        if removed and notify:
            notify_cache_mutation(self._namespace, product_id)

    def prune(
        self,
        *,
        patterns: Iterable[str],
        validator: PathValidator,
        companion_resolver: CompanionResolver | None = None,
    ) -> None:
        self.delete_paths(*self._stale_part_paths(), notify=False)

        candidate_paths = self._paths_for_patterns(patterns)
        retention_limit = max(
            self._min_valid_files,
            self._max_cached_files if self._max_cached_files is not None else self._min_valid_files,
        )
        while len(candidate_paths) > retention_limit:
            oldest = candidate_paths.pop()
            logger.info("cache_prune_excess namespace=%s path=%s", self._namespace, oldest.name)
            self.delete_paths(oldest, companion_resolver=companion_resolver)

        candidate_paths = [path for path in candidate_paths if path.exists()]
        while self.disk_free_bytes(self.root) < self._min_free_bytes and len(candidate_paths) > self._min_valid_files:
            oldest = candidate_paths.pop()
            logger.info("cache_prune_oldest namespace=%s path=%s", self._namespace, oldest.name)
            self.delete_paths(oldest, companion_resolver=companion_resolver)

    def ensure_headroom(
        self,
        *,
        patterns: Iterable[str],
        validator: PathValidator,
        companion_resolver: CompanionResolver | None = None,
        error_message: str,
    ) -> None:
        self.prune(patterns=patterns, validator=validator, companion_resolver=companion_resolver)
        if self.disk_free_bytes(self.root) < self._min_free_bytes:
            raise RuntimeError(error_message)

    def write_atomic(
        self,
        destination: Path,
        *,
        writer: PathWriter,
        product_id: str | None = None,
    ) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.delete_paths(*self._stale_part_paths_for(destination), notify=False)
        part_path = self.temp_part_path(destination)
        try:
            writer(part_path)
            part_path.replace(destination)
        except Exception:
            self.delete_paths(part_path, notify=False)
            raise
        notify_cache_mutation(self._namespace, product_id)
        return destination

    def ensure_valid_file(
        self,
        *,
        canonical_name: str,
        legacy_globs: Iterable[str],
        patterns: Iterable[str],
        validator: PathValidator,
        writer: PathWriter,
        product_id: str | None = None,
        companion_resolver: CompanionResolver | None = None,
        error_message: str,
    ) -> Path:
        for attempt in range(2):
            existing = self.resolve_existing(
                validator=validator,
                canonical_name=canonical_name,
                legacy_globs=legacy_globs,
                product_id=product_id,
                companion_resolver=companion_resolver,
            )
            if existing is not None:
                return existing

            self.ensure_headroom(
                patterns=patterns,
                validator=validator,
                companion_resolver=companion_resolver,
                error_message=error_message,
            )
            destination = self.canonical_path(canonical_name)
            self.write_atomic(destination, writer=writer, product_id=product_id)
            if self.validate_candidate(
                destination,
                validator=validator,
                product_id=product_id,
                companion_resolver=companion_resolver,
            ):
                return destination
            if attempt == 1:
                raise RuntimeError(error_message)
        raise RuntimeError(error_message)

    def _expanded_paths(
        self,
        paths: Iterable[Path],
        *,
        companion_resolver: CompanionResolver | None = None,
    ) -> list[Path]:
        expanded: list[Path] = []
        seen: set[str] = set()
        for path in paths:
            if path is None:
                continue
            for candidate in (path, *(tuple(companion_resolver(path)) if companion_resolver is not None else ())):
                marker = str(candidate)
                if marker in seen:
                    continue
                seen.add(marker)
                expanded.append(candidate)
        return expanded

    def _paths_for_patterns(self, patterns: Iterable[str]) -> list[Path]:
        candidates: list[Path] = []
        seen: set[str] = set()
        for pattern in patterns:
            for path in self.root.glob(pattern):
                marker = str(path)
                if marker in seen:
                    continue
                seen.add(marker)
                candidates.append(path)
        candidates.sort(key=self._mtime_for_sort, reverse=True)
        return candidates

    def _mtime_for_sort(self, path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    def _stale_part_paths(self) -> list[Path]:
        cutoff = time.time() - self._part_max_age_seconds
        stale_paths: list[Path] = []
        for path in self.root.rglob("*.part"):
            try:
                if path.stat().st_mtime <= cutoff:
                    stale_paths.append(path)
            except OSError:
                continue
        stale_paths.sort(key=self._mtime_for_sort, reverse=True)
        return stale_paths

    def _stale_part_paths_for(self, path: Path) -> list[Path]:
        cutoff = time.time() - self._part_max_age_seconds
        stale_paths: list[Path] = []
        for candidate in self.part_candidates(path):
            if not candidate.exists():
                continue
            try:
                if candidate.stat().st_mtime <= cutoff:
                    stale_paths.append(candidate)
            except OSError:
                continue
        stale_paths.sort(key=self._mtime_for_sort, reverse=True)
        return stale_paths
