"""Immutable fixture bytes; every consumer gets ordinary writable temporary files."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FixtureTree:
    directories: tuple[Path, ...]
    files: tuple[tuple[Path, bytes], ...]

    @classmethod
    def read(cls, root):
        root = root.resolve()
        paths = sorted(root.rglob("*"))
        return cls(
            tuple(path.relative_to(root) for path in paths if path.is_dir()),
            tuple((path.relative_to(root), path.read_bytes()) for path in paths if path.is_file()),
        )

    def restore(self, root):
        """Restore only the caller's disposable fixture, including deleted/extra files."""
        root = root.resolve()
        files = dict(self.files)
        directories = set(self.directories)
        for path in sorted(root.rglob("*"), key=lambda value: len(value.parts), reverse=True):
            name = path.relative_to(root)
            if path.is_dir() and name not in directories:
                path.rmdir()
            elif path.is_file() and name not in files:
                path.unlink()
        root.mkdir(parents=True, exist_ok=True)
        for name in self.directories:
            (root / name).mkdir(parents=True, exist_ok=True)
        for name, raw in self.files:
            path = root / name
            if not path.exists() or path.read_bytes() != raw:
                path.write_bytes(raw)


_PIPELINES = {}


def pipeline_public(browser, previous, output, preserve):
    """Build an identical ready-run input once, never cache owner preparation."""
    from maimai_intelligence import public_release

    output = output.resolve()
    inputs = (browser.resolve(), previous.resolve())
    cacheable = (
        type(preserve) is bool
        and (not output.exists() or (output.is_dir() and not any(output.iterdir())))
        and not any(output.is_relative_to(path) or path.is_relative_to(output) for path in inputs)
    )
    key = (FixtureTree.read(browser), FixtureTree.read(previous), preserve) if cacheable else None
    if cacheable and key in _PIPELINES:
        _PIPELINES[key].restore(output)
        return
    # Build directly in the test's own run on a cold cache. Copying its inputs
    # into another temporary tree costs more than the assembly it saves.
    public_release.build_public_release(
        browser,
        output,
        previous_public=previous,
        release_date="2026-12-04",
        preserve_web_analytics=preserve,
    )
    if not cacheable:
        return
    result = FixtureTree.read(output)
    spellings = tuple(
        spelling
        for root in (output.parent.resolve(), previous.parent.resolve())
        for spelling in (str(root), root.as_posix(), str(root).replace("\\", "\\\\"))
    )
    assert not any(spelling.encode() in raw for _, raw in result.files for spelling in spellings)
    if len(_PIPELINES) == 8:
        del _PIPELINES[next(iter(_PIPELINES))]
    _PIPELINES[key] = result
