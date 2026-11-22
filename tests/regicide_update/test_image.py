import hashlib
import http.server
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from regicide_update import common as rc, image


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.cache_patch = mock.patch.object(image, "CACHE_DIR", Path(self.tmpdir.name))
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)

        self._orig_pretend = rc.PRETEND
        rc.PRETEND = True
        self.addCleanup(setattr, rc, "PRETEND", self._orig_pretend)

    def _serve(self, path_map: dict[str, bytes]) -> str:
        """Start a thread-local HTTP server and return its base URL."""
        root = Path(self.tmpdir.name)
        for name, data in path_map.items():
            (root / name).write_bytes(data)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self2):
                # Serve from root; require exact path match
                rel = Path(self2.path.lstrip("/"))
                target = root / rel
                if not target.is_file():
                    self2.send_error(404)
                    return
                self2.send_response(200)
                self2.send_header("Content-Length", str(target.stat().st_size))
                self2.end_headers()
                with open(target, "rb") as f:
                    while True:
                        chunk = f.read(65536)
                        if not chunk:
                            break
                        self2.wfile.write(chunk)

            def log_message(self2, *args, **kwargs):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_ensure_cache_creates_directory(self):
        image.ensure_cache()
        self.assertTrue(image.CACHE_DIR.is_dir())

    def test_fetch_downloads_to_cache(self):
        from unittest.mock import patch, MagicMock
        with patch("urllib.request.urlopen") as mock_urlopen:
            response = MagicMock()
            response.__enter__.return_value.headers.get.return_value = None
            response.__enter__.return_value.read.side_effect = [b"image payload", b""]
            mock_urlopen.return_value = response
            dest = image.fetch("https://example.com/release.tar.xz")
        self.assertEqual(dest, image.CACHE_DIR / "release.tar.xz")
        self.assertEqual(dest.read_bytes(), b"image payload")

    def test_fetch_rejects_url_without_filename(self):
        with self.assertRaises(SystemExit):
            image.fetch("https://example.com/regicide/")

    def test_download_failure_preserves_existing_file_and_removes_temporary_data(self):
        destination = image.CACHE_DIR / "release.tar.xz"
        destination.write_bytes(b"known good")
        response = mock.MagicMock()
        response.__enter__.return_value.headers.get.return_value = None
        response.__enter__.return_value.read.side_effect = [b"partial", OSError("interrupted")]
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(SystemExit):
                image._download("https://example.com/release.tar.xz", destination)
        self.assertEqual(destination.read_bytes(), b"known good")
        self.assertEqual(list(image.CACHE_DIR.glob("*.tmp")), [])

    def test_download_truncated_response_preserves_existing_file(self):
        destination = image.CACHE_DIR / "release.tar.xz"
        destination.write_bytes(b"known good")
        response = mock.MagicMock()
        response.__enter__.return_value.headers.get.return_value = "20"
        response.__enter__.return_value.read.side_effect = [b"partial", b""]
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(SystemExit):
                image._download("https://example.com/release.tar.xz", destination)
        self.assertEqual(destination.read_bytes(), b"known good")
        self.assertEqual(list(image.CACHE_DIR.glob("*.tmp")), [])

    def test_download_rejects_malformed_content_length(self):
        destination = image.CACHE_DIR / "release.tar.xz"
        destination.write_bytes(b"known good")
        response = mock.MagicMock()
        response.__enter__.return_value.headers.get.return_value = "not-a-length"
        response.__enter__.return_value.read.side_effect = [b"partial", b""]
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(SystemExit):
                image._download("https://example.com/release.tar.xz", destination)
        self.assertEqual(destination.read_bytes(), b"known good")
        self.assertEqual(list(image.CACHE_DIR.glob("*.tmp")), [])

    def test_download_replace_failure_preserves_existing_file(self):
        destination = image.CACHE_DIR / "release.tar.xz"
        destination.write_bytes(b"known good")
        response = mock.MagicMock()
        response.__enter__.return_value.headers.get.return_value = None
        response.__enter__.return_value.read.side_effect = [b"new data", b""]
        with mock.patch("urllib.request.urlopen", return_value=response):
            with mock.patch.object(image.os, "replace", side_effect=OSError("replace failed")):
                with self.assertRaises(SystemExit):
                    image._download("https://example.com/release.tar.xz", destination)
        self.assertEqual(destination.read_bytes(), b"known good")
        self.assertEqual(list(image.CACHE_DIR.glob("*.tmp")), [])

    def test_download_cleanup_failure_preserves_original_error(self):
        destination = image.CACHE_DIR / "release.tar.xz"
        destination.write_bytes(b"known good")
        response = mock.MagicMock()
        response.__enter__.return_value.headers.get.return_value = None
        response.__enter__.return_value.read.side_effect = [b"partial", OSError("interrupted")]
        with mock.patch("urllib.request.urlopen", return_value=response):
            with mock.patch.object(Path, "unlink", side_effect=OSError("cleanup failed")):
                with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
                    with self.assertRaises(SystemExit):
                        image._download("https://example.com/release.tar.xz", destination)
        message = mock_die.call_args.args[0]
        self.assertIn("interrupted", message)
        self.assertIn("cleanup failed", message)
        self.assertEqual(destination.read_bytes(), b"known good")

    def test_download_parent_creation_failure_is_managed(self):
        destination = image.CACHE_DIR / "nested" / "release.tar.xz"
        with mock.patch.object(Path, "mkdir", side_effect=OSError("mkdir failed")):
            with self.assertRaises(SystemExit):
                image._download("https://example.com/release.tar.xz", destination)

    def test_verify_checksum_downloads_checksum_file(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_text("image data")
        expected = hashlib.sha256(image_file.read_bytes()).hexdigest()
        url_root = self._serve(
            {"checksums.sha256": f"{expected}  {image_file.name}\n".encode()}
        )
        result = image.verify_checksum(image_file, f"{url_root}/checksums.sha256")
        self.assertTrue(result)

    def test_verify_checksum_mismatch_dies(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_text("image data")
        url_root = self._serve(
            {"checksums.sha256": f"{'0' * 64}  {image_file.name}\n".encode()}
        )
        with self.assertRaises(SystemExit):
            image.verify_checksum(image_file, f"{url_root}/checksums.sha256")

    def test_verify_checksum_rejects_malformed_digest(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_bytes(b"image data")
        url_root = self._serve(
            {"checksums.sha256": f"not-a-sha256  {image_file.name}\n".encode()}
        )
        with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
            with mock.patch.object(rc, "info") as mock_info:
                with self.assertRaises(SystemExit):
                    image.verify_checksum(image_file, f"{url_root}/checksums.sha256")
        mock_die.assert_called_once_with(f"Invalid SHA256 digest for {image_file.name}")
        self.assertNotIn(mock.call("Checksum verified."), mock_info.call_args_list)

    def test_verify_checksum_skips_when_url_none(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        self.assertTrue(image.verify_checksum(image_file, None))

    def test_verify_sha256_matches(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_bytes(b"image data")
        expected = hashlib.sha256(image_file.read_bytes()).hexdigest()
        self.assertTrue(image.verify_sha256(image_file, expected))

    def test_verify_sha256_mismatch_dies(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_bytes(b"image data")
        with self.assertRaises(SystemExit):
            image.verify_sha256(image_file, "0" * 64)

    def test_verify_sha256_rejects_malformed_digest(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_bytes(b"image data")
        with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
            with self.assertRaises(SystemExit):
                image.verify_sha256(image_file, "not-a-sha256")
        mock_die.assert_called_once_with(f"Invalid SHA256 digest for {image_file.name}")

    def test_install_tarball_dies_when_not_btrfs(self):
        roots_mount = self.tmpdir.name
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_text("")
        with mock.patch.object(rc, "is_btrfs", return_value=False):
            with self.assertRaises(SystemExit):
                image.install_tarball(image_file, roots_mount)

    def test_install_tarball_extracts_xz_tarball(self):
        roots_mount = self.tmpdir.name
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_text("")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(rc, "execute") as mock_execute:
                image.install_tarball(image_file, roots_mount, reseed=False)
        mock_execute.assert_any_call(
            "tar", ["-C", str(Path(roots_mount).resolve()), "-x", "-p", "-J", "-f", str(image_file)]
        )

    def test_install_tarball_runs_seed_script_when_present(self):
        roots_mount = self.tmpdir.name
        seed_dir = os.path.join(roots_mount, "usr", "lib", "regicide-update")
        os.makedirs(seed_dir)
        seed_script = os.path.join(seed_dir, "seed-overlays.sh")
        Path(seed_script).touch()
        image_file = image.CACHE_DIR / "release.tar"
        image_file.write_text("")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(rc, "execute") as mock_execute:
                image.install_tarball(image_file, roots_mount, reseed=True)
        seed_script_real = str(Path(seed_script).resolve())
        mock_execute.assert_any_call("bash", [seed_script_real, str(Path(roots_mount).resolve()), "/overlay"])


if __name__ == "__main__":
    unittest.main()
