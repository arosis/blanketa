from pathlib import Path


def is_plain_file_name(name):
    return isinstance(name, str) and name not in ("", ".", "..") and not any(character in name for character in "/\\:\0")


def free_target(folder, name, companion_suffixes=()):
    if not is_plain_file_name(name):
        raise ValueError(f"unsafe file name {name!r}")
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, copy_number = folder / name, 2
    while any(path.exists() for path in (candidate, *(candidate.with_suffix(other) for other in companion_suffixes))):
        candidate, copy_number = folder / f"{stem} ({copy_number}){suffix}", copy_number + 1
    return candidate
