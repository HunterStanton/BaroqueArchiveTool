#!/usr/bin/env python3
"""
Quick and dirty extractor script for DATA.DIR / DATA.BIN archives from the PS2 game Baroque

Does not currently support rebuilding these files, but that will be supported in the future
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


PRIMARY_RECORD_SIZE = 0x20
SECONDARY_RECORD_SIZE = 0x1C
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


# these seem right? idk it lets me extract them correctly so if it is not completely right it is very close, this is not really a complex format
# in fact I did not need to reverse engineer the game itself to figure this out, it seems pretty self-explanatory, the only thing I am unsure about is the flags
@dataclass(frozen=True)
class Node:
    index: int
    name: str
    flag: int
    span: int
    file_count: int
    file_list_offset: int

    @property
    def is_dir(self) -> bool:
        return self.file_count == 0 and self.file_list_offset == 0


@dataclass(frozen=True)
class FileRecord:
    name: str
    kind: int
    size: int
    offset: int


@dataclass(frozen=True)
class ExtractEntry:
    output_path: Path
    source_offset: int
    size: int
    kind: int
    archive_path: str
    chunk_name: str | None


def parse_name(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii", "replace")


def parse_primary_nodes(dir_data: bytes) -> list[Node]:
    nodes: list[Node] = []

    for offset in range(0, len(dir_data) - PRIMARY_RECORD_SIZE + 1, PRIMARY_RECORD_SIZE):
        record = dir_data[offset : offset + PRIMARY_RECORD_SIZE]
        name = parse_name(record[:16])
        flag, span, file_count, file_list_offset = struct.unpack("<4I", record[16:])

        if name == "" and flag == span == file_count == file_list_offset == 0:
            return nodes

        nodes.append(
            Node(
                index=len(nodes),
                name=name,
                flag=flag,
                span=span,
                file_count=file_count,
                file_list_offset=file_list_offset,
            )
        )

    raise ValueError("DATA.DIR primary table has no all-zero terminator")


def parse_file_records(dir_data: bytes, node: Node) -> list[FileRecord]:
    if node.file_count == 0:
        return []

    start = node.file_list_offset
    end = start + node.file_count * SECONDARY_RECORD_SIZE
    if start < 0 or end > len(dir_data):
        # this shouldn't ever happen, but just in case
        raise ValueError(
            f"File list for node {node.index} {node.name!r} is outside DATA.DIR: "
            f"0x{start:X}..0x{end:X}"
        )

    records: list[FileRecord] = []
    for index in range(node.file_count):
        offset = start + index * SECONDARY_RECORD_SIZE
        record = dir_data[offset : offset + SECONDARY_RECORD_SIZE]
        name = parse_name(record[:16])
        kind, size, file_offset = struct.unpack("<3I", record[16:])
        records.append(FileRecord(name=name, kind=kind, size=size, offset=file_offset))

    return records


def walk_nodes(nodes: list[Node]) -> Iterable[tuple[Node, tuple[str, ...]]]:
    def walk(index: int, prefix: tuple[str, ...]) -> Iterable[tuple[Node, tuple[str, ...]]]:
        node = nodes[index]
        path = prefix + ((node.name,) if node.name else ())
        yield node, path

        if not node.is_dir:
            return

        end = index + node.span
        child = index + 1
        while child < end:
            yield from walk(child, path)
            child_node = nodes[child]
            child += child_node.span if child_node.is_dir else 1

    index = 0
    while index < len(nodes):
        node = nodes[index]
        yield from walk(index, ())
        index += node.span if node.is_dir else 1


def sanitize_component(component: str) -> str:
    invalid = '<>:"/\\|?*'
    cleaned = "".join("_" if c in invalid or ord(c) < 32 else c for c in component)
    cleaned = cleaned.rstrip(" .")

    if cleaned in {"", ".", ".."}:
        cleaned = "_"

    stem = cleaned.split(".", 1)[0].upper()
    if stem in RESERVED_WINDOWS_NAMES:
        cleaned = "_" + cleaned

    return cleaned


def make_output_path(output_dir: Path, parts: Iterable[str]) -> Path:
    path = output_dir
    for part in parts:
        path /= sanitize_component(part)
    return path


def build_extract_entries(
    dir_data: bytes,
    nodes: list[Node],
    bin_size: int,
    output_dir: Path,
    include_chunks: bool,
) -> list[ExtractEntry]:
    if not nodes or nodes[0].name != "DATA" or nodes[0].file_count == 0:
        raise ValueError("Expected the primary node 0 to be the DATA outer chunk index")

    outer_chunks = parse_file_records(dir_data, nodes[0])
    chunk_map = {record.name: record for record in outer_chunks}
    entries: list[ExtractEntry] = []

    if include_chunks:
        for record in outer_chunks:
            validate_range(record.offset, record.size, bin_size, f"_chunks/{record.name}")
            entries.append(
                ExtractEntry(
                    output_path=make_output_path(output_dir, ("_chunks", record.name)),
                    source_offset=record.offset,
                    size=record.size,
                    kind=record.kind,
                    archive_path=f"_chunks/{record.name}",
                    chunk_name=None,
                )
            )

    for node, path in walk_nodes(nodes):
        if node.file_count == 0:
            continue

        # node idx 0 is the outer chunk index, the actual nested files are described later under top-level chunk nodes such as F100/F101/etc. etc. etc.
        if node.index == 0:
            continue

        records = parse_file_records(dir_data, node)
        top_name = path[0] if path else ""
        parent_chunk = chunk_map.get(top_name)
        offsets_are_relative = parent_chunk is not None and len(path) > 1

        for record in records:
            archive_parts = path + (record.name,)

            if offsets_are_relative:
                assert parent_chunk is not None
                validate_range(
                    record.offset,
                    record.size,
                    parent_chunk.size,
                    "/".join(archive_parts),
                )
                source_offset = parent_chunk.offset + record.offset
                chunk_name = parent_chunk.name
            else:
                validate_range(record.offset, record.size, bin_size, "/".join(archive_parts))
                source_offset = record.offset
                chunk_name = None

            entries.append(
                ExtractEntry(
                    output_path=make_output_path(output_dir, archive_parts),
                    source_offset=source_offset,
                    size=record.size,
                    kind=record.kind,
                    archive_path="/".join(archive_parts),
                    chunk_name=chunk_name,
                )
            )

    check_duplicate_outputs(entries)
    return entries


def validate_range(offset: int, size: int, limit: int, label: str) -> None:
    if offset > limit or size > limit - offset:
        raise ValueError(
            f"{label} range is outside source: offset=0x{offset:X} "
            f"size=0x{size:X} limit=0x{limit:X}"
        )


def check_duplicate_outputs(entries: Iterable[ExtractEntry]) -> None:
    seen: dict[str, str] = {}
    for entry in entries:
        key = str(entry.output_path).casefold()
        previous = seen.get(key)
        if previous is not None:
            raise ValueError(
                f"Duplicate output path {entry.output_path} from both "
                f"{previous} and {entry.archive_path}"
            )
        seen[key] = entry.archive_path


def extract_entries(
    bin_path: Path,
    entries: list[ExtractEntry],
    overwrite: bool,
    verbose: bool,
) -> None:
    with bin_path.open("rb") as bin_file:
        for index, entry in enumerate(entries, 1):
            if entry.output_path.exists() and not overwrite:
                raise FileExistsError(
                    f"{entry.output_path} already exists, use the --overwrite switch to replace files"
                )

            entry.output_path.parent.mkdir(parents=True, exist_ok=True)
            bin_file.seek(entry.source_offset)
            data = bin_file.read(entry.size)
            if len(data) != entry.size:
                raise IOError(
                    f"Short read for {entry.archive_path}: wanted {entry.size}, got {len(data)}"
                )

            entry.output_path.write_bytes(data)

            if verbose and (index == 1 or index % 500 == 0 or index == len(entries)):
                print(f"[{index:5d}/{len(entries):5d}] {entry.archive_path}")


def summarize(nodes: list[Node], entries: list[ExtractEntry], include_chunks: bool) -> str:
    dir_nodes = sum(1 for node in nodes if node.is_dir)
    leaf_nodes = len(nodes) - dir_nodes
    total_size = sum(entry.size for entry in entries)
    relative_entries = sum(1 for entry in entries if entry.chunk_name is not None)
    direct_entries = len(entries) - relative_entries

    return (
        f"Primary nodes: {len(nodes)} ({dir_nodes} dirs, {leaf_nodes} file groups)\n"
        f"Extract entries: {len(entries)} "
        f"({direct_entries} direct, {relative_entries} nested"
        f"{', chunks included' if include_chunks else ''})\n"
        f"Bytes to write: {total_size:,}"
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="BaroqueArchiveTool - Extract DATA.DIR / DATA.BIN archive contents."
    )
    parser.add_argument(
        "output",
        type=Path,
        help="Where the files will be extracted to",
    )
    parser.add_argument(
        "--dir",
        dest="dir_path",
        type=Path,
        default=Path("DATA.DIR"),
        help="Path to DATA.DIR. Looks in the current directory for DATA.DIR by default",
    )
    parser.add_argument(
        "--bin",
        dest="bin_path",
        type=Path,
        default=Path("DATA.BIN"),
        help="Path to DATA.BIN. Looks in the current directory for DATA.BIN by default",
    )
    parser.add_argument(
        "--include-chunks",
        action="store_true",
        help="Also dump the large outer DATA chunks under _chunks/",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace any files that already exist in the output folder",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and validate the archive, but do not actually write anything",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print the current extraction progress as it extracts",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    dir_data = args.dir_path.read_bytes()
    bin_size = args.bin_path.stat().st_size
    nodes = parse_primary_nodes(dir_data)
    entries = build_extract_entries(
        dir_data=dir_data,
        nodes=nodes,
        bin_size=bin_size,
        output_dir=args.output,
        include_chunks=args.include_chunks,
    )

    print(summarize(nodes, entries, args.include_chunks))

    if args.dry_run:
        print("Script was launched as a dry run: no files were written")
        return 0

    extract_entries(
        bin_path=args.bin_path,
        entries=entries,
        overwrite=args.overwrite,
        verbose=args.verbose,
    )
    print(f"extracted to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
