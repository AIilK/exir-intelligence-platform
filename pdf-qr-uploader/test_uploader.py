"""Unit tests for uploader.py."""

from __future__ import annotations

import ftplib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from uploader import (
    ServerConfig,
    _normalize_wp_site_url,
    build_public_url,
    generate_qr_png,
    generate_qr_svg,
    sanitize_filename,
    upload_pdf,
)


class TestSanitizeFilename(unittest.TestCase):
    def test_mixed_persian_and_english(self) -> None:
        self.assertEqual(
            sanitize_filename("کارت مصطفی رهنما ZARIN KALA  E.pdf"),
            "zarin-kala-e.pdf",
        )

    def test_pure_persian_falls_back_to_hash(self) -> None:
        result = sanitize_filename("کارت ویزیت.pdf")
        self.assertRegex(result, r"^document-[0-9a-f]{8}\.pdf$")

    def test_normal_english_name(self) -> None:
        self.assertEqual(
            sanitize_filename(r"C:\docs\My Business Card_2026.PDF"),
            "my-business-card-2026.pdf",
        )


class TestBuildPublicUrl(unittest.TestCase):
    def test_with_and_without_trailing_slashes(self) -> None:
        self.assertEqual(
            build_public_url("https://kadusco.com/cards/", "zarin-kala-e.pdf"),
            "https://kadusco.com/cards/zarin-kala-e.pdf",
        )
        self.assertEqual(
            build_public_url("https://kadusco.com/cards", "/zarin-kala-e.pdf"),
            "https://kadusco.com/cards/zarin-kala-e.pdf",
        )


class TestQrGeneration(unittest.TestCase):
    def test_generate_qr_png(self) -> None:
        data = generate_qr_png("https://kadusco.com/cards/zarin-kala-e.pdf", size_px=1200)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.size, (1200, 1200))

    def test_generate_qr_svg(self) -> None:
        data = generate_qr_svg("https://kadusco.com/cards/zarin-kala-e.pdf")
        text = data.decode("utf-8")
        self.assertIn("<svg", text)
        self.assertIn("</svg>", text)


class TestUploadPdfMockedFtp(unittest.TestCase):
    def test_upload_creates_missing_dirs_and_uploads_binary(self) -> None:
        mock_ftp = MagicMock(spec=ftplib.FTP)
        existing_dirs: set[str] = set()
        cwd_state = {"path": "/"}

        def fake_cwd(target: str) -> None:
            if target == "/":
                cwd_state["path"] = "/"
                return
            candidate = (
                f"/{target}"
                if cwd_state["path"] == "/"
                else f"{cwd_state['path']}/{target}"
            )
            if candidate not in existing_dirs:
                raise ftplib.error_perm("550 No such directory")
            cwd_state["path"] = candidate

        def fake_mkd(target: str) -> None:
            candidate = (
                f"/{target}"
                if cwd_state["path"] == "/"
                else f"{cwd_state['path']}/{target}"
            )
            existing_dirs.add(candidate)

        mock_ftp.cwd.side_effect = fake_cwd
        mock_ftp.mkd.side_effect = fake_mkd

        cfg = ServerConfig(
            protocol="FTP",
            host="ftp.kadusco.com",
            port=21,
            username="user",
            password="secret",
            remote_dir="/public_html/cards",
            base_url="https://kadusco.com/cards",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "sample.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 test content")

            with patch("uploader.ftplib.FTP", return_value=mock_ftp):
                url = upload_pdf(cfg, str(pdf_path), "zarin-kala-e.pdf")

        self.assertEqual(url, "https://kadusco.com/cards/zarin-kala-e.pdf")
        self.assertIn("/public_html", existing_dirs)
        self.assertIn("/public_html/cards", existing_dirs)
        mock_ftp.storbinary.assert_called_once()
        stor_cmd = mock_ftp.storbinary.call_args[0][0]
        self.assertEqual(stor_cmd, "STOR zarin-kala-e.pdf")
        mock_ftp.quit.assert_called_once()


class TestWordPressUpload(unittest.TestCase):
    def test_normalize_wp_site_url(self) -> None:
        self.assertEqual(_normalize_wp_site_url("exirkadus.co/"), "https://exirkadus.co")
        self.assertEqual(_normalize_wp_site_url("https://exirkadus.co/"), "https://exirkadus.co")

    def test_upload_pdf_wordpress_mocked(self) -> None:
        media_resp = MagicMock()
        media_resp.__enter__.return_value = media_resp
        media_resp.read.return_value = b'<script>var plupload={"_wpnonce":"abc123def0"};</script>'

        upload_resp = MagicMock()
        upload_resp.__enter__.return_value = upload_resp
        upload_resp.read.return_value = json.dumps(
            {
                "success": True,
                "data": {
                    "url": "https://exirkadus.co/wp-content/uploads/2026/12/zarin-kala-e.pdf"
                },
            }
        ).encode("utf-8")

        mock_opener = MagicMock()
        mock_opener.open.side_effect = [media_resp, upload_resp]

        cfg = ServerConfig(
            protocol="WordPress",
            host="exirkadus.co",
            port=443,
            username="adminexir",
            password="secret",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "sample.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 test content")

            with patch(
                "uploader._wp_login_opener",
                return_value=(mock_opener, "https://exirkadus.co"),
            ):
                url = upload_pdf(cfg, str(pdf_path), "zarin-kala-e.pdf")

        self.assertEqual(
            url,
            "https://exirkadus.co/wp-content/uploads/2026/12/zarin-kala-e.pdf",
        )
        self.assertEqual(mock_opener.open.call_count, 2)


if __name__ == "__main__":
    unittest.main()
