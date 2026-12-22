"""Conservative filters for optional packaged resources."""


def filter_webengine_locales(entries):
    """Keep Traditional/Simplified Chinese and the English fallback only."""
    keep = {"zh-TW.pak", "zh-CN.pak", "en-US.pak"}
    result = []
    for entry in entries:
        destination = entry[0].replace("\\", "/")
        if ("/qtwebengine_locales/" in destination
                and destination.endswith(".pak")
                and destination.rsplit("/", 1)[-1] not in keep):
            continue
        result.append(entry)
    return result


# --- Qt text-to-speech plugins ------------------------------------------------
#
# Reading aloud uses PySide6.QtTextToSpeech. The Windows SAPI (and optional
# WinRT) backends are plugins under PySide6/plugins/texttospeech. They depend
# on Windows itself, not on an extra redistributable. A clean machine with no
# installed voice still launches: QTextToSpeech reports no engine and the app
# shows a status message.
#
# PyInstaller's Qt hook usually collects these plugins once the module is a
# hidden import. The merge below adds any plugin the hook skipped, and skips
# names the hook already collected so the Windows build does not fail on a
# duplicate TOC entry. A missing plugin directory is an empty list, not an
# error, which keeps Linux CI and a partial PySide6 install able to build.

_TTS_PLUGIN_SUFFIXES = {".dll", ".so", ".dylib"}


def texttospeech_plugin_dir(root=None):
    """Directory of Qt text-to-speech plugins, or None when PySide6 is absent."""
    from pathlib import Path

    if root is not None:
        return Path(root)
    try:
        import PySide6
    except Exception:
        return None
    base = Path(PySide6.__file__).resolve().parent
    for candidate in (
        base / "plugins" / "texttospeech",
        base / "Qt" / "plugins" / "texttospeech",
        base / "Qt6" / "plugins" / "texttospeech",
    ):
        if candidate.is_dir():
            return candidate
    return None


def texttospeech_plugin_files(root=None):
    """Speech plugin binaries. An empty folder or a missing install yields []."""
    from pathlib import Path

    folder = texttospeech_plugin_dir(root)
    if folder is None or not Path(folder).is_dir():
        return []
    files = []
    for path in sorted(Path(folder).iterdir(), key=lambda item: item.name.lower()):
        if (
            path.is_file()
            and not path.is_symlink()
            and path.suffix.lower() in _TTS_PLUGIN_SUFFIXES
        ):
            files.append(path)
    return files


def default_texttospeech_dest():
    """Bundle directory PyInstaller uses for Qt plugins on this platform.

    Windows wheels lay Qt out directly under ``PySide6``. Linux and macOS
    wheels put it under ``PySide6/Qt``. The release installer is built on
    Windows, so the SAPI plugin lands in ``PySide6/plugins/texttospeech``.
    """
    import sys

    base = "PySide6" if sys.platform == "win32" else "PySide6/Qt"
    return f"{base}/plugins/texttospeech"


def missing_texttospeech_binaries(existing, plugin_files, dest_dir=None):
    """TOC entries for speech plugins that are not already in *existing*.

    *existing* items are PyInstaller ``(dest, source, type)`` tuples. Matching
    is by the destination file name, so a hook that stored the same DLL under
    a different plugin prefix is not collected twice.
    """
    from pathlib import Path

    have = set()
    for entry in existing or ():
        if not entry:
            continue
        dest = str(entry[0]).replace("\\", "/")
        have.add(dest.lower())
        have.add(dest.rsplit("/", 1)[-1].lower())
    if dest_dir is None:
        dest_dir = default_texttospeech_dest()
    dest_dir = str(dest_dir).replace("\\", "/").strip("/")
    added = []
    for path in plugin_files:
        name = Path(path).name
        dest = f"{dest_dir}/{name}"
        if name.lower() in have or dest.lower() in have:
            continue
        added.append((dest, str(path), "BINARY"))
        have.add(name.lower())
        have.add(dest.lower())
    return added
