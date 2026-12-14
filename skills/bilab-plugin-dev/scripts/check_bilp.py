#!/usr/bin/env python3
"""Offline stdlib-only compliance validator for Bilibili Innocent Lab .bilp and .bilgroup archives.

Checks enforce the documented contract in Bilibili_Innocent_Lab_Plugin_Standard:
- ZIP magic header, path hygiene, duplicate entries, compression ratio (<= 50x over 256 KiB)
- Size & entry count budgets for DECLARATIVE_BUNDLE (Tier-B), SIGNED_CODE v1, SIGNED_CODE v2
- Forbidden nesting (.apk/.jar) and forbidden com/bilab/plugin/api/ classes inside .dex
- manifest.json schema, reserved namespace guard for external signers, permission closure
- settings_schema.json keyspace (plg.<pluginId>.<localKey>) and widget constraints
- payload-index.json v2 1:1 exact correspondence with payloads/ entries
- META-INF/BILP_SIG.json & META-INF/BILP_SIGNER.json structure, SPKI SHA-256, and exact signableDigest
- ELF64 16 KiB (arm64-v8a) and ELF32 4 KiB (armeabi-v7a) PT_LOAD alignment & TEXTREL checks
- .bilgroup strict bilgroup-manifest.json and recursive member .bilp verification
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import struct
import sys
import zipfile
from pathlib import Path
from typing import Any

# Canonical budgets from BilpPackageBudgets & PluginGroupArchive
MIN_COMPRESSION_RATIO_CHECK_BYTES = 262_144
MAX_COMPRESSION_RATIO = 50.0

MAX_TIER_B_BYTES = 4 * 1024 * 1024
MAX_TIER_B_ENTRIES = 128

MAX_V1_BYTES = 32 * 1024 * 1024
MAX_V1_ENTRIES = 256

MAX_V2_BYTES = 160 * 1024 * 1024
MAX_V2_ENTRIES = 512

MAX_MANIFEST_BYTES = 256 * 1024
MAX_JSON_ENTRY_BYTES = 2 * 1024 * 1024
MAX_ENVELOPE_BYTES = 16 * 1024
MAX_DEX_ENTRY_BYTES = 16 * 1024 * 1024
MAX_NATIVE_ENTRY_BYTES = 64 * 1024 * 1024
MAX_MODEL_ENTRY_BYTES = 64 * 1024 * 1024
MAX_CAPABILITY_TOTAL_BYTES = 96 * 1024 * 1024

MAX_GROUP_MEMBERS = 128
MAX_GROUP_TOTAL_MEMBER_BYTES = 512 * 1024 * 1024
MAX_GROUP_ARCHIVE_BYTES = 514 * 1024 * 1024

MIN_SUPPORTED_API_LEVEL = 1
CURRENT_API_LEVEL = 2

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
LOWER_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
CAP_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
REQ_CAP_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,63}$")
LOCAL_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

RESERVED_EXTERNAL_IDS = {"com.bilab", "com.bilibili_innocent_lab"}
RESERVED_EXTERNAL_PREFIXES = ("com.bilab.", "com.bilibili_innocent_lab.")

OFFICIAL_ROOT_KEY_SHA256 = {
    "ab1415952b7811668389e4cc46cfbf2086de8b61ed644f03437ecc686eca63c7",
    "2fcc3e809b5443600f1fdbefb194d6e76d7abc31deac89b7de9092824af9e058",
}

VALID_TIERS = {"DECLARATIVE_BUNDLE", "SIGNED_CODE"}
VALID_PERMISSIONS = {
    "L0_DATA_ONLY",
    "L1_CONTENT_FILTER",
    "L2_ADAPT_AND_HOOK",
    "L3_NATIVE_OR_PRIVILEGED",
}
VALID_PROCESSES = {"MAIN", "IJK_SERVICE"}
VALID_ACCESS_MODES = {"OBSERVE", "WRITE", "EXCLUSIVE"}
VALID_REQUEST_TIMINGS = {"INSTALL_TIME", "POST_INSTALL", "ON_DEMAND"}
VALID_ABIS = {"arm64-v8a", "armeabi-v7a"}
VALID_PAYLOAD_KINDS = {"NATIVE_LIB", "MODEL_ASSET", "RESOURCE", "DEX"}
VALID_ALGORITHMS = {"Ed25519", "SHA256withECDSA"}
VALID_EXPORT_POLICIES = {"EXPORTABLE", "EXPORT_NEVER"}

PT_LOAD = 1
PT_DYNAMIC = 2
DT_NULL = 0
DT_TEXTREL = 22
DT_FLAGS = 30
DF_TEXTREL = 0x4


class ComplianceError(Exception):
    pass


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _validate_zip_path(name: str, errors: list[str]) -> bool:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name or _has_control_chars(name):
        errors.append(f"Unsafe ZIP entry path: {name!r}")
        return False
    segments = name.split("/")
    if any(seg == ".." for seg in segments):
        errors.append(f"Path traversal segment in ZIP entry: {name!r}")
        return False
    return True


def compute_signable_digest(entries: dict[str, bytes]) -> str:
    """Compute canonical signableDigest matching BilpPackageVerifier (Java DataOutputStream big-endian)."""
    items = []
    for name, data in entries.items():
        if name == "META-INF/BILP_SIG.json":
            continue
        sha_hex = hashlib.sha256(data).hexdigest()
        items.append((name, len(data), sha_hex))
    # Sort by UTF-16 code-unit order to match Kotlin/Java String natural order
    items.sort(key=lambda row: row[0].encode("utf-16-be"))

    buf = io.BytesIO()
    buf.write(struct.pack(">i", len(items)))
    for name, size, sha_hex in items:
        name_bytes = name.encode("utf-8")
        sha_bytes = sha_hex.encode("ascii")
        buf.write(struct.pack(">i", len(name_bytes)))
        buf.write(name_bytes)
        buf.write(struct.pack(">q", size))
        buf.write(struct.pack(">i", len(sha_bytes)))
        buf.write(sha_bytes)
    return hashlib.sha256(buf.getvalue()).hexdigest()


def compute_content_digest(entries: dict[str, bytes]) -> str:
    """Compute content digest excluding manifest.json and META-INF/BILP_SIG.json."""
    filtered = {k: v for k, v in entries.items() if k not in {"manifest.json", "META-INF/BILP_SIG.json"}}
    return compute_signable_digest(filtered)


def verify_elf_alignment(data: bytes, abi: str, label: str, errors: list[str]) -> None:
    """Verify ELF64 (16 KiB, arm64-v8a) or ELF32 (4 KiB, armeabi-v7a) PT_LOAD alignment and no TEXTREL."""
    if len(data) < 64 or data[:4] != b"\x7fELF":
        errors.append(f"{label}: invalid ELF magic")
        return
    ei_class = data[4]
    ei_data = data[5]
    if ei_data != 1:
        errors.append(f"{label}: ELF must be little-endian (EI_DATA=1), got {ei_data}")
        return

    if abi == "arm64-v8a":
        if ei_class != 2:
            errors.append(f"{label}: arm64-v8a requires ELF64 (EI_CLASS=2), got {ei_class}")
            return
        e_machine = struct.unpack_from("<H", data, 18)[0]
        if e_machine != 183:
            errors.append(f"{label}: arm64-v8a requires EM_AARCH64 (183), got {e_machine}")
            return
        e_phoff = struct.unpack_from("<Q", data, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
        page_size = 16384
        is_64 = True
    elif abi == "armeabi-v7a":
        if ei_class != 1:
            errors.append(f"{label}: armeabi-v7a requires ELF32 (EI_CLASS=1), got {ei_class}")
            return
        e_machine = struct.unpack_from("<H", data, 18)[0]
        if e_machine != 40:
            errors.append(f"{label}: armeabi-v7a requires EM_ARM (40), got {e_machine}")
            return
        e_phoff = struct.unpack_from("<I", data, 28)[0]
        e_phentsize, e_phnum = struct.unpack_from("<HH", data, 42)
        page_size = 4096
        is_64 = False
    else:
        errors.append(f"{label}: unsupported ABI {abi!r}")
        return

    if e_phnum == 0 or e_phoff + e_phnum * e_phentsize > len(data):
        errors.append(f"{label}: invalid ELF program header table")
        return

    load_segments: list[tuple[int, int, int]] = []  # (start_page, end_page, p_flags)
    dynamic_ranges: list[tuple[int, int]] = []

    for idx in range(e_phnum):
        off = e_phoff + idx * e_phentsize
        if is_64:
            if e_phentsize < 56:
                errors.append(f"{label}: ELF64 phentsize too small ({e_phentsize})")
                return
            p_type, p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz, p_align = struct.unpack_from(
                "<IIQQQQQQ", data, off
            )
        else:
            if e_phentsize < 32:
                errors.append(f"{label}: ELF32 phentsize too small ({e_phentsize})")
                return
            p_type, p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz, p_flags, p_align = struct.unpack_from(
                "<IIIIIIII", data, off
            )

        if p_type == PT_LOAD:
            if p_align < page_size or p_align % page_size != 0:
                errors.append(f"{label}: PT_LOAD[{idx}] p_align={p_align} must be multiple of {page_size}")
            if (p_offset % page_size) != (p_vaddr % page_size):
                errors.append(
                    f"{label}: PT_LOAD[{idx}] p_offset%page ({p_offset % page_size}) != p_vaddr%page ({p_vaddr % page_size})"
                )
            if p_memsz > 0:
                start_page = p_vaddr // page_size
                end_page = (p_vaddr + p_memsz - 1) // page_size
                load_segments.append((start_page, end_page, p_flags))
        elif p_type == PT_DYNAMIC:
            dynamic_ranges.append((p_offset, p_filesz))

    if not load_segments:
        errors.append(f"{label}: ELF has no PT_LOAD segments")
        return

    for i in range(len(load_segments)):
        s1, e1, f1 = load_segments[i]
        for j in range(i + 1, len(load_segments)):
            s2, e2, f2 = load_segments[j]
            if f1 != f2 and max(s1, s2) <= min(e1, e2):
                errors.append(f"{label}: PT_LOAD segments with different p_flags share a {page_size}-byte virtual page")
                break

    entry_fmt = "<qQ" if is_64 else "<iI"
    entry_size = 16 if is_64 else 8
    for dyn_off, dyn_sz in dynamic_ranges:
        if dyn_off + dyn_sz > len(data):
            continue
        pos = dyn_off
        end = dyn_off + dyn_sz
        while pos + entry_size <= end:
            d_tag, d_val = struct.unpack_from(entry_fmt, data, pos)
            pos += entry_size
            if d_tag == DT_NULL:
                break
            if d_tag == DT_TEXTREL or (d_tag == DT_FLAGS and (d_val & DF_TEXTREL)):
                errors.append(f"{label}: ELF PT_DYNAMIC contains forbidden TEXTREL")
                break


def _read_zip_entries(raw_bytes: bytes, label: str, errors: list[str]) -> dict[str, bytes] | None:
    if len(raw_bytes) < 4 or raw_bytes[:4] not in (b"PK\x03\x04", b"PK\x05\x06"):
        errors.append(f"{label}: invalid ZIP header magic")
        return None
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        errors.append(f"{label}: corrupt ZIP archive: {exc}")
        return None

    entries: dict[str, bytes] = {}
    with zf:
        seen: set[str] = set()
        for info in zf.infolist():
            name = info.filename
            if name in seen:
                errors.append(f"{label}: duplicate ZIP entry: {name}")
                continue
            seen.add(name)
            if not _validate_zip_path(name, errors):
                continue
            if info.is_dir():
                continue
            data = zf.read(info)
            if info.file_size >= 0 and len(data) != info.file_size:
                errors.append(f"{label}: entry {name} size mismatch ({len(data)} != {info.file_size})")
            if len(data) > MIN_COMPRESSION_RATIO_CHECK_BYTES:
                if info.compress_size <= 0 or (len(data) / info.compress_size) > MAX_COMPRESSION_RATIO:
                    errors.append(f"{label}: entry {name} exceeds max compression ratio ({MAX_COMPRESSION_RATIO}x)")
            entries[name] = data
    return entries


def _validate_settings_schema(raw: bytes, expected_plugin_id: str, label: str, errors: list[str]) -> None:
    if len(raw) > MAX_JSON_ENTRY_BYTES:
        errors.append(f"{label}: settings_schema.json exceeds 2 MiB budget")
        return
    try:
        doc = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        errors.append(f"{label}: invalid settings_schema.json JSON: {exc}")
        return
    if not isinstance(doc, dict):
        errors.append(f"{label}: settings_schema.json root must be a JSON object")
        return
    plugin_id = doc.get("pluginId")
    if plugin_id != expected_plugin_id:
        errors.append(f"{label}: settings_schema.json pluginId {plugin_id!r} != manifest.id {expected_plugin_id!r}")
    sv = doc.get("schemaVersion", 1)
    if not _is_int(sv) or sv < 1:
        errors.append(f"{label}: settings_schema.json schemaVersion must be int >= 1")
    fields = doc.get("fields")
    if not isinstance(fields, list):
        errors.append(f"{label}: settings_schema.json requires 'fields' array")
        return
    prefix = f"plg.{expected_plugin_id}."
    seen_keys: set[str] = set()
    for idx, field in enumerate(fields):
        if not isinstance(field, dict):
            errors.append(f"{label}: settings_schema.json fields[{idx}] must be an object")
            continue
        key = field.get("key")
        if not isinstance(key, str) or not key.startswith(prefix):
            errors.append(f"{label}: settings_schema.json fields[{idx}].key {key!r} must start with {prefix!r}")
        else:
            local_key = key[len(prefix):]
            if not LOCAL_KEY_RE.fullmatch(local_key) or ".." in local_key:
                errors.append(f"{label}: settings_schema.json invalid localKey {local_key!r}")
            if key in seen_keys:
                errors.append(f"{label}: settings_schema.json duplicate key {key!r}")
            seen_keys.add(key)
        title = field.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{label}: settings_schema.json fields[{idx}].title must be non-blank string")
        ep = field.get("exportPolicy", "EXPORTABLE")
        if ep not in VALID_EXPORT_POLICIES:
            errors.append(f"{label}: settings_schema.json fields[{idx}].exportPolicy invalid: {ep!r}")
        ftype = field.get("type")
        if not isinstance(ftype, str):
            errors.append(f"{label}: settings_schema.json fields[{idx}].type must be string")
            continue
        norm = ftype.strip().lower()
        if norm in {"bool", "boolean"}:
            if "defaultValue" in field and not isinstance(field["defaultValue"], bool):
                errors.append(f"{label}: settings_schema.json bool field {key!r} defaultValue must be boolean")
        elif norm in {"int", "integer"}:
            dv, mn, mx = field.get("defaultValue"), field.get("min"), field.get("max")
            if not (_is_int(dv) and _is_int(mn) and _is_int(mx)):
                errors.append(f"{label}: settings_schema.json int field {key!r} requires int defaultValue, min, max")
            elif not (mn <= dv <= mx):
                errors.append(f"{label}: settings_schema.json int field {key!r} violates min <= defaultValue <= max")
        elif norm in {"text", "string"}:
            if "defaultValue" in field and not isinstance(field["defaultValue"], str):
                errors.append(f"{label}: settings_schema.json text field {key!r} defaultValue must be string")
            ml = field.get("maxLength", 4096)
            if not _is_int(ml) or ml <= 0:
                errors.append(f"{label}: settings_schema.json text field {key!r} maxLength must be int > 0")
        elif norm == "enum":
            opts = field.get("options")
            if not isinstance(opts, list) or not opts or not all(isinstance(o, str) and o.strip() for o in opts):
                errors.append(f"{label}: settings_schema.json enum field {key!r} requires non-empty string options[]")
            elif len(set(opts)) != len(opts):
                errors.append(f"{label}: settings_schema.json enum field {key!r} has duplicate options")
            elif "defaultValue" in field and field["defaultValue"] not in opts:
                errors.append(f"{label}: settings_schema.json enum field {key!r} defaultValue not in options")
        else:
            errors.append(f"{label}: settings_schema.json unsupported field type {ftype!r}")


def _validate_manifest(raw: bytes, label: str, errors: list[str]) -> dict[str, Any] | None:
    if len(raw) > MAX_MANIFEST_BYTES:
        errors.append(f"{label}: manifest.json exceeds 256 KiB budget ({len(raw)} B)")
        return None
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        errors.append(f"{label}: invalid manifest.json JSON: {exc}")
        return None
    if not isinstance(manifest, dict):
        errors.append(f"{label}: manifest.json root must be a JSON object")
        return None

    for req in ("id", "versionCode", "versionName", "displayName", "tier"):
        if req not in manifest:
            errors.append(f"{label}: manifest.json missing required field {req!r}")

    plugin_id = manifest.get("id")
    if not isinstance(plugin_id, str) or not ID_RE.fullmatch(plugin_id) or ".." in plugin_id:
        errors.append(f"{label}: invalid manifest.id {plugin_id!r}")

    vc = manifest.get("versionCode")
    if not _is_int(vc) or vc < 1 or vc > 2_147_483_647:
        errors.append(f"{label}: invalid manifest.versionCode {vc!r}")

    for str_field in ("versionName", "displayName"):
        val = manifest.get(str_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{label}: manifest.{str_field} must be non-blank string")

    tier = manifest.get("tier")
    if tier not in VALID_TIERS:
        errors.append(f"{label}: invalid manifest.tier {tier!r} (expected one of {sorted(VALID_TIERS)})")

    min_api = manifest.get("minApiLevel", CURRENT_API_LEVEL)
    max_api = manifest.get("maxApiLevel", CURRENT_API_LEVEL)
    if not _is_int(min_api) or min_api < MIN_SUPPORTED_API_LEVEL:
        errors.append(f"{label}: invalid manifest.minApiLevel {min_api!r}")
    if not _is_int(max_api) or max_api < 1:
        errors.append(f"{label}: invalid manifest.maxApiLevel {max_api!r}")
    if _is_int(min_api) and _is_int(max_api):
        if max_api < min_api:
            errors.append(f"{label}: manifest.maxApiLevel ({max_api}) < minApiLevel ({min_api})")
        if min_api > CURRENT_API_LEVEL or max_api < MIN_SUPPORTED_API_LEVEL:
            errors.append(
                f"{label}: manifest API range [{min_api}, {max_api}] does not intersect supported [{MIN_SUPPORTED_API_LEVEL}, {CURRENT_API_LEVEL}]"
            )

    min_host = manifest.get("minHostVersionCode", 0)
    max_host = manifest.get("maxHostVersionCode")
    if not _is_int(min_host) or min_host < 0:
        errors.append(f"{label}: invalid manifest.minHostVersionCode {min_host!r}")
    if max_host is not None and (not _is_int(max_host) or (_is_int(min_host) and max_host < min_host)):
        errors.append(f"{label}: invalid manifest.maxHostVersionCode {max_host!r}")

    perms = manifest.get("permissions", [])
    if not isinstance(perms, list) or not all(isinstance(p, str) and p in VALID_PERMISSIONS for p in perms):
        errors.append(f"{label}: invalid manifest.permissions {perms!r}")
        perm_set: set[str] = set()
    else:
        perm_set = set(perms)

    entry_class = manifest.get("entryClass")
    if tier == "SIGNED_CODE":
        if not isinstance(entry_class, str) or not entry_class.strip():
            errors.append(f"{label}: SIGNED_CODE requires non-blank manifest.entryClass")
    elif tier == "DECLARATIVE_BUNDLE":
        if entry_class is not None:
            errors.append(f"{label}: DECLARATIVE_BUNDLE must omit or set manifest.entryClass to null")
        if "L3_NATIVE_OR_PRIVILEGED" in perm_set:
            errors.append(f"{label}: DECLARATIVE_BUNDLE cannot request L3_NATIVE_OR_PRIVILEGED")

    caps = manifest.get("capabilities")
    if caps is None:
        caps = manifest.get("provides", [])
    if not isinstance(caps, list) or len(caps) > 8:
        errors.append(f"{label}: manifest.capabilities must be an array with <= 8 items")
    else:
        for idx, cap in enumerate(caps):
            if not isinstance(cap, dict):
                errors.append(f"{label}: manifest.capabilities[{idx}] must be an object")
                continue
            for req in ("localId", "displayName", "permission"):
                val = cap.get(req)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"{label}: manifest.capabilities[{idx}].{req} must be non-blank string")
            cperm = cap.get("permission")
            if cperm not in VALID_PERMISSIONS:
                errors.append(f"{label}: manifest.capabilities[{idx}].permission invalid: {cperm!r}")
            elif cperm not in perm_set:
                errors.append(
                    f"{label}: manifest.capabilities[{idx}].permission {cperm!r} is not declared in manifest.permissions"
                )

    reqs = manifest.get("requires", [])
    if not isinstance(reqs, list) or len(reqs) > 16:
        errors.append(f"{label}: manifest.requires must be an array with <= 16 items")
    else:
        for idx, req_item in enumerate(reqs):
            if not isinstance(req_item, dict):
                errors.append(f"{label}: manifest.requires[{idx}] must be an object")
                continue
            cid = req_item.get("capabilityId")
            if not isinstance(cid, str) or not REQ_CAP_ID_RE.fullmatch(cid):
                errors.append(f"{label}: manifest.requires[{idx}].capabilityId invalid: {cid!r}")
            am = req_item.get("accessMode", "OBSERVE")
            if am not in VALID_ACCESS_MODES:
                errors.append(f"{label}: manifest.requires[{idx}].accessMode invalid: {am!r}")
            rt = req_item.get("requestTiming", "INSTALL_TIME")
            if rt not in VALID_REQUEST_TIMINGS:
                errors.append(f"{label}: manifest.requires[{idx}].requestTiming invalid: {rt!r}")
            rprocs = req_item.get("processes", ["MAIN"])
            if not isinstance(rprocs, list) or not rprocs or not all(p in VALID_PROCESSES for p in rprocs):
                errors.append(f"{label}: manifest.requires[{idx}].processes invalid: {rprocs!r}")

    procs = manifest.get("targetProcesses", ["MAIN"])
    if not isinstance(procs, list) or not procs or not all(p in VALID_PROCESSES for p in procs):
        errors.append(f"{label}: manifest.targetProcesses must be non-empty subset of {sorted(VALID_PROCESSES)}")

    for hex_field in ("sha256", "publicKeySha256"):
        hval = manifest.get(hex_field)
        if hval is not None and (not isinstance(hval, str) or not HEX64_RE.fullmatch(hval)):
            errors.append(f"{label}: manifest.{hex_field} must be 64-char hex or null")

    return manifest


def validate_bilp_bytes(raw_bytes: bytes, label: str) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    info: dict[str, Any] = {"format": "bilp"}

    entries = _read_zip_entries(raw_bytes, label, errors)
    if entries is None:
        return errors, info

    if "manifest.json" not in entries:
        errors.append(f"{label}: missing required manifest.json")
        return errors, info

    manifest = _validate_manifest(entries["manifest.json"], label, errors)
    if manifest is None:
        return errors, info

    tier = manifest.get("tier")
    plugin_id = manifest.get("id", "")
    perms = set(manifest.get("permissions", []) if isinstance(manifest.get("permissions"), list) else [])
    has_payloads = any(name.startswith("payloads/") for name in entries)
    has_payload_index = "payload-index.json" in entries
    is_v2 = has_payloads or has_payload_index
    info.update({"pluginId": plugin_id, "tier": tier, "layout": "v2" if is_v2 else "v1", "entries": len(entries)})

    # Archive-level budgets
    total_uncompressed = sum(len(data) for data in entries.values())
    if tier == "DECLARATIVE_BUNDLE":
        if len(raw_bytes) > MAX_TIER_B_BYTES or total_uncompressed > MAX_TIER_B_BYTES:
            errors.append(f"{label}: DECLARATIVE_BUNDLE exceeds 4 MiB budget")
        if len(entries) > MAX_TIER_B_ENTRIES:
            errors.append(f"{label}: DECLARATIVE_BUNDLE exceeds {MAX_TIER_B_ENTRIES} entries")
    else:
        max_bytes = MAX_V2_BYTES if is_v2 else MAX_V1_BYTES
        max_entries = MAX_V2_ENTRIES if is_v2 else MAX_V1_ENTRIES
        if len(raw_bytes) > max_bytes or total_uncompressed > max_bytes:
            errors.append(f"{label}: SIGNED_CODE {info['layout']} exceeds {max_bytes} B budget")
        if len(entries) > max_entries:
            errors.append(f"{label}: SIGNED_CODE {info['layout']} exceeds {max_entries} entries")

    # Entry-level security checks
    has_dex = False
    for name, data in entries.items():
        lower = name.lower()
        if lower.endswith(".apk") or lower.endswith(".jar"):
            errors.append(f"{label}: forbidden nested archive {name!r}")
        if name.startswith("com/bilab/plugin/api/"):
            errors.append(f"{label}: forbidden bundled API path {name!r}")
        if tier == "DECLARATIVE_BUNDLE":
            if lower.endswith(".dex") or lower.endswith(".so") or name == "payload-index.json" or name.startswith("payloads/"):
                errors.append(f"{label}: DECLARATIVE_BUNDLE forbids entry {name!r}")
        if lower.endswith(".dex"):
            has_dex = True
            if len(data) > MAX_DEX_ENTRY_BYTES:
                errors.append(f"{label}: DEX entry {name!r} exceeds 16 MiB budget")
            if b"Lcom/bilab/plugin/api/" in data:
                errors.append(f"{label}: DEX entry {name!r} bundles forbidden com/bilab/plugin/api/ classes")
        if lower.endswith(".so"):
            if len(data) > MAX_NATIVE_ENTRY_BYTES:
                errors.append(f"{label}: native library {name!r} exceeds 64 MiB budget")
            if "L3_NATIVE_OR_PRIVILEGED" not in perms:
                errors.append(f"{label}: native library {name!r} requires L3_NATIVE_OR_PRIVILEGED permission")
            # Determine ABI from v1 lib/<abi>/<file>.so or v2 payloads/<cap>/<abi>/<file>.so
            parts = name.split("/")
            if len(parts) == 3 and parts[0] == "lib" and parts[1] in VALID_ABIS:
                verify_elf_alignment(data, parts[1], f"{label}:{name}", errors)
            elif len(parts) == 4 and parts[0] == "payloads" and parts[2] in VALID_ABIS:
                verify_elf_alignment(data, parts[2], f"{label}:{name}", errors)
            else:
                errors.append(f"{label}: native library {name!r} has invalid ABI path layout")

    if tier == "SIGNED_CODE" and not has_dex:
        errors.append(f"{label}: SIGNED_CODE package must contain at least one .dex entry")

    # Optional manifest.sha256 content digest check
    if isinstance(manifest.get("sha256"), str):
        actual_content_sha = compute_content_digest(entries)
        if manifest["sha256"].lower() != actual_content_sha:
            errors.append(f"{label}: manifest.sha256 mismatch (expected {actual_content_sha}, got {manifest['sha256']})")

    # Optional settings_schema.json check
    if "settings_schema.json" in entries:
        _validate_settings_schema(entries["settings_schema.json"], plugin_id, label, errors)

    # Optional dex_queries.json bound check (<= 8 queries, uniqueOnly)
    if "dex_queries.json" in entries:
        try:
            dq_raw = json.loads(entries["dex_queries.json"].decode("utf-8"))
            dq_list = dq_raw.get("queries") if isinstance(dq_raw, dict) else dq_raw
            if not isinstance(dq_list, list) or len(dq_list) > 8:
                errors.append(f"{label}: dex_queries.json must contain <= 8 queries")
        except Exception as exc:
            errors.append(f"{label}: invalid dex_queries.json: {exc}")

    # v2 payload-index.json 1:1 check
    if has_payloads and not has_payload_index:
        errors.append(f"{label}: payloads/ present without payload-index.json")
    elif has_payload_index:
        _validate_payload_index(entries, perms, label, errors)

    # Signature & signer checks
    signable = compute_signable_digest(entries)
    info["signableDigest"] = signable
    has_sig = "META-INF/BILP_SIG.json" in entries
    has_signer = "META-INF/BILP_SIGNER.json" in entries

    if tier == "SIGNED_CODE" and not has_sig:
        errors.append(f"{label}: SIGNED_CODE requires META-INF/BILP_SIG.json")
    if tier == "DECLARATIVE_BUNDLE" and not has_sig and manifest.get("publicKeySha256") is not None:
        errors.append(f"{label}: unsigned DECLARATIVE_BUNDLE must not declare manifest.publicKeySha256")

    signer_pub_sha: str | None = None
    if has_signer:
        raw_signer = entries["META-INF/BILP_SIGNER.json"]
        if len(raw_signer) > MAX_ENVELOPE_BYTES:
            errors.append(f"{label}: META-INF/BILP_SIGNER.json exceeds 16 KiB budget")
        else:
            try:
                signer_doc = json.loads(raw_signer.decode("utf-8"))
                if not isinstance(signer_doc, dict):
                    raise ValueError("must be JSON object")
                alg = signer_doc.get("algorithm")
                if alg not in VALID_ALGORITHMS:
                    errors.append(f"{label}: BILP_SIGNER.json unsupported algorithm {alg!r}")
                if not isinstance(signer_doc.get("keyId"), str) or not signer_doc["keyId"].strip():
                    errors.append(f"{label}: BILP_SIGNER.json requires non-blank keyId")
                pub_b64 = signer_doc.get("publicKeyBase64")
                pub_sha = signer_doc.get("publicKeySha256")
                if not isinstance(pub_b64, str) or not isinstance(pub_sha, str) or not HEX64_RE.fullmatch(pub_sha):
                    errors.append(f"{label}: BILP_SIGNER.json requires valid publicKeyBase64 and 64-hex publicKeySha256")
                else:
                    der = base64.b64decode(pub_b64, validate=True)
                    calc_sha = hashlib.sha256(der).hexdigest()
                    if calc_sha != pub_sha.lower():
                        errors.append(
                            f"{label}: BILP_SIGNER.json publicKeySha256 mismatch (DER SHA-256={calc_sha}, declared={pub_sha})"
                        )
                    signer_pub_sha = calc_sha
                    if calc_sha not in OFFICIAL_ROOT_KEY_SHA256:
                        if plugin_id in RESERVED_EXTERNAL_IDS or any(
                            plugin_id.startswith(pfx) for pfx in RESERVED_EXTERNAL_PREFIXES
                        ):
                            errors.append(
                                f"{label}: external signer cannot claim reserved namespace pluginId {plugin_id!r}"
                            )
            except Exception as exc:
                errors.append(f"{label}: invalid META-INF/BILP_SIGNER.json: {exc}")

    if has_sig:
        raw_sig = entries["META-INF/BILP_SIG.json"]
        if len(raw_sig) > MAX_ENVELOPE_BYTES:
            errors.append(f"{label}: META-INF/BILP_SIG.json exceeds 16 KiB budget")
        else:
            try:
                sig_doc = json.loads(raw_sig.decode("utf-8"))
                if not isinstance(sig_doc, dict):
                    raise ValueError("must be JSON object")
                if sig_doc.get("schemaVersion") != 1:
                    errors.append(f"{label}: BILP_SIG.json schemaVersion must be 1")
                if not isinstance(sig_doc.get("keyId"), str) or not sig_doc["keyId"].strip():
                    errors.append(f"{label}: BILP_SIG.json requires non-blank keyId")
                if sig_doc.get("algorithm") not in VALID_ALGORITHMS:
                    errors.append(f"{label}: BILP_SIG.json unsupported algorithm {sig_doc.get('algorithm')!r}")
                psha = sig_doc.get("payloadSha256")
                if not isinstance(psha, str) or psha.lower() != signable:
                    errors.append(f"{label}: BILP_SIG.json payloadSha256 mismatch (expected {signable}, got {psha!r})")
                sig_b64 = sig_doc.get("signature")
                if not isinstance(sig_b64, str) or not sig_b64.strip():
                    errors.append(f"{label}: BILP_SIG.json requires non-blank Base64 signature")
                else:
                    base64.b64decode(sig_b64, validate=True)
                sig_pub_sha = sig_doc.get("publicKeySha256")
                if sig_pub_sha is not None:
                    if not isinstance(sig_pub_sha, str) or not HEX64_RE.fullmatch(sig_pub_sha):
                        errors.append(f"{label}: BILP_SIG.json publicKeySha256 must be 64-hex")
                    elif signer_pub_sha is not None and sig_pub_sha.lower() != signer_pub_sha:
                        errors.append(f"{label}: BILP_SIG.json publicKeySha256 != BILP_SIGNER.json publicKeySha256")
                if isinstance(manifest.get("publicKeySha256"), str):
                    target_pub = signer_pub_sha or (sig_pub_sha.lower() if isinstance(sig_pub_sha, str) else None)
                    if target_pub and manifest["publicKeySha256"].lower() != target_pub:
                        errors.append(f"{label}: manifest.publicKeySha256 does not match signer publicKeySha256")
            except Exception as exc:
                errors.append(f"{label}: invalid META-INF/BILP_SIG.json: {exc}")

    return errors, info


def _validate_payload_index(entries: dict[str, bytes], perms: set[str], label: str, errors: list[str]) -> None:
    raw = entries["payload-index.json"]
    if len(raw) > MAX_JSON_ENTRY_BYTES:
        errors.append(f"{label}: payload-index.json exceeds 2 MiB budget")
        return
    try:
        doc = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        errors.append(f"{label}: invalid payload-index.json JSON: {exc}")
        return
    if not isinstance(doc, dict) or doc.get("formatVersion") != 2 or not isinstance(doc.get("entries"), list):
        errors.append(f"{label}: payload-index.json must have formatVersion=2 and entries[]")
        return
    idx_entries = doc["entries"]
    if len(idx_entries) > MAX_V2_ENTRIES:
        errors.append(f"{label}: payload-index.json exceeds {MAX_V2_ENTRIES} entries")

    actual_payload_paths = {name for name in entries if name.startswith("payloads/")}
    indexed_paths: set[str] = set()
    cap_totals: dict[str, int] = {}

    for i, item in enumerate(idx_entries):
        if not isinstance(item, dict):
            errors.append(f"{label}: payload-index.json entries[{i}] must be object")
            continue
        path = item.get("path")
        cap_id = item.get("capabilityId")
        abi = item.get("abi")
        kind = item.get("kind")
        size = item.get("size")
        sha = item.get("sha256")

        if not isinstance(cap_id, str) or not CAP_ID_RE.fullmatch(cap_id):
            errors.append(f"{label}: payload-index.json entries[{i}].capabilityId invalid: {cap_id!r}")
            continue
        if not isinstance(path, str) or not path.startswith(f"payloads/{cap_id}/"):
            errors.append(f"{label}: payload-index.json entries[{i}].path {path!r} must start with payloads/{cap_id}/")
            continue
        if path in indexed_paths:
            errors.append(f"{label}: payload-index.json duplicate path {path!r}")
        indexed_paths.add(path)

        if abi is not None and abi not in VALID_ABIS:
            errors.append(f"{label}: payload-index.json entries[{i}].abi invalid: {abi!r}")
        if kind not in VALID_PAYLOAD_KINDS:
            errors.append(f"{label}: payload-index.json entries[{i}].kind invalid: {kind!r}")
        if not _is_int(size) or size < 1:
            errors.append(f"{label}: payload-index.json entries[{i}].size must be positive int")
        if not isinstance(sha, str) or not HEX64_RE.fullmatch(sha):
            errors.append(f"{label}: payload-index.json entries[{i}].sha256 must be 64-hex")

        parts = path.split("/")
        if kind == "NATIVE_LIB":
            if abi not in VALID_ABIS or len(parts) != 4 or parts[2] != abi or not parts[3].endswith(".so"):
                errors.append(f"{label}: NATIVE_LIB entry {path!r} must be payloads/<cap>/<abi>/<name>.so")
            if "L3_NATIVE_OR_PRIVILEGED" not in perms:
                errors.append(f"{label}: NATIVE_LIB entry {path!r} requires L3_NATIVE_OR_PRIVILEGED")
        elif kind in {"MODEL_ASSET", "RESOURCE"}:
            expected_seg = abi if abi is not None else "common"
            if len(parts) < 4 or parts[2] != expected_seg:
                errors.append(f"{label}: {kind} entry {path!r} must live under payloads/{cap_id}/{expected_seg}/")
            if _is_int(size) and size > MAX_MODEL_ENTRY_BYTES:
                errors.append(f"{label}: {kind} entry {path!r} exceeds 64 MiB budget")
        elif kind == "DEX":
            if not path.endswith(".dex"):
                errors.append(f"{label}: DEX entry {path!r} must end with .dex")
            if abi is not None and (len(parts) < 4 or parts[2] != abi):
                errors.append(f"{label}: ABI-scoped DEX entry {path!r} must live under payloads/{cap_id}/{abi}/")

        if path not in entries:
            errors.append(f"{label}: payload-index.json references missing entry {path!r}")
        else:
            data = entries[path]
            if _is_int(size) and len(data) != size:
                errors.append(f"{label}: payload-index.json size mismatch for {path!r} ({len(data)} != {size})")
            if isinstance(sha, str) and hashlib.sha256(data).hexdigest() != sha.lower():
                errors.append(f"{label}: payload-index.json sha256 mismatch for {path!r}")
            cap_totals[cap_id] = cap_totals.get(cap_id, 0) + len(data)

    missing = sorted(actual_payload_paths - indexed_paths)
    if missing:
        errors.append(f"{label}: unindexed payloads/ entries: {missing}")

    for cap_id, total in cap_totals.items():
        if total > MAX_CAPABILITY_TOTAL_BYTES:
            errors.append(f"{label}: capability {cap_id!r} payload total {total} B exceeds 96 MiB budget")


def validate_bilgroup_bytes(raw_bytes: bytes, label: str) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    info: dict[str, Any] = {"format": "bilgroup"}

    if len(raw_bytes) > MAX_GROUP_ARCHIVE_BYTES:
        errors.append(f"{label}: .bilgroup archive exceeds 514 MiB budget")

    entries = _read_zip_entries(raw_bytes, label, errors)
    if entries is None:
        return errors, info

    if "bilgroup-manifest.json" not in entries:
        errors.append(f"{label}: missing bilgroup-manifest.json")
        return errors, info

    try:
        doc = json.loads(entries["bilgroup-manifest.json"].decode("utf-8"))
    except Exception as exc:
        errors.append(f"{label}: invalid bilgroup-manifest.json JSON: {exc}")
        return errors, info

    if not isinstance(doc, dict):
        errors.append(f"{label}: bilgroup-manifest.json root must be object")
        return errors, info

    allowed_top = {"schemaVersion", "groupName", "plugins"}
    extra_top = set(doc.keys()) - allowed_top
    if extra_top:
        errors.append(f"{label}: bilgroup-manifest.json unexpected top-level keys: {sorted(extra_top)}")
    if doc.get("schemaVersion") != 1:
        errors.append(f"{label}: bilgroup-manifest.json schemaVersion must be 1")
    gname = doc.get("groupName")
    if not isinstance(gname, str) or not gname.strip() or len(gname.strip()) > 80 or _has_control_chars(gname):
        errors.append(f"{label}: bilgroup-manifest.json groupName must be 1..80 non-control chars")
    plugins = doc.get("plugins")
    if not isinstance(plugins, list) or not (1 <= len(plugins) <= MAX_GROUP_MEMBERS):
        errors.append(f"{label}: bilgroup-manifest.json plugins must have 1..{MAX_GROUP_MEMBERS} entries")
        return errors, info

    info["groupName"] = gname
    info["memberCount"] = len(plugins)

    expected_pkg_paths: set[str] = set()
    seen_ids: set[str] = set()
    total_member_bytes = 0
    allowed_member = {"pluginId", "versionCode", "sizeBytes", "packageSha256"}

    for idx, spec in enumerate(plugins):
        if not isinstance(spec, dict):
            errors.append(f"{label}: plugins[{idx}] must be object")
            continue
        extra_m = set(spec.keys()) - allowed_member
        if extra_m:
            errors.append(f"{label}: plugins[{idx}] unexpected keys: {sorted(extra_m)}")
        pid = spec.get("pluginId")
        vc = spec.get("versionCode")
        sz = spec.get("sizeBytes")
        sha = spec.get("packageSha256")
        if not isinstance(pid, str) or not ID_RE.fullmatch(pid) or ".." in pid:
            errors.append(f"{label}: plugins[{idx}].pluginId invalid: {pid!r}")
            continue
        if pid in seen_ids:
            errors.append(f"{label}: duplicate pluginId {pid!r} in bilgroup-manifest.json")
        seen_ids.add(pid)
        if not _is_int(vc) or vc < 1 or vc > 2_147_483_647:
            errors.append(f"{label}: plugins[{idx}].versionCode invalid: {vc!r}")
        if not _is_int(sz) or not (1 <= sz <= MAX_V2_BYTES):
            errors.append(f"{label}: plugins[{idx}].sizeBytes invalid: {sz!r}")
        if not isinstance(sha, str) or not LOWER_HEX64_RE.fullmatch(sha):
            errors.append(f"{label}: plugins[{idx}].packageSha256 must be lowercase 64-hex")

        pkg_path = f"packages/{pid}.bilp"
        expected_pkg_paths.add(pkg_path)
        if pkg_path not in entries:
            errors.append(f"{label}: missing member archive {pkg_path!r}")
            continue
        member_bytes = entries[pkg_path]
        total_member_bytes += len(member_bytes)
        if _is_int(sz) and len(member_bytes) != sz:
            errors.append(f"{label}: {pkg_path} size mismatch ({len(member_bytes)} != {sz})")
        actual_sha = hashlib.sha256(member_bytes).hexdigest()
        if isinstance(sha, str) and actual_sha != sha:
            errors.append(f"{label}: {pkg_path} packageSha256 mismatch ({actual_sha} != {sha})")
        m_errors, m_info = validate_bilp_bytes(member_bytes, f"{label}!{pkg_path}")
        errors.extend(m_errors)
        if m_info.get("pluginId") and m_info["pluginId"] != pid:
            errors.append(f"{label}: {pkg_path} manifest.id {m_info['pluginId']!r} != {pid!r}")

    if total_member_bytes > MAX_GROUP_TOTAL_MEMBER_BYTES:
        errors.append(f"{label}: combined member .bilp size {total_member_bytes} B exceeds 512 MiB budget")

    unexpected_entries = sorted(set(entries.keys()) - {"bilgroup-manifest.json"} - expected_pkg_paths)
    if unexpected_entries:
        errors.append(f"{label}: unexpected archive entries outside manifest: {unexpected_entries}")

    return errors, info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Bilibili Innocent Lab .bilp and .bilgroup archives offline."
    )
    parser.add_argument("archive", type=Path, help="Path to .bilp or .bilgroup file")
    parser.add_argument(
        "--print-signable-digest",
        action="store_true",
        help="Print canonical signableDigest for a .bilp archive (useful when generating META-INF/BILP_SIG.json)",
    )
    args = parser.parse_args(argv)

    if not args.archive.is_file():
        print(f"ERROR: file not found: {args.archive}", file=sys.stderr)
        return 2

    raw = args.archive.read_bytes()
    if args.print_signable_digest:
        errs: list[str] = []
        entries = _read_zip_entries(raw, args.archive.name, errs)
        if entries is None or errs:
            for e in errs:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(compute_signable_digest(entries))
        return 0

    is_group = args.archive.suffix.lower() == ".bilgroup"
    if is_group:
        errors, info = validate_bilgroup_bytes(raw, args.archive.name)
    else:
        errors, info = validate_bilp_bytes(raw, args.archive.name)

    if errors:
        print(f"FAILED: {args.archive.name} ({len(errors)} issue(s))", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"OK: {args.archive.name} {json.dumps(info, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
