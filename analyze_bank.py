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


def get_node_type_name(node) -> str:
    type_obj = node.GetType() if hasattr(node, "GetType") else type(node)
    return getattr(type_obj, "Name", type(node).__name__)


def iter_guid_array(values):
    if values is None:
        return
    for value in values:
        yield value


def get_bus_vca_guids(bus_node):
    bus_body = getattr(bus_node, "BusBody", None)
    if bus_body is None:
        return []

    mixer_strip = getattr(bus_body, "MixerStrip", None)
    if mixer_strip is None:
        return []

    return list(iter_guid_array(getattr(mixer_strip, "VCAs", None)))


def get_vca_controlled_bus_guids(vca_node):
    return list(iter_guid_array(getattr(vca_node, "Strips", None)))


def export_bus_vca_relationships(readers_by_bank_name: dict[str, object], string_tree, out_path: Path):
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow([
            "Bank",
            "BusGuid",
            "BusPath",
            "BusNodeType",
            "VcaGuid",
            "VcaPath",
            "RelationshipSource",
        ])

        for bank_name, reader in readers_by_bank_name.items():
            bus_to_vcas = {}

            for pair in reader.BusNodes:
                bus_guid = pair.Key
                bus_node = pair.Value
                bus_to_vcas.setdefault(str(bus_guid), [bus_guid, bus_node, []])[2].extend(get_bus_vca_guids(bus_node))

            for pair in reader.VCANodes:
                vca_guid = pair.Key
                vca_node = pair.Value
                for bus_guid in get_vca_controlled_bus_guids(vca_node):
                    bus_key = str(bus_guid)
                    if bus_key not in bus_to_vcas:
                        bus_to_vcas[bus_key] = [bus_guid, None, []]
                    if str(vca_guid) not in {str(existing) for existing in bus_to_vcas[bus_key][2]}:
                        bus_to_vcas[bus_key][2].append(vca_guid)

            for _, (bus_guid, bus_node, vca_guids) in sorted(bus_to_vcas.items(), key=lambda item: try_get_string(string_tree, item[1][0]) or str(item[1][0])):
                bus_path = try_get_string(string_tree, bus_guid)
                bus_node_type = get_node_type_name(bus_node) if bus_node is not None else ""
                unique_vca_guids = []
                seen_vcas = set()
                for vca_guid in vca_guids:
                    vca_key = str(vca_guid)
                    if vca_key in seen_vcas:
                        continue
                    seen_vcas.add(vca_key)
                    unique_vca_guids.append(vca_guid)

                if not unique_vca_guids:
                    writer.writerow([
                        bank_name,
                        str(bus_guid),
                        bus_path,
                        bus_node_type,
                        "",
                        "",
                        "BusMixerStrip.VCAs",
                    ])
                    continue

                for vca_guid in unique_vca_guids:
                    writer.writerow([
                        bank_name,
                        str(bus_guid),
                        bus_path,
                        bus_node_type,
                        str(vca_guid),
                        try_get_string(string_tree, vca_guid),
                        "BusMixerStrip.VCAs / VCANode.Strips",
                    ])


def get_snapshot_creation_type(snapshot_node) -> str:
    return "New Group" if len(snapshot_node.Snapshots) > 0 else "New Snapshot"


def get_snapshot_mix_type(snapshot_node) -> str:
    if get_snapshot_creation_type(snapshot_node) != "New Snapshot":
        return ""
    return "New Blending Snapshot" if snapshot_node.BlendingSnapshot else "New Overriding Snapshot"


def export_snapshot_types(readers_by_bank_name: dict[str, object], string_tree, out_path: Path):
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow([
            "Bank",
            "SnapshotEventGuid",
            "SnapshotPath",
            "SnapshotNodeGuid",
            "CreationType",
            "SnapshotMixType",
            "BlendingSnapshot",
            "Priority",
            "GroupResolutionMethod",
            "Intensity",
            "ChildSnapshotCount",
            "ChildSnapshotGuids",
        ])

        for bank_name, reader in readers_by_bank_name.items():
            written_snapshot_node_guids = set()

            # Named snapshots use EventNode.BaseGuid for the string-table path, while
            # EventNode.SnapshotGuid points to the internal SnapshotNode carrying type data.
            for pair in reader.EventNodes:
                event_guid = pair.Key
                event_node = pair.Value
                path = try_get_string(string_tree, event_guid)
                if not path.startswith("snapshot:/"):
                    continue

                snapshot_node_guid = event_node.SnapshotGuid
                if not reader.SnapshotNodes.ContainsKey(snapshot_node_guid):
                    writer.writerow([
                        bank_name,
                        str(event_guid),
                        path,
                        str(snapshot_node_guid),
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                        "",
                    ])
                    continue

                snapshot_node = reader.SnapshotNodes[snapshot_node_guid]
                written_snapshot_node_guids.add(str(snapshot_node_guid))
                child_guids = [str(snapshot.SnapshotGuid) for snapshot in snapshot_node.Snapshots]
                writer.writerow([
                    bank_name,
                    str(event_guid),
                    path,
                    str(snapshot_node_guid),
                    get_snapshot_creation_type(snapshot_node),
                    get_snapshot_mix_type(snapshot_node),
                    snapshot_node.BlendingSnapshot,
                    snapshot_node.Priority,
                    str(snapshot_node.GroupResolutionMethod),
                    snapshot_node.Intensity,
                    len(snapshot_node.Snapshots),
                    ";".join(child_guids),
                ])

            # Also keep unnamed snapshot groups/nodes, if any exist in the bank.
            for pair in reader.SnapshotNodes:
                snapshot_node_guid = pair.Key
                if str(snapshot_node_guid) in written_snapshot_node_guids:
                    continue

                snapshot_node = pair.Value
                child_guids = [str(snapshot.SnapshotGuid) for snapshot in snapshot_node.Snapshots]
                writer.writerow([
                    bank_name,
                    "",
                    try_get_string(string_tree, snapshot_node_guid),
                    str(snapshot_node_guid),
                    get_snapshot_creation_type(snapshot_node),
                    get_snapshot_mix_type(snapshot_node),
                    snapshot_node.BlendingSnapshot,
                    snapshot_node.Priority,
                    str(snapshot_node.GroupResolutionMethod),
                    snapshot_node.Intensity,
                    len(snapshot_node.Snapshots),
                    ";".join(child_guids),
                ])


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
    export_bus_vca_relationships(readers_by_bank_name, string_tree, out_dir / "bus_vca_relationships.tsv")
    export_snapshot_types(readers_by_bank_name, string_tree, out_dir / "snapshot_types.tsv")

    print(f"Wrote {out_dir / 'master_strings.tsv'}")
    print(f"Wrote {out_dir / 'events.tsv'}")
    print(f"Wrote {out_dir / 'bus_vca_relationships.tsv'}")
    print(f"Wrote {out_dir / 'snapshot_types.tsv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
