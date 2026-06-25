import csv
import sys
from pathlib import Path

from pythonnet import load  # pip install -U pythonnet


SCRIPT_DIR = Path(__file__).resolve().parent
LIB_DIR = SCRIPT_DIR / "lib"
RUNTIME_CONFIG = LIB_DIR / "FModBankParser.runtimeconfig.json"

DEFAULT_BANK_DIR = Path(r"C:\Game\Steam\steamapps\common\ENDER LILIES\EnderLilies\Content\FMOD\Desktop")


def load_fmod_parser():
    """Load FModBankParser.dll directly with pythonnet. No Demo exe is used."""
    load("coreclr", runtime_config=str(RUNTIME_CONFIG.resolve()))

    import clr
    from System import Array, Byte, Type
    from System.IO import FileInfo

    # These DLLs are produced by publishing/building FModBankParser.csproj and are required dependencies.
    for dll_name in [
        "Fmod5Sharp.dll",
        "SubstreamSharp.dll",
        "IndexRange.dll",
        "NAudio.Core.dll",
        "OggVorbisEncoder.dll",
        "FModBankParser.dll",
    ]:
        dll_path = LIB_DIR / dll_name
        if dll_path.exists():
            clr.AddReference(str(dll_path.resolve()))

    parser_type = Type.GetType("FModBankParser.FModBankParser, FModBankParser", True)
    load_sound_bank = parser_type.GetMethod("LoadSoundBank", [FileInfo, Array[Byte]])
    return FileInfo, load_sound_bank


def load_bank(load_sound_bank, file_info_type, bank_path: Path):
    return load_sound_bank.Invoke(None, [file_info_type(str(bank_path)), None])


def try_get_string_by_index(tree, index: int) -> str:
    try:
        ok, path = tree.TryGetStringByIndex(index)
        return path if ok else ""
    except TypeError:
        return ""


def try_get_string(tree, guid) -> str:
    if tree is None:
        return ""
    try:
        ok, path = tree.TryGetString(guid)
        return path if ok else ""
    except TypeError:
        return ""


def export_master_strings(strings_reader, out_path: Path):
    if strings_reader.StringTable is None or strings_reader.StringTable.RadixTree is None:
        raise RuntimeError("Master.strings.bank does not contain a string table")

    tree = strings_reader.StringTable.RadixTree
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow(["Guid", "Path"])
        for index, guid in enumerate(tree.Guids):
            writer.writerow([str(guid), try_get_string_by_index(tree, index)])

    return tree


def is_3d_event(event_node, path: str) -> bool:
    min_distance = event_node.MinimumDistance if event_node.MinimumDistance is not None else 0
    max_distance = event_node.MaximumDistance if event_node.MaximumDistance is not None else 0
    path_lower = path.lower()

    # FModBankParser exposes distance fields for modern versions; project naming also marks some 3D events.
    return min_distance > 0 or max_distance > 0 or "-3d" in path_lower or "/3d" in path_lower


def get_event_type(reader, event_node) -> str:
    if not reader.TimelineNodes.ContainsKey(event_node.TimelineGuid):
        return "Action"

    timeline = reader.TimelineNodes[event_node.TimelineGuid]

    # FMOD bank does not expose a simple Action/Timeline string here.
    # These timeline-only structures are used as a practical classifier.
    has_timeline_features = (
        len(timeline.TimeLockedTriggerBoxes) > 0
        or len(timeline.SustainPoints) > 0
        or len(timeline.TimelineNamedMarkers) > 0
        or len(timeline.TimelineTempoMarkers) > 0
    )
    return "Timeline" if has_timeline_features else "Action"


def iter_bank_files(bank_dir: Path):
    for bank_path in sorted(bank_dir.glob("*.bank")):
        name = bank_path.name.lower()
        if name.endswith(".strings.bank"):
            continue
        if name.endswith(".assets.bank") or name.endswith(".streams.bank"):
            continue
        yield bank_path


def export_events(readers_by_bank_name: dict[str, object], string_tree, out_path: Path):
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow([
            "Bank",
            "Guid",
            "Path",
            "Dim",
            "EventType",
            "TimelineGuid",
            "InputBusGuid",
            "MinDistance",
            "MaxDistance",
            "TimelineTriggerBoxes",
            "TimelineTimeLockedTriggerBoxes",
            "EventTriggeredInstruments",
            "ParameterLayouts",
            "NonMasterTracks",
            "Flags",
        ])

        for bank_name, reader in readers_by_bank_name.items():
            for pair in reader.EventNodes:
                guid = pair.Key
                event_node = pair.Value
                path = try_get_string(string_tree, guid)

                trigger_boxes = 0
                time_locked_trigger_boxes = 0
                if reader.TimelineNodes.ContainsKey(event_node.TimelineGuid):
                    timeline = reader.TimelineNodes[event_node.TimelineGuid]
                    trigger_boxes = len(timeline.TriggerBoxes)
                    time_locked_trigger_boxes = len(timeline.TimeLockedTriggerBoxes)

                writer.writerow([
                    bank_name,
                    str(guid),
                    path,
                    "3D" if is_3d_event(event_node, path) else "2D",
                    get_event_type(reader, event_node),
                    str(event_node.TimelineGuid),
                    str(event_node.InputBusGuid),
                    event_node.MinimumDistance,
                    event_node.MaximumDistance,
                    trigger_boxes,
                    time_locked_trigger_boxes,
                    len(event_node.EventTriggeredInstruments),
                    len(event_node.ParameterLayouts),
                    len(event_node.NonMasterTracks),
                    event_node.Flags,
                ])


def main() -> int:
    bank_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_BANK_DIR
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)

    master_strings_bank = bank_dir / "Master.strings.bank"
    if not master_strings_bank.exists():
        raise FileNotFoundError(master_strings_bank)

    file_info_type, load_sound_bank = load_fmod_parser()

    strings_reader = load_bank(load_sound_bank, file_info_type, master_strings_bank)
    string_tree = export_master_strings(strings_reader, out_dir / "master_strings.tsv")

    readers_by_bank_name = {}
    for bank_path in iter_bank_files(bank_dir):
        readers_by_bank_name[bank_path.name] = load_bank(load_sound_bank, file_info_type, bank_path)

    export_events(readers_by_bank_name, string_tree, out_dir / "events.tsv")

    print(f"Wrote {out_dir / 'master_strings.tsv'}")
    print(f"Wrote {out_dir / 'events.tsv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
