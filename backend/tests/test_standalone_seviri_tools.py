from __future__ import annotations

import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

TOOLS_ROOT = Path(__file__).resolve().parents[2] / "standalone_scripts" / "seviri_tools"
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from build_seviri_masks import build_masks  # noqa: E402
from _bootstrap import BACKEND_ENV_PATH, BACKEND_ROOT, load_env_file, bootstrap_backend  # noqa: E402
import download_seviri_natural_colour_day as downloader  # noqa: E402


class StandaloneSeviriToolTests(unittest.TestCase):
    def test_load_env_file_preserves_shell_values_and_strips_quotes(self) -> None:
        with TemporaryDirectory() as temp_name:
            env_path = Path(temp_name) / ".env"
            env_path.write_text(
                "\n".join(
                    [
                        "HELIOS_DATA_STORE_BASE_URL=https://from-file.example/search",
                        "EXTRA_QUOTED_VALUE=\"quoted text\"",
                    ]
                ),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"HELIOS_DATA_STORE_BASE_URL": "https://from-shell.example/search"}, clear=False):
                load_env_file(env_path)

                self.assertEqual(os.environ["HELIOS_DATA_STORE_BASE_URL"], "https://from-shell.example/search")
                self.assertEqual(os.environ["EXTRA_QUOTED_VALUE"], "quoted text")

    def test_bootstrap_finds_backend_env_from_script_directory(self) -> None:
        current_cwd = Path.cwd()
        try:
            os.chdir(TOOLS_ROOT)
            with patch.dict(os.environ, {}, clear=True):
                bootstrap_backend()

                self.assertEqual(BACKEND_ENV_PATH, BACKEND_ROOT / ".env")
                self.assertIn(str(BACKEND_ROOT), sys.path)
                self.assertEqual(os.environ["ARTIFACT_ROOT"], str(BACKEND_ROOT / ".artifacts"))
        finally:
            os.chdir(current_cwd)

    def test_downloader_missing_live_config_raises_clear_error(self) -> None:
        class MissingSettings:
            helios_eumetsat_consumer_key = None
            helios_eumetsat_consumer_secret = None
            helios_eumetsat_token_url = None
            helios_data_store_base_url = None

        original_settings = downloader.settings
        downloader.settings = MissingSettings()
        try:
            with self.assertRaises(SystemExit) as raised:
                downloader.require_live_downloader_config()
        finally:
            downloader.settings = original_settings

        message = str(raised.exception)
        self.assertIn("Missing EUMETSAT downloader configuration", message)
        self.assertIn("HELIOS_DATA_STORE_BASE_URL", message)
        self.assertIn(str(BACKEND_ENV_PATH), message)

    def test_write_rendered_archive_creates_manifest_and_frame_entry(self) -> None:
        with TemporaryDirectory() as temp_name:
            temp_root = Path(temp_name)
            output_path = temp_root / "frames.zip"
            frame_payload = b"\x89PNG\r\n\x1a\nfake"

            downloader.write_rendered_archive(
                output_path,
                [
                    {
                        "product_id": "MSG-test",
                        "timestamp": "2026-04-01T12:00:00+00:00",
                        "source_collection": "dummy",
                        "filename": "natural_colour/frame.png",
                        "content": frame_payload,
                        "size_bytes": len(frame_payload),
                    }
                ],
                {"script": "test"},
            )

            with zipfile.ZipFile(output_path) as archive:
                self.assertIn("natural_colour/frame.png", archive.namelist())
                manifest = json.loads(archive.read("manifest.json"))

        self.assertEqual(manifest["frames"][0]["product_id"], "MSG-test")
        self.assertNotIn("content", manifest["frames"][0])

    def test_build_masks_missing_input_fails_clearly(self) -> None:
        with TemporaryDirectory() as temp_name:
            temp_root = Path(temp_name)

            with self.assertRaises(RuntimeError) as raised:
                build_masks(temp_root / "missing.png", temp_root / "masks.zip")

        self.assertIn("Input path does not exist", str(raised.exception))

    def test_build_masks_unsupported_empty_zip_fails_clearly(self) -> None:
        with TemporaryDirectory() as temp_name:
            temp_root = Path(temp_name)
            input_zip = temp_root / "unsupported.zip"
            with zipfile.ZipFile(input_zip, "w") as archive:
                archive.writestr("notes.txt", "not a SEVIRI input")

            with self.assertRaises(RuntimeError) as raised:
                build_masks(input_zip, temp_root / "masks.zip")

        self.assertIn("No supported SEVIRI inputs found", str(raised.exception))

    def test_build_masks_rejects_zip_path_traversal(self) -> None:
        with TemporaryDirectory() as temp_name:
            temp_root = Path(temp_name)
            input_zip = temp_root / "unsafe.zip"
            with zipfile.ZipFile(input_zip, "w") as archive:
                archive.writestr("../escape.png", b"unsafe")

            with self.assertRaises(RuntimeError) as raised:
                build_masks(input_zip, temp_root / "masks.zip")

        self.assertIn("Unsafe zip entry rejected", str(raised.exception))

    def test_build_masks_from_image_fallback_writes_outputs_and_manifest(self) -> None:
        with TemporaryDirectory() as temp_name:
            temp_root = Path(temp_name)
            input_path = temp_root / "natural.png"
            output_path = temp_root / "masks.zip"
            Image.new("RGB", (24, 16), (120, 170, 220)).save(input_path)

            build_masks(
                input_path,
                output_path,
                latitude=52.52,
                longitude=13.405,
            )

            with zipfile.ZipFile(output_path) as archive:
                names = archive.namelist()
                self.assertTrue(any(name.startswith("cloud_mask/") and name.endswith(".png") for name in names))
                self.assertTrue(any(name.startswith("cloud_top/") and name.endswith(".png") for name in names))
                manifest = json.loads(archive.read("manifest.json"))

        self.assertEqual(manifest["selected_coordinate"]["latitude"], 52.52)
        self.assertEqual(manifest["frames"][0]["confidence"], "lower_confidence_image_fallback")


if __name__ == "__main__":
    unittest.main()
