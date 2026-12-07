import argparse
from pathlib import Path

from .menu import PluginType
from .plugin_packer import PLUGIN_MANIFEST, PluginPacker


def main(source_dir: Path, output_dir: Path, argv=None) -> int:
    parser = argparse.ArgumentParser(description="Pack YH Mods Manager plugins")
    parser.add_argument("name", nargs="?", help="plugin source directory name")
    types = [kind.value for kind in PluginType]
    parser.add_argument("plugin_type", nargs="?", choices=types, help="type of the named plugin")
    parser.add_argument("--type", dest="type_filter", choices=types, help="restrict packaging to one plugin type")
    args = parser.parse_args(argv)
    if args.plugin_type and args.type_filter and args.plugin_type != args.type_filter:
        parser.error("plugin type arguments disagree")

    selected = args.type_filter or args.plugin_type
    candidates = []
    for kind in PluginType:
        if selected and kind.value != selected:
            continue
        folder = source_dir / kind.value
        if folder.is_dir():
            candidates.extend((kind, path) for path in sorted(folder.iterdir()) if path.is_dir()
                              and (path.name == args.name if args.name else (path / PLUGIN_MANIFEST).is_file()))

    if args.name and not candidates:
        parser.error(f"plugin directory not found: {args.name}")
    if args.name and len(candidates) > 1:
        parser.error(f"plugin name is ambiguous: {args.name}. Specify its type")

    succeeded = 0
    for kind, path in candidates:
        try:
            package = PluginPacker.pack(path, output_dir, plugin_type=kind)
        except (OSError, ValueError) as error:
            print(f"Failed [{kind.value}] {path.name}: {error}")
        else:
            print(f"Packed [{kind.value}] {package}")
            succeeded += 1

    print(f"Packed {succeeded}/{len(candidates)} plugins")
    return int(succeeded != len(candidates))
