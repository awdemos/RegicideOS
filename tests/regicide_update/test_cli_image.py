import argparse
import hashlib
import stat
import sys
import tempfile
import unittest
import http.server
import threading
from pathlib import Path
from unittest import mock

from regicide_update import cli_image, common as rc, image


_REAL_VERIFY_SHA256 = image.verify_sha256


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    _root: str = ""

    def log_message(self, *args, **kwargs):
        pass

    def do_GET(self):
        root = _QuietHandler._root
        local = Path(root) / Path(self.path.lstrip("/")).name
        if local.exists():
            self.send_response(200)
            self.send_header("Content-Length", str(local.stat().st_size))
            self.end_headers()
            self.wfile.write(local.read_bytes())
        else:
            self.send_response(404)
            self.end_headers()


class CliImageTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.cache_patch = mock.patch.object(image, "CACHE_DIR", Path(self.tmpdir.name))
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)

        self._orig_pretend = rc.PRETEND
        rc.PRETEND = True
        self.addCleanup(setattr, rc, "PRETEND", self._orig_pretend)

        root = Path(self.tmpdir.name) / "remote"
        root.mkdir()
        _QuietHandler._root = str(root)
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _QuietHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()

    def _write_remote(self, name, data):
        path = Path(self.tmpdir.name) / "remote" / name
        path.write_bytes(data)
        return f"{self.base_url}/{name}"

    @mock.patch("os.geteuid", return_value=0)
    def test_fetch_command_downloads_and_caches(self, _mock_root):
        url = self._write_remote("release.tar.xz", b"image data")
        with mock.patch.object(sys, "argv", ["regicide-image", "fetch", url]):
            cli_image.main()
        cached = image.CACHE_DIR / "release.tar.xz"
        self.assertEqual(cached.read_bytes(), b"image data")

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_command_passes_path_to_install_tarball(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_text("")
        argv = ["regicide-image", "install", str(image_path)]
        argv.extend(["--checksum", hashlib.sha256(image_path.read_bytes()).hexdigest()])
        with mock.patch.object(sys, "argv", argv):
            cli_image.main()
        mock_install.assert_called_once_with(mock.ANY, "/roots", True)

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.boot_entry.install_and_sync")
    def test_install_ab_command_uses_boot_entry_install_and_sync(self, mock_install_and_sync, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_text("")
        mock_install_and_sync.return_value = "b"
        argv = ["regicide-image", "install", "--ab", str(image_path)]
        argv.extend(["--checksum", hashlib.sha256(image_path.read_bytes()).hexdigest()])
        with mock.patch.object(sys, "argv", argv):
            cli_image.main()
        mock_install_and_sync.assert_called_once_with(mock.ANY)

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.boot_entry.install_and_sync")
    def test_install_ab_with_empty_checksum_aborts_before_installing(self, mock_install_and_sync, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        argv = ["regicide-image", "install", "--ab", str(image_path), "--checksum", ""]
        with mock.patch.object(sys, "argv", argv):
            with self.assertRaises(SystemExit):
                cli_image.main()
        mock_install_and_sync.assert_not_called()

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.boot_entry.install_and_sync")
    def test_install_ab_with_bad_checksum_aborts_before_installing(self, mock_install_and_sync, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        argv = ["regicide-image", "install", "--ab", str(image_path), "--checksum", "0" * 64]
        with mock.patch.object(sys, "argv", argv):
            with self.assertRaises(SystemExit):
                cli_image.main()
        mock_install_and_sync.assert_not_called()

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.boot_entry.install_and_sync")
    def test_install_ab_allows_explicit_unverified_override(self, mock_install_and_sync, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        mock_install_and_sync.return_value = "b"
        argv = ["regicide-image", "install", "--ab", str(image_path), "--allow-unverified"]
        with mock.patch.object(cli_image.rc, "warn") as mock_warn:
            with mock.patch.object(sys, "argv", argv):
                cli_image.main()
        self.assertIn("UNVERIFIED", mock_warn.call_args[0][0])
        mock_install_and_sync.assert_called_once_with(mock.ANY)

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_without_verification_is_rejected(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        with mock.patch.object(sys, "argv", ["regicide-image", "install", str(image_path)]):
            with self.assertRaises(SystemExit):
                cli_image.main()
        mock_install.assert_not_called()

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_allows_explicit_unverified_override(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        argv = ["regicide-image", "install", str(image_path), "--allow-unverified"]
        with mock.patch.object(cli_image.rc, "warn") as mock_warn:
            with mock.patch.object(sys, "argv", argv):
                cli_image.main()
        self.assertIn("UNVERIFIED", mock_warn.call_args[0][0])
        mock_install.assert_called_once_with(mock.ANY, "/roots", True)

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    @mock.patch("regicide_update.image.verify_sha256", wraps=image.verify_sha256)
    def test_install_with_checksum_verifies_before_installing(self, mock_verify, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        expected = hashlib.sha256(b"image data").hexdigest()
        calls = mock.Mock()
        calls.attach_mock(mock_verify, "verify_sha256")
        calls.attach_mock(mock_install, "install_tarball")
        argv = ["regicide-image", "install", str(image_path), "--checksum", expected]
        with mock.patch.object(sys, "argv", argv):
            cli_image.main()
        staged_path = mock_install.call_args.args[0]
        self.assertNotEqual(staged_path, image_path.resolve())
        self.assertEqual(
            calls.mock_calls,
            [
                mock.call.verify_sha256(staged_path, expected),
                mock.call.install_tarball(staged_path, "/roots", True),
            ],
        )

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_with_bad_checksum_aborts_before_installing(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        argv = ["regicide-image", "install", str(image_path), "--checksum", "0" * 64]
        with mock.patch.object(sys, "argv", argv):
            with self.assertRaises(SystemExit):
                cli_image.main()
        mock_install.assert_not_called()

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_with_empty_checksum_aborts_before_installing(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        argv = ["regicide-image", "install", str(image_path), "--checksum", ""]
        with mock.patch.object(sys, "argv", argv):
            with self.assertRaises(SystemExit):
                cli_image.main()
        mock_install.assert_not_called()

    @mock.patch("regicide_update.image.install_tarball")
    @mock.patch("regicide_update.image.verify_sha256")
    def test_cmd_install_direct_uses_staged_bytes_after_source_replacement(
        self, mock_verify, mock_install
    ):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        original = b"original image data"
        image_path.write_bytes(original)
        expected = hashlib.sha256(original).hexdigest()
        real_verify = _REAL_VERIFY_SHA256
        staged_paths = []

        def verify_then_replace(path, checksum):
            real_verify(path, checksum)
            image_path.write_bytes(b"replacement image data")

        def capture_staged(path, _roots_mount, _reseed):
            staged_paths.append(path)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(path.parent.parent, Path("/var/tmp"))
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

        mock_verify.side_effect = verify_then_replace
        mock_install.side_effect = capture_staged
        args = argparse.Namespace(
            path=str(image_path),
            checksum=expected,
            allow_unverified=False,
            roots_mount="/roots",
            ab=False,
            reseed=True,
        )

        cli_image.cmd_install(args)

        self.assertEqual(len(staged_paths), 1)
        self.assertNotEqual(staged_paths[0], image_path.resolve())
        self.assertFalse(staged_paths[0].exists())

    @mock.patch("regicide_update.boot_entry.install_and_sync")
    @mock.patch("regicide_update.image.verify_sha256")
    def test_cmd_install_ab_uses_staged_bytes_after_source_replacement(
        self, mock_verify, mock_install_and_sync
    ):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        original = b"original image data"
        image_path.write_bytes(original)
        expected = hashlib.sha256(original).hexdigest()
        real_verify = _REAL_VERIFY_SHA256
        staged_paths = []

        def verify_then_replace(path, checksum):
            real_verify(path, checksum)
            image_path.write_bytes(b"replacement image data")

        def capture_staged(path):
            staged_paths.append(path)
            self.assertEqual(path.read_bytes(), original)
            return "b"

        mock_verify.side_effect = verify_then_replace
        mock_install_and_sync.side_effect = capture_staged
        args = argparse.Namespace(
            path=str(image_path),
            checksum=expected,
            allow_unverified=False,
            roots_mount="/roots",
            ab=True,
            reseed=True,
        )

        cli_image.cmd_install(args)

        self.assertEqual(len(staged_paths), 1)
        self.assertNotEqual(staged_paths[0], image_path.resolve())
        self.assertFalse(staged_paths[0].exists())

    @mock.patch("regicide_update.image.install_tarball")
    def test_cmd_install_rejects_missing_verification_selection(self, mock_install):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        args = argparse.Namespace(
            path=str(image_path),
            checksum=None,
            allow_unverified=False,
            roots_mount="/roots",
            ab=False,
            reseed=True,
        )
        with self.assertRaises(SystemExit):
            cli_image.cmd_install(args)
        mock_install.assert_not_called()

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_no_reseed_disables_reseed(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_text("")
        argv = ["regicide-image", "install", str(image_path), "--no-reseed"]
        argv.extend(["--checksum", hashlib.sha256(image_path.read_bytes()).hexdigest()])
        with mock.patch.object(sys, "argv", argv):
            cli_image.main()
        mock_install.assert_called_once_with(mock.ANY, "/roots", False)

    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.boot_entry.rollback_and_sync")
    def test_rollback_command_calls_rollback_and_sync(self, mock_rollback, _mock_root):
        mock_rollback.return_value = "a"
        with mock.patch.object(sys, "argv", ["regicide-image", "rollback"]):
            cli_image.main()
        mock_rollback.assert_called_once_with()

    @mock.patch("os.geteuid", return_value=0)
    def test_verify_command_checks_checksum(self, _mock_root):
        image_path = image.CACHE_DIR / "release.tar.xz"
        image_path.write_bytes(b"image data")
        expected = __import__("hashlib").sha256(image_path.read_bytes()).hexdigest()
        checksum_name = "checksums-release.tar.xz.sha256"
        checksum_url = self._write_remote(checksum_name, f"{expected}  {image_path.name}\n".encode())
        with mock.patch.object(sys, "argv", ["regicide-image", "verify", str(image_path), "--checksum-url", checksum_url]):
            cli_image.main()


if __name__ == "__main__":
    unittest.main()
