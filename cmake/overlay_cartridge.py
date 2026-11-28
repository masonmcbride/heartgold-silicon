"""Validated original ARM9 overlay inputs for a source cartridge.

No overlay addresses, sizes, file IDs, or binaries are synthesized.
"""
import hashlib
import json
import struct
from pathlib import Path

RECORD_BYTES = 32


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load(spec_path, first_file_id):
    spec_path = Path(spec_path).resolve()
    spec = json.loads(spec_path.read_text())
    if set(spec) != {"table", "table_sha256", "files"}:
        raise ValueError("Overlay spec requires table, table_sha256, files")

    def resolve(name):
        path = (spec_path.parent / name).resolve()
        if not path.is_file():
            raise ValueError(f"Missing original overlay input: {path}")
        return path

    table_path = resolve(spec["table"])
    if sha256(table_path) != spec["table_sha256"]:
        raise ValueError("ARM9 overlay table checksum mismatch")

    table = table_path.read_bytes()
    if not table or len(table) % RECORD_BYTES:
        raise ValueError("ARM9 overlay table must contain complete 32-byte records")

    if not isinstance(spec["files"], list):
        raise ValueError("Overlay files must be a list")

    files = {}
    for item in spec["files"]:
        if set(item) != {"file_id", "path", "sha256"}:
            raise ValueError("Overlay file requires file_id, path, sha256")
        file_id = item["file_id"]
        if type(file_id) is not int or file_id < first_file_id:
            raise ValueError("Overlay file ID overlaps original NitroFS resources")
        if file_id in files:
            raise ValueError("Duplicate overlay file ID")
        path = resolve(item["path"])
        if sha256(path) != item["sha256"]:
            raise ValueError(f"Overlay file {file_id} checksum mismatch")
        files[file_id] = path

    expected = set(range(first_file_id, first_file_id + len(files)))
    if set(files) != expected:
        raise ValueError(
            "Overlay file IDs must be contiguous after NitroFS resource IDs; "
            "cannot silently remap original cartridge file IDs"
        )

    referenced = set()
    for index in range(len(table) // RECORD_BYTES):
        fields = struct.unpack_from("<8I", table, index * RECORD_BYTES)
        overlay_id, file_id = fields[0], fields[6]
        if overlay_id != index:
            raise ValueError(f"Overlay record {index} has ID {overlay_id}")
        if file_id not in files:
            raise ValueError(
                f"Overlay {overlay_id} refers to unavailable FAT file {file_id}"
            )
        if file_id in referenced:
            raise ValueError(f"Overlay FAT file {file_id} reused")
        referenced.add(file_id)

    if referenced != set(files):
        raise ValueError("Overlay payloads without corresponding table records")

    return table, [
        dict(path=f"__arm9_overlay_file_{file_id}",
             source=str(files[file_id]), file_id=file_id,
             overlay_payload=True)
        for file_id in sorted(files)
    ]
