#!/usr/bin/env python3
"""Unit tests for skills/bilab-plugin-dev/scripts/check_bilp.py."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import unittest
import zipfile

import check_bilp


def _build_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _make_valid_elf64_arm64(page_align: int = 16384, with_textrel: bool = False) -> bytes:
    # Minimal valid ELF64 header (64B) + 2 program headers (112B) + optional PT_DYNAMIC (32B)
    phoff = 64
    phentsize = 56
    phnum = 2 if with_textrel else 1
    e_ident = bytearray(16)
    e_ident[:4] = b"\x7fELF"
    e_ident[4] = 2  # ELFCLASS64
    e_ident[5] = 1  # ELFDATA2LSB
    e_ident[6] = 1  # EV_CURRENT
    hdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        bytes(e_ident),
        3,  # ET_DYN
        183,  # EM_AARCH64
        1,
        0,
        phoff,
        0,
        0,
        64,
        phentsize,
        phnum,
        0,
        0,
        0,
    )
    ph_load = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 256, 256, page_align)
    if with_textrel:
        dyn_off = 64 + 56 * 2
        ph_dyn = struct.pack("<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, 32, 32, 8)
        dyn_data = struct.pack("<qQqQ", 22, 0, 0, 0)  # DT_TEXTREL, DT_NULL
        return hdr + ph_load + ph_dyn + dyn_data + b"\x00" * 64
    return hdr + ph_load + b"\x00" * 128


def _make_signed_v2_bilp(
    plugin_id: str = "io.example.custom.demo",
    dex_bytes: bytes = b"dex\n039\x00dummy-plugin-code",
    so_bytes: bytes | None = None,
    settings_schema: dict | None = None,
    corrupt_digest: bool = False,
) -> bytes:
    pub_der = b"\x30\x2a\x30\x05\x06\x03\x2b\x65\x70\x03\x21\x00" + bytes(range(32))
    pub_sha = hashlib.sha256(pub_der).hexdigest()
    perms = ["L1_CONTENT_FILTER"]
    files: dict[str, bytes] = {}
    if so_bytes is not None:
        perms.append("L3_NATIVE_OR_PRIVILEGED")
        so_path = "payloads/native-core/arm64-v8a/libdemo.so"
        files[so_path] = so_bytes
        files["payload-index.json"] = json.dumps(
            {
                "formatVersion": 2,
                "entries": [
                    {
                        "path": so_path,
                        "capabilityId": "native-core",
                        "abi": "arm64-v8a",
                        "kind": "NATIVE_LIB",
                        "size": len(so_bytes),
                        "sha256": hashlib.sha256(so_bytes).hexdigest(),
                    }
                ],
            }
        ).encode("utf-8")

    manifest = {
        "id": plugin_id,
        "versionCode": 1,
        "versionName": "1.0.0",
        "displayName": "Custom Demo Plugin",
        "tier": "SIGNED_CODE",
        "minApiLevel": 2,
        "maxApiLevel": 2,
        "permissions": perms,
        "capabilities": [
            {"localId": "demo-filter", "displayName": "Demo Filter", "permission": "L1_CONTENT_FILTER"}
        ],
        "entryClass": "io.example.custom.demo.DemoPlugin",
        "targetProcesses": ["MAIN"],
    }
    files["manifest.json"] = json.dumps(manifest).encode("utf-8")
    files["classes.dex"] = dex_bytes
    if settings_schema is not None:
        files["settings_schema.json"] = json.dumps(settings_schema).encode("utf-8")
    files["META-INF/BILP_SIGNER.json"] = json.dumps(
        {
            "keyId": "example-ed25519-v1",
            "algorithm": "Ed25519",
            "publicKeyBase64": base64.b64encode(pub_der).decode("ascii"),
            "publicKeySha256": pub_sha,
        }
    ).encode("utf-8")

    digest = check_bilp.compute_signable_digest(files)
    if corrupt_digest:
        digest = "0" * 64
    files["META-INF/BILP_SIG.json"] = json.dumps(
        {
            "schemaVersion": 1,
            "keyId": "example-ed25519-v1",
            "algorithm": "Ed25519",
            "payloadSha256": digest,
            "signature": base64.b64encode(b"fakesig" * 9).decode("ascii"),
            "publicKeySha256": pub_sha,
        }
    ).encode("utf-8")
    return _build_zip(files)


class CheckBilpTest(unittest.TestCase):
    def test_valid_declarative_bundle_passes(self) -> None:
        bilp = _build_zip(
            {
                "manifest.json": json.dumps(
                    {
                        "id": "io.example.rules.clean",
                        "versionCode": 1,
                        "versionName": "1.0.0",
                        "displayName": "Clean Rules",
                        "tier": "DECLARATIVE_BUNDLE",
                        "permissions": ["L0_DATA_ONLY"],
                    }
                ).encode("utf-8"),
                "settings_schema.json": json.dumps(
                    {
                        "pluginId": "io.example.rules.clean",
                        "schemaVersion": 1,
                        "fields": [
                            {
                                "key": "plg.io.example.rules.clean.enabled",
                                "title": "Enable",
                                "type": "bool",
                                "defaultValue": True,
                            }
                        ],
                    }
                ).encode("utf-8"),
            }
        )
        errors, info = check_bilp.validate_bilp_bytes(bilp, "rules.bilp")
        self.assertEqual(errors, [])
        self.assertEqual(info["tier"], "DECLARATIVE_BUNDLE")

    def test_valid_signed_v2_with_16kb_elf_passes(self) -> None:
        bilp = _make_signed_v2_bilp(so_bytes=_make_valid_elf64_arm64(16384))
        errors, info = check_bilp.validate_bilp_bytes(bilp, "demo.bilp")
        self.assertEqual(errors, [])
        self.assertEqual(info["layout"], "v2")

    def test_rejects_reserved_namespace_for_external_signer(self) -> None:
        bilp = _make_signed_v2_bilp(plugin_id="com.bilab.spoof.plugin")
        errors, _ = check_bilp.validate_bilp_bytes(bilp, "spoof.bilp")
        self.assertTrue(any("reserved namespace" in e for e in errors), errors)

    def test_rejects_bundled_plugin_api_dex(self) -> None:
        bilp = _make_signed_v2_bilp(dex_bytes=b"dex\n039\x00Lcom/bilab/plugin/api/spi/BilPlugin;")
        errors, _ = check_bilp.validate_bilp_bytes(bilp, "leak.bilp")
        self.assertTrue(any("com/bilab/plugin/api/" in e for e in errors), errors)

    def test_rejects_bad_signable_digest(self) -> None:
        bilp = _make_signed_v2_bilp(corrupt_digest=True)
        errors, _ = check_bilp.validate_bilp_bytes(bilp, "badsig.bilp")
        self.assertTrue(any("payloadSha256 mismatch" in e for e in errors), errors)

    def test_rejects_bad_settings_keyspace(self) -> None:
        bilp = _make_signed_v2_bilp(
            settings_schema={
                "pluginId": "io.example.custom.demo",
                "schemaVersion": 1,
                "fields": [{"key": "wrong.prefix.opt", "title": "Bad", "type": "bool", "defaultValue": False}],
            }
        )
        errors, _ = check_bilp.validate_bilp_bytes(bilp, "badsettings.bilp")
        self.assertTrue(any("must start with 'plg.io.example.custom.demo.'" in e for e in errors), errors)

    def test_rejects_unaligned_or_textrel_arm64_elf(self) -> None:
        bilp_4k = _make_signed_v2_bilp(so_bytes=_make_valid_elf64_arm64(4096))
        errors_4k, _ = check_bilp.validate_bilp_bytes(bilp_4k, "align4k.bilp")
        self.assertTrue(any("multiple of 16384" in e for e in errors_4k), errors_4k)

        bilp_tr = _make_signed_v2_bilp(so_bytes=_make_valid_elf64_arm64(16384, with_textrel=True))
        errors_tr, _ = check_bilp.validate_bilp_bytes(bilp_tr, "textrel.bilp")
        self.assertTrue(any("TEXTREL" in e for e in errors_tr), errors_tr)

    def test_valid_and_invalid_bilgroup(self) -> None:
        member = _make_signed_v2_bilp()
        sha = hashlib.sha256(member).hexdigest()
        group = _build_zip(
            {
                "bilgroup-manifest.json": json.dumps(
                    {
                        "schemaVersion": 1,
                        "groupName": "My Custom Group",
                        "plugins": [
                            {
                                "pluginId": "io.example.custom.demo",
                                "versionCode": 1,
                                "sizeBytes": len(member),
                                "packageSha256": sha,
                            }
                        ],
                    }
                ).encode("utf-8"),
                "packages/io.example.custom.demo.bilp": member,
            }
        )
        errors, info = check_bilp.validate_bilgroup_bytes(group, "custom.bilgroup")
        self.assertEqual(errors, [])
        self.assertEqual(info["memberCount"], 1)

        bad_group = _build_zip(
            {
                "bilgroup-manifest.json": json.dumps(
                    {
                        "schemaVersion": 1,
                        "groupName": "Bad Group",
                        "extraField": True,
                        "plugins": [
                            {
                                "pluginId": "io.example.custom.demo",
                                "versionCode": 1,
                                "sizeBytes": len(member),
                                "packageSha256": sha,
                            }
                        ],
                    }
                ).encode("utf-8"),
                "packages/io.example.custom.demo.bilp": member,
            }
        )
        bad_errors, _ = check_bilp.validate_bilgroup_bytes(bad_group, "bad.bilgroup")
        self.assertTrue(any("unexpected top-level keys" in e for e in bad_errors), bad_errors)


if __name__ == "__main__":
    unittest.main()
