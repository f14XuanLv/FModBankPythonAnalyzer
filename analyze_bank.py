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


def format_timeline_position(value) -> str:
    if value is None:
        return ""

    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return str(value)

    # Timeline marker and trigger-box positions in these banks are stored as 48 kHz sample-clock ticks.
    if numeric > 10000:
        numeric /= 48000
    return f"{numeric:.2f}s"


def timeline_value_to_seconds(value):
    if value is None:
        return None

    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None

    if numeric > 10000:
        numeric /= 48000
    return numeric


def format_timeline_range(start, end=None, length=None) -> tuple[str, str, str]:
    start_seconds = timeline_value_to_seconds(start)
    end_seconds = timeline_value_to_seconds(end)
    length_seconds = timeline_value_to_seconds(length)

    if end_seconds is None and start_seconds is not None and length_seconds is not None:
        end_seconds = start_seconds + length_seconds
    if length_seconds is None and start_seconds is not None and end_seconds is not None:
        length_seconds = end_seconds - start_seconds

    def format_seconds(seconds):
        return "" if seconds is None else f"{seconds:.2f}s"

    return format_seconds(start_seconds), format_seconds(end_seconds), format_seconds(length_seconds)


def describe_evaluators(evaluators) -> str:
    if evaluators is None:
        return ""
    try:
        count = len(evaluators)
    except TypeError:
        return ""
    return "" if count == 0 else f"Evaluators={count}"


def describe_quantization(quantization) -> str:
    if quantization is None:
        return ""
    unit = getattr(quantization, "Unit", "")
    multiplier = getattr(quantization, "Multiplier", "")
    if not unit:
        return ""
    return f"Quantization={unit}" + (f"x{multiplier}" if multiplier else "")


def iter_timeline_objects(reader, timeline_guid):
    if not reader.TimelineNodes.ContainsKey(timeline_guid):
        return

    timeline = reader.TimelineNodes[timeline_guid]
    destination_guids = {str(timeline_guid)}

    for marker in timeline.TimelineNamedMarkers:
        length = getattr(marker, "Length", 0)
        start, end, formatted_length = format_timeline_range(marker.Position, length=length)
        object_type = "NamedRegion" if length else "NamedMarker"
        destination_guids.add(str(marker.BaseGuid))
        yield {
            "type": object_type,
            "guid": str(marker.BaseGuid),
            "name": getattr(marker, "Name", ""),
            "start": start,
            "end": end,
            "length": formatted_length,
            "details": "",
        }

    for index, sustain in enumerate(timeline.SustainPoints):
        start, _, _ = format_timeline_range(sustain.Position)
        yield {
            "type": "SustainPoint",
            "guid": "",
            "name": f"Sustain_{index}",
            "start": start,
            "end": "",
            "length": "",
            "details": describe_evaluators(getattr(sustain, "Evaluators", None)),
        }

    for tempo in timeline.TimelineTempoMarkers:
        start, _, _ = format_timeline_range(tempo.Position)
        destination_guids.add(str(tempo.BaseGuid))
        yield {
            "type": "TempoMarker",
            "guid": str(tempo.BaseGuid),
            "name": "",
            "start": start,
            "end": "",
            "length": "",
            "details": f"Tempo={tempo.Tempo};TimeSignature={tempo.TimeSignature}",
        }

    for pair in reader.TransitionNodes:
        transition_guid = pair.Key
        transition = pair.Value
        if str(getattr(transition, "DestinationGuid", "")) not in destination_guids:
            continue

        start, end, length = format_timeline_range(transition.Start, end=transition.End)
        details = [
            f"DestinationGuid={transition.DestinationGuid}",
            f"Chance={transition.TransitionChancePercent:g}%",
            f"Flags={transition.Flags}",
        ]
        quantization = describe_quantization(getattr(transition, "Quantization", None))
        if quantization:
            details.append(quantization)
        evaluators = describe_evaluators(getattr(transition, "Evaluators", None))
        if evaluators:
            details.append(evaluators)

        body = getattr(transition, "TransitionBody", None)
        if body is not None:
            body_bits = [
                f"BodyLength={format_timeline_position(body.Length)}",
                f"LeadIn={format_timeline_position(body.LeadInLength)}",
                f"LeadOut={format_timeline_position(body.LeadOutLength)}",
                f"TriggeredBoxes={len(body.TriggeredTriggerBoxes)}",
                f"TimeLockedBoxes={len(body.TimeLockedTriggerBoxes)}",
            ]
            details.append(",".join(body_bits))

        yield {
            "type": get_node_type_name(transition),
            "guid": str(transition_guid),
            "name": "",
            "start": start,
            "end": end,
            "length": length,
            "details": ";".join(details),
        }


def get_timeline_objects_summary(reader, timeline_guid) -> str:
    objects = []
    for item in iter_timeline_objects(reader, timeline_guid) or []:
        label = item["type"]
        if item["name"]:
            label += f":{item['name']}"
        label += f"@{item['start']}"
        if item["end"]:
            label += f"-{item['end']}"
        if item["length"]:
            label += f"({item['length']})"
        if item["details"]:
            label += f"[{item['details']}]"
        objects.append(label)
    return ";".join(objects)


def get_event_parameters(reader, event_node, string_tree) -> str:
    params = []
    for layout_guid in event_node.ParameterLayouts:
        name = ""
        if reader.ParameterLayoutNodes.ContainsKey(layout_guid):
            layout = reader.ParameterLayoutNodes[layout_guid]
            name = try_get_string(string_tree, layout.ParameterGuid)
            if not name:
                name = str(layout.ParameterGuid)
        if not name:
            name = try_get_string(string_tree, layout_guid) or str(layout_guid)
        params.append(name)
    return ";".join(params)


def get_parameter_name(string_tree, parameter_guid, parameter_node=None) -> str:
    name = try_get_string(string_tree, parameter_guid)
    if not name and parameter_node is not None:
        name = getattr(parameter_node, "Name", "") or ""
    return name or str(parameter_guid)


def format_float(value) -> str:
    if value is None:
        return ""
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def export_parameters(readers_by_bank_name: dict[str, object], string_tree, out_path: Path):
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow([
            "Bank",
            "ParameterGuid",
            "ParameterName",
            "ParameterType",
            "Minimum",
            "Maximum",
            "Range",
            "DefaultValue",
            "Labels",
            "EventPaths",
        ])

        for bank_name, reader in readers_by_bank_name.items():
            event_paths_by_parameter_guid = {}
            layout_parameter_guids = set()

            for pair in reader.EventNodes:
                event_guid = pair.Key
                event_node = pair.Value
                event_path = try_get_string(string_tree, event_guid)
                for layout_guid in event_node.ParameterLayouts:
                    parameter_guid = layout_guid
                    if reader.ParameterLayoutNodes.ContainsKey(layout_guid):
                        parameter_guid = reader.ParameterLayoutNodes[layout_guid].ParameterGuid
                    parameter_key = str(parameter_guid)
                    layout_parameter_guids.add(parameter_key)
                    if event_path:
                        event_paths_by_parameter_guid.setdefault(parameter_key, set()).add(event_path)

            parameter_rows = []
            seen_parameter_guids = set()
            for pair in reader.ParameterNodes:
                parameter_guid = pair.Key
                parameter_node = pair.Value
                parameter_key = str(parameter_guid)
                seen_parameter_guids.add(parameter_key)
                minimum = format_float(getattr(parameter_node, "Minimum", None))
                maximum = format_float(getattr(parameter_node, "Maximum", None))
                labels = getattr(parameter_node, "Labels", None) or []
                parameter_rows.append([
                    bank_name,
                    parameter_key,
                    get_parameter_name(string_tree, parameter_guid, parameter_node),
                    str(getattr(parameter_node, "Type", "")),
                    minimum,
                    maximum,
                    f"{minimum}..{maximum}" if minimum or maximum else "",
                    format_float(getattr(parameter_node, "DefaultValue", None)),
                    ";".join(str(label) for label in labels),
                    ";".join(sorted(event_paths_by_parameter_guid.get(parameter_key, []))),
                ])

            # Keep layout-only references visible if a bank references a parameter not present in ParameterNodes.
            for parameter_key in sorted(layout_parameter_guids - seen_parameter_guids):
                parameter_rows.append([
                    bank_name,
                    parameter_key,
                    try_get_string(string_tree, parameter_key) or parameter_key,
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    ";".join(sorted(event_paths_by_parameter_guid.get(parameter_key, []))),
                ])

            for row in sorted(parameter_rows, key=lambda item: (item[2].lower(), item[1])):
                writer.writerow(row)


def get_sample_name(reader, waveform_resource_guid) -> str:
    if not reader.WavEntries.ContainsKey(waveform_resource_guid):
        return ""

    entry = reader.WavEntries[waveform_resource_guid]
    try:
        if (
            reader.SoundBankData.Count > 0
            and entry.SoundBankIndex < reader.SoundBankData.Count
            and entry.SubsoundIndex < reader.SoundBankData[entry.SoundBankIndex].Samples.Count
        ):
            sample = reader.SoundBankData[entry.SoundBankIndex].Samples[entry.SubsoundIndex]
            return getattr(sample, "Name", "") or ""
    except (AttributeError, IndexError, TypeError):
        return ""

    return f"SoundBank_{entry.SoundBankIndex}:Subsound_{entry.SubsoundIndex}"


def collect_instrument_assets(reader, instrument_guid, visited=None):
    if visited is None:
        visited = set()

    guid_key = str(instrument_guid)
    if guid_key in visited:
        return []
    visited.add(guid_key)

    if not reader.InstrumentNodes.ContainsKey(instrument_guid):
        return []

    instrument = reader.InstrumentNodes[instrument_guid]
    instrument_type = get_node_type_name(instrument)
    instrument_name = getattr(instrument, "Name", "") or instrument_type
    assets = []

    waveform_resource_guid = getattr(instrument, "WaveformResourceGuid", None)
    if waveform_resource_guid is not None:
        asset_name = get_sample_name(reader, waveform_resource_guid)
        assets.append((instrument_type, instrument_name, asset_name))
        return assets

    playlist = getattr(instrument, "PlaylistBody", None)
    if playlist is not None:
        for entry in getattr(playlist, "Entries", []):
            assets.extend(collect_instrument_assets(reader, entry.Guid, visited))

    body = getattr(instrument, "InstrumentBody", None)
    timeline_guid = getattr(body, "TimelineGuid", None) if body is not None else None
    if timeline_guid is not None and reader.TimelineNodes.ContainsKey(timeline_guid):
        timeline = reader.TimelineNodes[timeline_guid]
        for box in list(timeline.TriggerBoxes) + list(timeline.TimeLockedTriggerBoxes):
            assets.extend(collect_instrument_assets(reader, box.Guid, visited))

    if not assets:
        assets.append((instrument_type, instrument_name, ""))

    return assets


def get_timeline_markers(reader, timeline_guid) -> str:
    if not reader.TimelineNodes.ContainsKey(timeline_guid):
        return ""

    markers = []
    timeline = reader.TimelineNodes[timeline_guid]
    for marker in timeline.TimelineNamedMarkers:
        markers.append(f"{marker.Name}@{format_timeline_position(marker.Position)}")
    return ";".join(markers)


def get_timeline_trigger_boxes(reader, timeline_guid):
    if not reader.TimelineNodes.ContainsKey(timeline_guid):
        return []

    timeline = reader.TimelineNodes[timeline_guid]
    return list(timeline.TriggerBoxes) + list(timeline.TimeLockedTriggerBoxes)


def write_music_module_rows(writer, bank_name, path, event_guid, params_str, track_index, track_name, box, reader, markers_str, timeline_objects_str):
    module_guid = box.Guid
    module_start = format_timeline_position(box.StartTime)
    module_length = format_timeline_position(box.Length)
    assets = collect_instrument_assets(reader, module_guid)

    if not assets:
        writer.writerow([bank_name, path, str(event_guid), params_str, track_index, track_name, str(module_guid), "", "", "", module_start, module_length, markers_str, timeline_objects_str])
        return

    for module_type, module_name, asset_name in assets:
        writer.writerow([
            bank_name,
            path,
            str(event_guid),
            params_str,
            track_index,
            track_name,
            str(module_guid),
            module_type,
            module_name,
            asset_name,
            module_start,
            module_length,
            markers_str,
            timeline_objects_str,
        ])


def export_detailed_music_info(readers_by_bank_name: dict[str, object], string_tree, out_path: Path):
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow([
            "Bank",
            "EventPath",
            "EventGuid",
            "Parameters",
            "TrackIndex",
            "TrackName",
            "ModuleGuid",
            "ModuleType",
            "ModuleName",
            "AssetName",
            "ModuleStart",
            "ModuleLength",
            "TimelineMarkers",
            "TimelineObjects",
        ])

        for bank_name, reader in readers_by_bank_name.items():
            for pair in reader.EventNodes:
                event_guid = pair.Key
                event_node = pair.Value
                path = try_get_string(string_tree, event_guid)
                if not path.lower().startswith("event:/music/"):
                    continue

                params_str = get_event_parameters(reader, event_node, string_tree)
                markers_str = get_timeline_markers(reader, event_node.TimelineGuid)
                timeline_objects_str = get_timeline_objects_summary(reader, event_node.TimelineGuid)
                tracks = list(event_node.NonMasterTracks)
                event_boxes = get_timeline_trigger_boxes(reader, event_node.TimelineGuid)

                if event_boxes:
                    if tracks and len(tracks) == len(event_boxes):
                        for track_index, box in enumerate(event_boxes):
                            track_guid = tracks[track_index]
                            track_name = try_get_string(string_tree, track_guid) or f"Track_{track_index}"
                            write_music_module_rows(writer, bank_name, path, event_guid, params_str, track_index, track_name, box, reader, markers_str, timeline_objects_str)
                    else:
                        for module_index, box in enumerate(event_boxes):
                            write_music_module_rows(writer, bank_name, path, event_guid, params_str, "", "", box, reader, markers_str, timeline_objects_str)
                    continue

                if not tracks:
                    writer.writerow([bank_name, path, str(event_guid), params_str, "", "", "", "", "", "", "", "", markers_str, timeline_objects_str])
                    continue

                for track_index, track_guid in enumerate(tracks):
                    track_name = try_get_string(string_tree, track_guid) or f"Track_{track_index}"
                    if not reader.TimelineNodes.ContainsKey(track_guid):
                        assets = collect_instrument_assets(reader, track_guid)
                        if not assets:
                            writer.writerow([bank_name, path, str(event_guid), params_str, track_index, track_name, str(track_guid), "", "", "", "", "", markers_str, timeline_objects_str])
                            continue

                        for module_type, module_name, asset_name in assets:
                            writer.writerow([
                                bank_name,
                                path,
                                str(event_guid),
                                params_str,
                                track_index,
                                track_name,
                                str(track_guid),
                                module_type,
                                module_name,
                                asset_name,
                                "",
                                "",
                                markers_str,
                                timeline_objects_str,
                            ])
                        continue

                    track_timeline = reader.TimelineNodes[track_guid]
                    boxes = get_timeline_trigger_boxes(reader, track_guid)
                    if not boxes:
                        writer.writerow([bank_name, path, str(event_guid), params_str, track_index, track_name, "", "", "", "", "", "", markers_str, timeline_objects_str])
                        continue

                    for box in boxes:
                        write_music_module_rows(writer, bank_name, path, event_guid, params_str, track_index, track_name, box, reader, markers_str, timeline_objects_str)


def export_music_timeline_objects(readers_by_bank_name: dict[str, object], string_tree, out_path: Path):
    with out_path.open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow([
            "Bank",
            "EventPath",
            "EventGuid",
            "TimelineGuid",
            "ObjectType",
            "ObjectGuid",
            "Name",
            "Start",
            "End",
            "Length",
            "Details",
        ])

        for bank_name, reader in readers_by_bank_name.items():
            for pair in reader.EventNodes:
                event_guid = pair.Key
                event_node = pair.Value
                path = try_get_string(string_tree, event_guid)
                if not path.lower().startswith("event:/music/"):
                    continue

                for item in iter_timeline_objects(reader, event_node.TimelineGuid) or []:
                    writer.writerow([
                        bank_name,
                        path,
                        str(event_guid),
                        str(event_node.TimelineGuid),
                        item["type"],
                        item["guid"],
                        item["name"],
                        item["start"],
                        item["end"],
                        item["length"],
                        item["details"],
                    ])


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

    export_parameters(readers_by_bank_name, string_tree, out_dir / "parameters.tsv")
    export_events(readers_by_bank_name, string_tree, out_dir / "events.tsv")
    export_detailed_music_info(readers_by_bank_name, string_tree, out_dir / "event_Music_details.tsv")
    export_music_timeline_objects(readers_by_bank_name, string_tree, out_dir / "event_Music_timeline.tsv")
    export_bus_vca_relationships(readers_by_bank_name, string_tree, out_dir / "bus_vca_relationships.tsv")
    export_snapshot_types(readers_by_bank_name, string_tree, out_dir / "snapshot_types.tsv")

    print(f"Wrote {out_dir / 'master_strings.tsv'}")
    print(f"Wrote {out_dir / 'parameters.tsv'}")
    print(f"Wrote {out_dir / 'events.tsv'}")
    print(f"Wrote {out_dir / 'event_Music_details.tsv'}")
    print(f"Wrote {out_dir / 'event_Music_timeline.tsv'}")
    print(f"Wrote {out_dir / 'bus_vca_relationships.tsv'}")
    print(f"Wrote {out_dir / 'snapshot_types.tsv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
