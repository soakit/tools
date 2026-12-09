from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import teleapi_credentials as credentials


class TeleapiCredentialTests(unittest.TestCase):
    def test_muse_key_prefers_process_environment(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {"MUSE2API_KEY": "environment-key"},
            clear=True,
        ), mock.patch.object(credentials, "load_dpapi_secret") as load:
            self.assertEqual(
                credentials.load_muse2api_key(Path("unused")),
                "environment-key",
            )
        load.assert_not_called()

    def test_muse_key_falls_back_to_dpapi_metadata(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {},
            clear=True,
        ), mock.patch.object(
            credentials,
            "load_dpapi_secret",
            return_value="dpapi-key",
        ) as load:
            self.assertEqual(
                credentials.load_muse2api_key(Path("bundle")),
                "dpapi-key",
            )
        load.assert_called_once_with(Path("bundle"), "muse2api_key")

    def test_new_api_muse_key_prefers_its_own_environment_variable(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {
                "MUSE2API_KEY": "legacy-key",
                "NEW_API_MUSE_KEY": "new-channel-key",
            },
            clear=True,
        ), mock.patch.object(credentials, "load_dpapi_secret") as load:
            self.assertEqual(
                credentials.load_new_api_muse_key(Path("unused")),
                "new-channel-key",
            )
        load.assert_not_called()

    def test_new_api_muse_key_uses_its_own_dpapi_entry(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {},
            clear=True,
        ), mock.patch.object(
            credentials,
            "load_dpapi_secret",
            return_value="new-channel-dpapi-key",
        ) as load:
            self.assertEqual(
                credentials.load_new_api_muse_key(Path("bundle")),
                "new-channel-dpapi-key",
            )
        load.assert_called_once_with(Path("bundle"), "new_api_muse_key")

    def test_ainc_image_key_prefers_its_own_environment_variable(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {
                "NEW_API_MUSE_KEY": "video-key",
                "AINC_IMAGE_KEY": "image-key",
            },
            clear=True,
        ), mock.patch.object(credentials, "load_dpapi_secret") as load:
            self.assertEqual(
                credentials.load_ainc_image_key(Path("unused")),
                "image-key",
            )
        load.assert_not_called()

    def test_ainc_image_key_uses_its_own_dpapi_entry(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {},
            clear=True,
        ), mock.patch.object(
            credentials,
            "load_dpapi_secret",
            return_value="ainc-dpapi-key",
        ) as load:
            self.assertEqual(
                credentials.load_ainc_image_key(Path("bundle")),
                "ainc-dpapi-key",
            )
        load.assert_called_once_with(Path("bundle"), "ainc_image_key")

    def test_lyzm_image_key_prefers_its_own_environment_variable(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {
                "NEW_API_MUSE_KEY": "muse-channel-key",
                "LYZM_IMAGE_KEY": "lyzm-channel-key",
            },
            clear=True,
        ), mock.patch.object(credentials, "load_dpapi_secret") as load:
            self.assertEqual(
                credentials.load_lyzm_image_key(Path("unused")),
                "lyzm-channel-key",
            )
        load.assert_not_called()

    def test_lyzm_image_key_uses_its_own_dpapi_entry(self) -> None:
        with mock.patch.dict(
            credentials.os.environ,
            {},
            clear=True,
        ), mock.patch.object(
            credentials,
            "load_dpapi_secret",
            return_value="lyzm-dpapi-key",
        ) as load:
            self.assertEqual(
                credentials.load_lyzm_image_key(Path("bundle")),
                "lyzm-dpapi-key",
            )
        load.assert_called_once_with(Path("bundle"), "lyzm_image_key")

    def test_dpapi_file_is_decoded_as_utf16le_and_rejects_path_escape(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "metadata.json").write_text(
                json.dumps(
                    {
                        "draw_file": "draw.dpapi",
                        "video_file": "video.dpapi",
                    }
                ),
                encoding="utf-8",
            )
            (root / "draw.dpapi").write_text("4142", encoding="ascii")
            with mock.patch.object(
                credentials.win32crypt,
                "CryptUnprotectData",
                return_value=("", "not-a-real-secret".encode("utf-16le")),
            ):
                self.assertEqual(
                    credentials.load_dpapi_secret(root, "draw_file"),
                    "not-a-real-secret",
                )

            metadata = json.loads((root / "metadata.json").read_text())
            metadata["draw_file"] = "../outside.dpapi"
            (root / "metadata.json").write_text(
                json.dumps(metadata),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                credentials.CredentialError,
                "outside credential bundle",
            ):
                credentials.load_dpapi_secret(root, "draw_file")

    def test_dpapi_errors_never_include_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "metadata.json").write_text(
                json.dumps({"draw_file": "draw.dpapi"}),
                encoding="utf-8",
            )
            (root / "draw.dpapi").write_text("4142", encoding="ascii")
            with mock.patch.object(
                credentials.win32crypt,
                "CryptUnprotectData",
                side_effect=RuntimeError("must-not-leak"),
            ):
                with self.assertRaises(credentials.CredentialError) as raised:
                    credentials.load_dpapi_secret(root, "draw_file")
            self.assertNotIn("must-not-leak", str(raised.exception))
