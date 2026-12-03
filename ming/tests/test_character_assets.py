from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from scripts import character_assets as module


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CHARACTER_BIBLE = REPOSITORY_ROOT / "character_refs" / "_character_bible.json"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text_sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def write_head(path: Path, color: tuple[int, int, int] = (20, 30, 40)) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (1312, 736), (*color, 255)).save(path)
    return file_sha256(path)


def write_identity_manifest(root: Path) -> Path:
    roles = []
    for index, role_id in enumerate(module.ASSET_ROLE_IDS):
        head = root / "identity" / "canonical_heads" / f"{role_id}.png"
        digest = write_head(head, (index * 10, index * 10 + 1, index * 10 + 2))
        roles.append(
            {
                "role_id": role_id,
                "stage_id": "prime",
                "canonical_head": f"canonical_heads/{role_id}.png",
                "canonical_head_sha256": digest,
            }
        )
    identity = root / "identity" / "identity_manifest.json"
    identity.write_text(json.dumps({"roles": roles}), encoding="utf-8")
    return identity


def manual_cache_key(spec: module.CharacterAssetSpec) -> str:
    identity = {
        "canonical_head_sha256": spec.canonical_head_sha256,
        "prompt_sha256": text_sha256(spec.prompt),
        "negative_prompt_sha256": text_sha256(spec.negative_prompt),
        "model": spec.model,
        "endpoint": spec.endpoint,
        "requested_size": spec.requested_size,
        "normalization_version": spec.normalization_version,
        "matte_version": spec.matte_version,
        "user_agent": spec.user_agent,
    }
    encoded = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def write_asset_files(
    root: Path,
    role_id: str,
    index: int,
) -> tuple[Path, Path, Path, Path]:
    identity_head = root / "identity" / "canonical_heads" / f"{role_id}.png"
    if not identity_head.is_file():
        write_head(identity_head, (index, index + 1, index + 2))
    objects = root / "character_assets" / "objects"
    objects.mkdir(parents=True, exist_ok=True)
    raw = objects / f"{role_id}.raw.png"
    matte = objects / f"{role_id}.matte.png"
    cutout = objects / f"{role_id}.cutout.png"
    Image.new(
        "RGB",
        module.ASSET_OUTPUT_SIZE,
        (40 + index, 70 + index, 100 + index),
    ).save(raw)
    Image.new("L", module.ASSET_OUTPUT_SIZE, 255).save(matte)
    Image.new(
        "RGBA",
        module.ASSET_OUTPUT_SIZE,
        (40 + index, 70 + index, 100 + index, 255),
    ).save(cutout)
    return identity_head, raw, matte, cutout


def make_asset_entry(root: Path, role_id: str, index: int) -> dict[str, Any]:
    identity_head, raw, matte, cutout = write_asset_files(root, role_id, index)
    prompt = (
        f"{role_id} single character asset, "
        f"stage {module.ASSET_STAGE_IDS[role_id]}"
    )
    negative_prompt = module.ASSET_NEGATIVE_PROMPT
    canonical_head_sha256 = file_sha256(identity_head)
    raw_sha256 = file_sha256(raw)
    matte_sha256 = file_sha256(matte)
    cutout_sha256 = file_sha256(cutout)
    spec = module.CharacterAssetSpec(
        role_id=role_id,
        stage_id=module.ASSET_STAGE_IDS[role_id],
        canonical_head=identity_head,
        canonical_head_sha256=canonical_head_sha256,
        prompt=prompt,
        negative_prompt=negative_prompt,
        model=module.ASSET_MODEL,
        endpoint=module.ASSET_ENDPOINT,
        requested_size=module.ASSET_REQUEST_SIZE,
        normalization_version=module.NORMALIZATION_VERSION,
        matte_version=module.MATTE_VERSION,
        user_agent=module.IMAGE_USER_AGENT,
        reference_count=1,
    )
    cache_key = manual_cache_key(spec)
    qa_report = root / "character_assets" / "qa" / f"{role_id}.json"
    qa_report.parent.mkdir(parents=True, exist_ok=True)
    qa_report.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "role_id": role_id,
                "status": "approved",
                "issues": [],
                "cache_key": cache_key,
                "canonical_head_sha256": canonical_head_sha256,
                "raw_sha256": raw_sha256,
                "matte_sha256": matte_sha256,
                "cutout_sha256": cutout_sha256,
            }
        ),
        encoding="utf-8",
    )
    approved_at = "2026-11-30T20:00:00+08:00"
    operator = "local-reviewer"
    approval_path = root / "character_assets" / "approvals" / f"{role_id}.json"
    approval_path.parent.mkdir(parents=True, exist_ok=True)
    approval = {
        "schema_version": 1,
        "role_id": role_id,
        "cache_key": cache_key,
        "canonical_head_sha256": canonical_head_sha256,
        "raw_sha256": raw_sha256,
        "matte_sha256": matte_sha256,
        "cutout_sha256": cutout_sha256,
        "qa_report_sha256": file_sha256(qa_report),
        "operator": operator,
        "reason": "visual identity and cutout approved",
        "approved_at": approved_at,
    }
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    return {
        "role_id": role_id,
        "stage_id": module.ASSET_STAGE_IDS[role_id],
        "canonical_head": f"../identity/canonical_heads/{role_id}.png",
        "canonical_head_sha256": canonical_head_sha256,
        "reference_count": 1,
        "reference_sha256": canonical_head_sha256,
        "model": module.ASSET_MODEL,
        "endpoint": module.ASSET_ENDPOINT,
        "requested_size": module.ASSET_REQUEST_SIZE,
        "normalization_version": module.NORMALIZATION_VERSION,
        "prompt": prompt,
        "prompt_sha256": text_sha256(prompt),
        "negative_prompt": negative_prompt,
        "negative_prompt_sha256": text_sha256(negative_prompt),
        "user_agent": module.IMAGE_USER_AGENT,
        "user_agent_sha256": text_sha256(module.IMAGE_USER_AGENT),
        "matte_version": module.MATTE_VERSION,
        "cache_key": cache_key,
        "raw": f"objects/{raw.name}",
        "raw_sha256": raw_sha256,
        "matte": f"objects/{matte.name}",
        "matte_sha256": matte_sha256,
        "cutout": f"objects/{cutout.name}",
        "cutout_sha256": cutout_sha256,
        "qa_status": "approved",
        "qa_report": f"qa/{qa_report.name}",
        "qa_report_sha256": file_sha256(qa_report),
        "approved_at": approved_at,
        "approval_operator": operator,
        "approval": f"approvals/{approval_path.name}",
        "approval_sha256": file_sha256(approval_path),
    }


def write_valid_manifest(root: Path) -> tuple[Path, dict[str, Any]]:
    write_identity_manifest(root)
    manifest_path = root / "character_assets" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    value = {
        "schema_version": 1,
        "assets": [
            make_asset_entry(root, role_id, index)
            for index, role_id in enumerate(module.ASSET_ROLE_IDS)
        ],
    }
    manifest_path.write_text(json.dumps(value), encoding="utf-8")
    return manifest_path, value


class CharacterAssetTests(unittest.TestCase):
    def test_specs_cover_exactly_eight_roles_and_one_reference_each(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = write_identity_manifest(root)
            specs = module.build_character_asset_specs(
                identity,
                CHARACTER_BIBLE,
            )

        self.assertEqual(tuple(item.role_id for item in specs), module.ASSET_ROLE_IDS)
        self.assertEqual(
            {item.role_id: item.stage_id for item in specs},
            dict(module.ASSET_STAGE_IDS),
        )
        chou_luan = next(item for item in specs if item.role_id == "chou_luan")
        self.assertEqual(chou_luan.stage_id, "decline")
        self.assertEqual(chou_luan.canonical_head.name, "chou_luan.png")
        self.assertIn("pomp collapsing into fear and paranoia", chou_luan.prompt)
        self.assertTrue(all(item.reference_count == 1 for item in specs))
        self.assertTrue(
            all(item.requested_size == "1920*1080" for item in specs)
        )
        self.assertTrue(
            all(item.user_agent == module.IMAGE_USER_AGENT for item in specs)
        )
        self.assertTrue(all(len(item.prompt) <= 500 for item in specs))
        self.assertTrue(all(len(item.negative_prompt) <= 200 for item in specs))
        self.assertTrue(all("气质：。" not in item.prompt for item in specs))

    def test_identity_manifest_rejects_duplicate_unknown_and_stale_heads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = write_identity_manifest(root)
            original = json.loads(identity.read_text(encoding="utf-8"))

            duplicate = json.loads(json.dumps(original))
            duplicate["roles"][-1]["role_id"] = duplicate["roles"][0]["role_id"]
            identity.write_text(json.dumps(duplicate), encoding="utf-8")
            with self.assertRaisesRegex(module.AssetValidationError, "duplicate"):
                module.build_character_asset_specs(identity, CHARACTER_BIBLE)

            unknown = json.loads(json.dumps(original))
            unknown["roles"][-1]["role_id"] = "unknown_role"
            identity.write_text(json.dumps(unknown), encoding="utf-8")
            with self.assertRaisesRegex(module.AssetValidationError, "unknown"):
                module.build_character_asset_specs(identity, CHARACTER_BIBLE)

            identity.write_text(json.dumps(original), encoding="utf-8")
            head = root / "identity" / "canonical_heads" / "yan_song.png"
            Image.new("RGBA", (1312, 736), (1, 2, 3, 255)).save(head)
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "SHA-256 mismatch",
            ):
                module.build_character_asset_specs(identity, CHARACTER_BIBLE)

    def test_identity_manifest_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = write_identity_manifest(root)
            value = json.loads(identity.read_text(encoding="utf-8"))
            value["roles"][0]["canonical_head"] = "../outside.png"
            identity.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "outside identity directory",
            ):
                module.build_character_asset_specs(identity, CHARACTER_BIBLE)

    def test_cache_key_changes_for_every_bound_input(self) -> None:
        base = module.CharacterAssetSpec(
            role_id="zeng_xian",
            stage_id="prime",
            canonical_head=Path("canonical_heads/zeng_xian.png"),
            canonical_head_sha256="1" * 64,
            prompt="prompt",
            negative_prompt="negative",
            model="xiadeng-image-1",
            endpoint="https://example.test/images/generations",
            requested_size="1920*1080",
            normalization_version=module.NORMALIZATION_VERSION,
            matte_version=module.MATTE_VERSION,
            user_agent=module.IMAGE_USER_AGENT,
            reference_count=1,
        )
        digest = module.asset_cache_key(base)
        self.assertEqual(len(digest), 64)
        changes = {
            "canonical_head_sha256": "2" * 64,
            "prompt": "changed prompt",
            "negative_prompt": "changed negative",
            "model": "changed-model",
            "endpoint": "https://example.test/v2",
            "requested_size": "2048*1080",
            "normalization_version": "changed-normalization",
            "matte_version": "changed-matte",
            "user_agent": "changed-agent",
        }
        for field, value in changes.items():
            with self.subTest(field=field):
                changed = replace(base, **{field: value})
                self.assertNotEqual(digest, module.asset_cache_key(changed))

    def test_incomplete_manifest_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "character_assets" / "manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "assets": [
                            {
                                "role_id": "zeng_xian",
                                "qa_status": "generated",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "exactly 8 assets",
            ):
                module.validate_asset_manifest(manifest)

    def test_valid_manifest_returns_exactly_the_eight_roles(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = write_valid_manifest(Path(directory))
            assets = module.validate_asset_manifest(manifest)
        self.assertEqual(tuple(assets), module.ASSET_ROLE_IDS)

    def test_manifest_loader_tolerates_partial_recovery_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, value = write_valid_manifest(Path(directory))
            value["assets"] = value["assets"][:2]
            manifest.write_text(json.dumps(value), encoding="utf-8")

            assets = module.load_manifest_entries(manifest)

        self.assertEqual(tuple(assets), ("yan_song", "yan_shifan"))
        self.assertEqual(assets["yan_song"], value["assets"][0])

    def test_manifest_loader_rejects_undecodable_or_conflicting_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.json"
            manifest.write_text("{not-json", encoding="utf-8")
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "asset manifest cannot be decoded",
            ):
                module.load_manifest_entries(manifest)

            manifest.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "assets": [
                            {"role_id": "yan_song"},
                            {"role_id": "yan_song"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "duplicate role yan_song",
            ):
                module.load_manifest_entries(manifest)

    def test_manifest_requires_approval_file_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, value = write_valid_manifest(Path(directory))
            value["assets"][0].pop("approval_sha256")
            manifest.write_text(json.dumps(value), encoding="utf-8")

            with self.assertRaisesRegex(
                module.AssetValidationError,
                "asset yan_song has no approval_sha256",
            ):
                module.validate_asset_manifest(manifest)

    def test_manifest_rejects_approval_metadata_changed_after_hash_binding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, value = write_valid_manifest(Path(directory))
            target = value["assets"][0]
            approval_path = manifest.parent / target["approval"]
            approval = json.loads(approval_path.read_text(encoding="utf-8"))
            approval["reason"] = "edited after hash binding"
            approval_path.write_text(json.dumps(approval), encoding="utf-8")

            with self.assertRaisesRegex(
                module.AssetValidationError,
                "approval file SHA-256 mismatch",
            ):
                module.validate_asset_manifest(manifest)

    def test_manifest_paths_cannot_escape_their_allowed_directories(self) -> None:
        cases = (
            (
                "canonical_head",
                "../../escaped/canonical_head.png",
                "outside canonical identity directory",
            ),
            ("raw", "../escaped/raw.png", "outside manifest directory"),
            ("matte", "../escaped/matte.png", "outside manifest directory"),
            ("cutout", "../escaped/cutout.png", "outside manifest directory"),
            ("qa_report", "../escaped/qa.json", "outside manifest directory"),
            ("approval", "../escaped/approval.json", "outside manifest directory"),
        )
        for field, path, message in cases:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                manifest, value = write_valid_manifest(Path(directory))
                value["assets"][0][field] = path
                manifest.write_text(json.dumps(value), encoding="utf-8")

                with self.assertRaisesRegex(module.AssetValidationError, message):
                    module.validate_asset_manifest(manifest)

    def test_manifest_rejects_stale_or_incomplete_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, value = write_valid_manifest(root)
            target = value["assets"][0]

            target["reference_count"] = 2
            manifest.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(module.AssetValidationError, "reference_count"):
                module.validate_asset_manifest(manifest)

            target["reference_count"] = 1
            manifest.write_text(json.dumps(value), encoding="utf-8")
            raw = manifest.parent / target["raw"]
            Image.new("RGB", module.ASSET_OUTPUT_SIZE, (1, 1, 1)).save(raw)
            with self.assertRaisesRegex(module.AssetValidationError, "raw SHA-256"):
                module.validate_asset_manifest(manifest)

            target["raw_sha256"] = file_sha256(raw)
            manifest.write_text(json.dumps(value), encoding="utf-8")
            (manifest.parent / target["cutout"]).unlink()
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "cutout is missing",
            ):
                module.validate_asset_manifest(manifest)

    def test_manifest_rejects_qa_state_and_approval_hash_staleness(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, value = write_valid_manifest(root)
            target = value["assets"][0]

            target["qa_status"] = "qa_rejected"
            manifest.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(module.AssetValidationError, "qa_status"):
                module.validate_asset_manifest(manifest)

            target["qa_status"] = "approved"
            approval_path = manifest.parent / target["approval"]
            approval = json.loads(approval_path.read_text(encoding="utf-8"))
            approval["cutout_sha256"] = "f" * 64
            approval_path.write_text(json.dumps(approval), encoding="utf-8")
            target["approval_sha256"] = file_sha256(approval_path)
            manifest.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "approval cutout SHA-256",
            ):
                module.validate_asset_manifest(manifest)

    def test_manifest_rejects_rejected_qa_report_even_if_manifest_is_approved(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, value = write_valid_manifest(root)
            target = value["assets"][0]
            qa_path = manifest.parent / target["qa_report"]
            report = json.loads(qa_path.read_text(encoding="utf-8"))
            report["status"] = "rejected"
            qa_path.write_text(json.dumps(report), encoding="utf-8")
            target["qa_report_sha256"] = file_sha256(qa_path)
            approval_path = manifest.parent / target["approval"]
            approval = json.loads(approval_path.read_text(encoding="utf-8"))
            approval["qa_report_sha256"] = target["qa_report_sha256"]
            approval_path.write_text(json.dumps(approval), encoding="utf-8")
            manifest.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(
                module.AssetValidationError,
                "QA report status",
            ):
                module.validate_asset_manifest(manifest)

    def test_approval_writes_hash_bound_fields_and_becomes_valid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, value = write_valid_manifest(root)
            target = value["assets"][4]
            approval_path = manifest.parent / target["approval"]
            approval_path.unlink()
            target["qa_status"] = "qa_approved"
            target.pop("approved_at")
            target.pop("approval_operator")
            target.pop("approval")
            target.pop("approval_sha256")
            manifest.write_text(json.dumps(value), encoding="utf-8")

            approval = module.approve_character_asset(
                root,
                "zeng_xian",
                operator="local-reviewer",
                reason="visual identity and cutout approved",
                approved_at="2026-11-30T21:00:00+08:00",
            )

            self.assertEqual(approval["operator"], "local-reviewer")
            self.assertEqual(
                approval["approved_at"],
                "2026-11-30T21:00:00+08:00",
            )
            self.assertEqual(approval["cache_key"], target["cache_key"])
            updated = json.loads(manifest.read_text(encoding="utf-8"))
            updated_target = updated["assets"][4]
            self.assertEqual(updated_target["qa_status"], "approved")
            self.assertEqual(
                updated_target["approval_operator"],
                "local-reviewer",
            )
            self.assertEqual(
                updated_target["approved_at"],
                "2026-11-30T21:00:00+08:00",
            )
            self.assertTrue((manifest.parent / updated_target["approval"]).is_file())
            self.assertEqual(
                updated_target["approval_sha256"],
                file_sha256(approval_path),
            )
            self.assertEqual(
                module.validate_asset_manifest(manifest)["zeng_xian"]["qa_status"],
                "approved",
            )

    def test_approval_cannot_turn_rejected_qa_into_approved_and_writes_nothing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, value = write_valid_manifest(root)
            target = value["assets"][0]
            approval_path = manifest.parent / target["approval"]
            approval_path.unlink()
            target["qa_status"] = "qa_rejected"
            target.pop("approved_at")
            target.pop("approval_operator")
            target.pop("approval")
            target.pop("approval_sha256")
            qa_path = manifest.parent / target["qa_report"]
            report = json.loads(qa_path.read_text(encoding="utf-8"))
            report["status"] = "rejected"
            qa_path.write_text(json.dumps(report), encoding="utf-8")
            target["qa_report_sha256"] = file_sha256(qa_path)
            manifest.write_text(json.dumps(value), encoding="utf-8")
            before = manifest.read_bytes()

            with self.assertRaisesRegex(module.AssetValidationError, "rejected"):
                module.approve_character_asset(
                    root,
                    "yan_song",
                    operator="local-reviewer",
                    reason="must not bypass rejected QA",
                )

            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse(approval_path.exists())

    def test_approval_with_stale_artifact_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, value = write_valid_manifest(root)
            target = value["assets"][0]
            approval_path = manifest.parent / target["approval"]
            approval_path.unlink()
            target["qa_status"] = "qa_approved"
            target.pop("approved_at")
            target.pop("approval_operator")
            target.pop("approval")
            target.pop("approval_sha256")
            manifest.write_text(json.dumps(value), encoding="utf-8")
            Image.new("RGB", module.ASSET_OUTPUT_SIZE, (9, 9, 9)).save(
                manifest.parent / target["raw"]
            )
            before = manifest.read_bytes()

            with self.assertRaisesRegex(module.AssetValidationError, "SHA-256"):
                module.approve_character_asset(
                    root,
                    "yan_song",
                    operator="local-reviewer",
                    reason="stale artifact must not be approved",
                )

            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse(approval_path.exists())

    def test_approval_requires_nonempty_operator_reason_and_aware_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_valid_manifest(root)
            cases = (
                ("", "reason", None, "operator"),
                ("operator", "", None, "reason"),
                (
                    "operator",
                    "reason",
                    "2026-11-30T21:00:00",
                    "timezone",
                ),
            )
            for operator, reason, approved_at, message in cases:
                with self.subTest(message=message):
                    with self.assertRaisesRegex(
                        module.AssetValidationError,
                        message,
                    ):
                        module.approve_character_asset(
                            root,
                            "zeng_xian",
                            operator=operator,
                            reason=reason,
                            approved_at=approved_at,
                        )


if __name__ == "__main__":
    unittest.main()
