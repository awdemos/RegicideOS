import hashlib
import http.server
import io
import os
import shutil
import stat
import tarfile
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

    def _archive_with_member(self, name: str) -> Path:
        archive_path = image.CACHE_DIR / "malicious.tar"
        with tarfile.open(archive_path, "w") as archive:
            payload = b"blocked"
            member = tarfile.TarInfo(name)
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        return archive_path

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

    def test_install_tarball_rejects_parent_traversal(self):
        archive_path = self._archive_with_member("../outside")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((Path(self.tmpdir.name).parent / "outside").exists())

    def test_install_tarball_rejects_absolute_path(self):
        outside = Path(self.tmpdir.name).parent / "absolute-outside"
        archive_path = self._archive_with_member(str(outside))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse(outside.exists())

    def test_install_tarball_rejects_symlink_escape(self):
        archive_path = image.CACHE_DIR / "malicious-link.tar"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("link")
            member.type = tarfile.SYMTYPE
            member.linkname = "../../outside"
            archive.addfile(member)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)

    def test_install_tarball_rejects_hardlink_escape(self):
        archive_path = image.CACHE_DIR / "malicious-hardlink.tar"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("link")
            member.type = tarfile.LNKTYPE
            member.linkname = "../../outside"
            archive.addfile(member)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)

    def test_install_tarball_rejects_contained_parent_component(self):
        archive_path = self._archive_with_member("safe/../file")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((Path(self.tmpdir.name) / "file").exists())

    def test_install_tarball_rejects_archive_symlink_pivot(self):
        archive_path = image.CACHE_DIR / "archive-pivot.tar"
        payload = b"blocked"
        with tarfile.open(archive_path, "w") as archive:
            pivot = tarfile.TarInfo("pivot")
            pivot.type = tarfile.SYMTYPE
            pivot.linkname = "inside"
            archive.addfile(pivot)
            member = tarfile.TarInfo("pivot/escaped")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((Path(self.tmpdir.name) / "inside/escaped").exists())

    def test_install_tarball_rejects_existing_destination_symlink_pivot(self):
        roots_path = Path(self.tmpdir.name)
        (roots_path / "inside").mkdir()
        (roots_path / "pivot").symlink_to("inside")
        archive_path = self._archive_with_member("pivot/escaped")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((roots_path / "inside/escaped").exists())

    def test_install_tarball_rejects_duplicate_symlink_and_file_paths(self):
        cases = (
            ("absolute-link-first", False, "payload", "payload", True),
            ("absolute-file-first", False, "payload", "payload", False),
            ("relative-link-first", True, "payload", "payload", True),
            ("relative-file-first", True, "payload", "payload", False),
            ("normalized-link-first", False, "payload/", "./payload", True),
            ("normalized-file-first", False, "./payload", "payload/", False),
        )
        for name, relative, symlink_name, file_name, symlink_first in cases:
            with self.subTest(name=name):
                case_path = Path(self.tmpdir.name) / name
                roots_path = case_path / "roots"
                roots_path.mkdir(parents=True)
                original = roots_path / "payload"
                original.write_bytes(b"destination original")
                target = roots_path / "target" if relative else case_path / "outside-target"
                target.write_bytes(b"external original")
                archive_path = image.CACHE_DIR / f"duplicate-{name}.tar"
                with tarfile.open(archive_path, "w") as archive:
                    symlink = tarfile.TarInfo(symlink_name)
                    symlink.type = tarfile.SYMTYPE
                    symlink.linkname = "target" if relative else str(target)
                    member = tarfile.TarInfo(file_name)
                    payload = b"overwritten"
                    member.size = len(payload)
                    entries = (
                        ((symlink, None), (member, io.BytesIO(payload)))
                        if symlink_first
                        else ((member, io.BytesIO(payload)), (symlink, None))
                    )
                    for entry, data in entries:
                        archive.addfile(entry, data)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
                        with self.assertRaises(SystemExit):
                            image.install_tarball(archive_path, str(roots_path), reseed=False)
                self.assertIn("symlink path", mock_die.call_args.args[0].lower())
                self.assertEqual(target.read_bytes(), b"external original")
                self.assertEqual(original.read_bytes(), b"destination original")
                self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
                self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rejects_duplicate_symlink_directory_and_hardlink_paths(self):
        for member_type in (tarfile.DIRTYPE, tarfile.LNKTYPE):
            for symlink_first in (True, False):
                with self.subTest(member_type=member_type, symlink_first=symlink_first):
                    roots_path = (
                        Path(self.tmpdir.name)
                        / f"duplicate-{member_type!r}-{symlink_first}"
                    )
                    roots_path.mkdir()
                    original = roots_path / "payload"
                    original.write_bytes(b"destination original")
                    archive_path = (
                        image.CACHE_DIR
                        / f"duplicate-{member_type!r}-{symlink_first}.tar"
                    )
                    with tarfile.open(archive_path, "w") as archive:
                        symlink = tarfile.TarInfo("payload")
                        symlink.type = tarfile.SYMTYPE
                        symlink.linkname = "target"
                        other = tarfile.TarInfo("payload")
                        other.type = member_type
                        if other.islnk():
                            other.linkname = "target"
                        entries = (
                            (symlink, other) if symlink_first else (other, symlink)
                        )
                        for entry in entries:
                            archive.addfile(entry)
                    with mock.patch.object(rc, "is_btrfs", return_value=True):
                        with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
                            with self.assertRaises(SystemExit):
                                image.install_tarball(
                                    archive_path, str(roots_path), reseed=False
                                )
                    self.assertIn("symlink path", mock_die.call_args.args[0].lower())
                    self.assertEqual(original.read_bytes(), b"destination original")
                    self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
                    self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rejects_duplicate_symlinks_with_different_targets(self):
        case_path = Path(self.tmpdir.name) / "duplicate-symlinks"
        roots_path = case_path / "roots"
        roots_path.mkdir(parents=True)
        original = roots_path / "payload"
        original.write_bytes(b"destination original")
        targets = [case_path / "outside-one", case_path / "outside-two"]
        for target in targets:
            target.write_bytes(b"external original")
        archive_path = image.CACHE_DIR / "duplicate-symlinks.tar"
        with tarfile.open(archive_path, "w") as archive:
            for target in targets:
                symlink = tarfile.TarInfo("payload")
                symlink.type = tarfile.SYMTYPE
                symlink.linkname = str(target)
                archive.addfile(symlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
                with self.assertRaises(SystemExit):
                    image.install_tarball(archive_path, str(roots_path), reseed=False)
        self.assertIn("duplicate archive symlink path", mock_die.call_args.args[0].lower())
        for target in targets:
            self.assertEqual(target.read_bytes(), b"external original")
        self.assertEqual(original.read_bytes(), b"destination original")
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
        self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_allows_duplicate_regular_files(self):
        roots_path = Path(self.tmpdir.name) / "duplicate-regular-files"
        roots_path.mkdir()
        archive_path = image.CACHE_DIR / "duplicate-regular-files.tar"
        with tarfile.open(archive_path, "w") as archive:
            for payload in (b"first", b"second"):
                member = tarfile.TarInfo("payload")
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, str(roots_path), reseed=False)
        self.assertEqual((roots_path / "payload").read_bytes(), b"second")

    def test_install_tarball_rejects_special_files(self):
        for index, member_type in enumerate(
            (tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE)
        ):
            with self.subTest(member_type=member_type):
                archive_path = image.CACHE_DIR / f"special-{index}.tar"
                with tarfile.open(archive_path, "w") as archive:
                    member = tarfile.TarInfo("special")
                    member.type = member_type
                    archive.addfile(member)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    with self.assertRaises(SystemExit):
                        image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
                self.assertFalse((Path(self.tmpdir.name) / "special").exists())

    def test_install_tarball_allows_contained_links(self):
        archive_path = image.CACHE_DIR / "contained-links.tar"
        payload = b"content"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("file")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
            hardlink = tarfile.TarInfo("hardlink")
            hardlink.type = tarfile.LNKTYPE
            hardlink.linkname = "file"
            archive.addfile(hardlink)
            symlink = tarfile.TarInfo("symlink")
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = "file"
            archive.addfile(symlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertEqual((Path(self.tmpdir.name) / "hardlink").read_bytes(), payload)
        self.assertEqual((Path(self.tmpdir.name) / "symlink").read_bytes(), payload)

    def test_install_tarball_preserves_contained_absolute_symlink(self):
        archive_path = image.CACHE_DIR / "absolute-symlink.tar"
        payload = b"content"
        with tarfile.open(archive_path, "w") as archive:
            directory = tarfile.TarInfo("usr/opt")
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o755
            archive.addfile(directory)
            member = tarfile.TarInfo("usr/opt/file")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
            symlink = tarfile.TarInfo("opt")
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = "/usr/opt"
            archive.addfile(symlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        roots_path = Path(self.tmpdir.name)
        self.assertTrue((roots_path / "opt").is_symlink())
        self.assertEqual(os.readlink(roots_path / "opt"), "/usr/opt")
        self.assertEqual((roots_path / "usr/opt/file").read_bytes(), payload)

    def test_install_tarball_upgrades_root_with_existing_absolute_symlink(self):
        roots_path = Path(self.tmpdir.name)
        (roots_path / "usr/opt").mkdir(parents=True)
        (roots_path / "usr/opt/old-file").write_bytes(b"old")
        (roots_path / "opt").symlink_to("/usr/opt")
        archive_path = image.CACHE_DIR / "direct-upgrade.tar"
        payload = b"new"
        with tarfile.open(archive_path, "w") as archive:
            directory = tarfile.TarInfo("usr/opt")
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o755
            archive.addfile(directory)
            member = tarfile.TarInfo("usr/opt/new-file")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
            symlink = tarfile.TarInfo("opt")
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = "/usr/opt"
            archive.addfile(symlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, str(roots_path), reseed=False)
        self.assertTrue((roots_path / "opt").is_symlink())
        self.assertEqual(os.readlink(roots_path / "opt"), "/usr/opt")
        self.assertTrue((roots_path / "usr/opt").is_dir())
        self.assertFalse((roots_path / "usr/opt").is_symlink())
        self.assertEqual((roots_path / "usr/opt/new-file").read_bytes(), payload)
        self.assertFalse((roots_path / "usr/opt/old-file").exists())
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
        self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rejects_absolute_symlink_escape(self):
        archive_path = image.CACHE_DIR / "absolute-symlink-escape.tar"
        with tarfile.open(archive_path, "w") as archive:
            symlink = tarfile.TarInfo("link")
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = "/../outside"
            archive.addfile(symlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((Path(self.tmpdir.name).parent / "outside").exists())

    def test_install_tarball_rejects_absolute_hardlink_escape(self):
        archive_path = image.CACHE_DIR / "absolute-hardlink-escape.tar"
        with tarfile.open(archive_path, "w") as archive:
            hardlink = tarfile.TarInfo("hardlink")
            hardlink.type = tarfile.LNKTYPE
            hardlink.linkname = "/../outside"
            archive.addfile(hardlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((Path(self.tmpdir.name).parent / "outside").exists())

    def test_install_tarball_rejects_hardlink_pivot_before_duplicate_payload(self):
        for pivot_first in (True, False):
            with self.subTest(pivot_first=pivot_first):
                case_path = Path(self.tmpdir.name) / f"hardlink-pivot-{pivot_first}"
                roots_path = case_path / "roots"
                roots_path.mkdir(parents=True)
                existing = roots_path / "existing"
                existing.write_bytes(b"destination original")
                root_metadata = roots_path.stat()
                outside = case_path / "outside"
                outside.write_bytes(b"external original")
                outside.chmod(0o640)
                os.utime(
                    outside,
                    ns=(1_600_000_000_000_000_000, 1_600_000_001_000_000_000),
                )
                outside_metadata = outside.stat()
                archive_path = image.CACHE_DIR / f"hardlink-pivot-{pivot_first}.tar"
                with tarfile.open(archive_path, "w") as archive:
                    pivot = tarfile.TarInfo("pivot")
                    pivot.type = tarfile.SYMTYPE
                    pivot.linkname = str(outside)
                    hardlink = tarfile.TarInfo("payload")
                    hardlink.type = tarfile.LNKTYPE
                    hardlink.linkname = "pivot"
                    duplicate = tarfile.TarInfo("payload")
                    payload = b"overwritten"
                    duplicate.size = len(payload)
                    entries = (
                        ((pivot, None), (hardlink, None), (duplicate, io.BytesIO(payload)))
                        if pivot_first
                        else ((hardlink, None), (duplicate, io.BytesIO(payload)), (pivot, None))
                    )
                    for entry, data in entries:
                        archive.addfile(entry, data)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    with self.assertRaises(SystemExit):
                        image.install_tarball(archive_path, str(roots_path), reseed=False)
                self.assertEqual(outside.stat(), outside_metadata)
                self.assertEqual(outside.read_bytes(), b"external original")
                self.assertEqual(existing.read_bytes(), b"destination original")
                self.assertFalse(os.path.lexists(roots_path / "pivot"))
                self.assertFalse(os.path.lexists(roots_path / "payload"))
                installed_root_metadata = roots_path.stat()
                self.assertEqual(
                    (
                        stat.S_IMODE(installed_root_metadata.st_mode),
                        installed_root_metadata.st_uid,
                        installed_root_metadata.st_gid,
                        installed_root_metadata.st_atime_ns,
                        installed_root_metadata.st_mtime_ns,
                    ),
                    (
                        stat.S_IMODE(root_metadata.st_mode),
                        root_metadata.st_uid,
                        root_metadata.st_gid,
                        root_metadata.st_atime_ns,
                        root_metadata.st_mtime_ns,
                    ),
                )
                self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
                self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rejects_hardlink_nested_parent_pivot(self):
        for pivot_first in (True, False):
            with self.subTest(pivot_first=pivot_first):
                case_path = Path(self.tmpdir.name) / f"nested-hardlink-pivot-{pivot_first}"
                roots_path = case_path / "roots"
                roots_path.mkdir(parents=True)
                existing = roots_path / "existing"
                existing.write_bytes(b"destination original")
                outside = case_path / "outside/nested/file"
                outside.parent.mkdir(parents=True)
                outside.write_bytes(b"external original")
                outside_metadata = outside.stat()
                archive_path = image.CACHE_DIR / f"nested-hardlink-pivot-{pivot_first}.tar"
                with tarfile.open(archive_path, "w") as archive:
                    pivot = tarfile.TarInfo("pivot")
                    pivot.type = tarfile.SYMTYPE
                    pivot.linkname = str(case_path / "outside")
                    hardlink = tarfile.TarInfo("payload")
                    hardlink.type = tarfile.LNKTYPE
                    hardlink.linkname = "pivot/nested/file"
                    duplicate = tarfile.TarInfo("payload")
                    payload = b"overwritten"
                    duplicate.size = len(payload)
                    entries = (
                        ((pivot, None), (hardlink, None), (duplicate, io.BytesIO(payload)))
                        if pivot_first
                        else ((hardlink, None), (duplicate, io.BytesIO(payload)), (pivot, None))
                    )
                    for entry, data in entries:
                        archive.addfile(entry, data)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    with self.assertRaises(SystemExit):
                        image.install_tarball(archive_path, str(roots_path), reseed=False)
                self.assertEqual(outside.stat(), outside_metadata)
                self.assertEqual(outside.read_bytes(), b"external original")
                self.assertEqual(existing.read_bytes(), b"destination original")
                self.assertFalse(os.path.lexists(roots_path / "pivot"))
                self.assertFalse(os.path.lexists(roots_path / "payload"))
                self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
                self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rejects_hardlink_raw_parent_components(self):
        cases = (
            ("relative", "pivot/../victim", "pivot", 1),
            ("normalized", "./pivot//../victim", "pivot", 1),
            ("nested", "dir/pivot/../../victim", "dir/pivot", 2),
            ("nested-normalized", "dir/./pivot//../../victim", "dir/pivot", 2),
            ("absolute", "/pivot/../victim", "pivot", 1),
            ("absolute-nested", "/dir/pivot/../../victim", "dir/pivot", 2),
        )
        for name, link_target, pivot_name, parent_count in cases:
            for pivot_first in (True, False):
                with self.subTest(name=name, pivot_first=pivot_first):
                    case_path = (
                        Path(self.tmpdir.name) / f"raw-parent-{name}-{pivot_first}"
                    )
                    roots_path = case_path / "roots"
                    roots_path.mkdir(parents=True)
                    existing = roots_path / "existing"
                    existing.write_bytes(b"destination original")
                    outside = case_path / "outside/victim"
                    pivot_target = outside.parent.joinpath(
                        *(f"nested-{index}" for index in range(parent_count))
                    )
                    pivot_target.mkdir(parents=True)
                    outside.write_bytes(b"external original")
                    outside.chmod(0o640)
                    os.utime(
                        outside,
                        ns=(1_600_000_000_000_000_000, 1_600_000_001_000_000_000),
                    )
                    outside_metadata = outside.stat()
                    archive_path = (
                        image.CACHE_DIR / f"raw-parent-{name}-{pivot_first}.tar"
                    )
                    with tarfile.open(archive_path, "w") as archive:
                        pivot = tarfile.TarInfo(pivot_name)
                        pivot.type = tarfile.SYMTYPE
                        pivot.linkname = str(pivot_target)
                        hardlink = tarfile.TarInfo("payload")
                        hardlink.type = tarfile.LNKTYPE
                        hardlink.linkname = link_target
                        duplicate = tarfile.TarInfo("payload")
                        payload = b"overwritten"
                        duplicate.size = len(payload)
                        entries = (
                            (
                                (pivot, None),
                                (hardlink, None),
                                (duplicate, io.BytesIO(payload)),
                            )
                            if pivot_first
                            else (
                                (hardlink, None),
                                (duplicate, io.BytesIO(payload)),
                                (pivot, None),
                            )
                        )
                        for entry, data in entries:
                            archive.addfile(entry, data)
                    with mock.patch.object(rc, "is_btrfs", return_value=True):
                        with self.assertRaises(SystemExit):
                            image.install_tarball(
                                archive_path, str(roots_path), reseed=False
                            )
                    installed_metadata = outside.stat()
                    self.assertEqual(installed_metadata.st_ino, outside_metadata.st_ino)
                    self.assertEqual(installed_metadata.st_nlink, outside_metadata.st_nlink)
                    if hasattr(outside_metadata, "st_ctime_ns"):
                        self.assertEqual(
                            installed_metadata.st_ctime_ns,
                            outside_metadata.st_ctime_ns,
                        )
                    self.assertEqual(
                        stat.S_IMODE(installed_metadata.st_mode),
                        stat.S_IMODE(outside_metadata.st_mode),
                    )
                    self.assertEqual(
                        installed_metadata.st_mtime_ns,
                        outside_metadata.st_mtime_ns,
                    )
                    self.assertEqual(outside.read_bytes(), b"external original")
                    self.assertEqual(existing.read_bytes(), b"destination original")
                    self.assertEqual(
                        {path.name for path in roots_path.iterdir()},
                        {"existing"},
                    )
                    self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
                    self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rejects_old_root_hardlink_target_pivots(self):
        for pivot_parent in (False, True):
            with self.subTest(pivot_parent=pivot_parent):
                case_path = Path(self.tmpdir.name) / f"old-hardlink-pivot-{pivot_parent}"
                roots_path = case_path / "roots"
                roots_path.mkdir(parents=True)
                outside = case_path / "outside/nested/file"
                outside.parent.mkdir(parents=True)
                outside.write_bytes(b"external original")
                outside_metadata = outside.stat()
                if pivot_parent:
                    (roots_path / "pivot").symlink_to(str(case_path / "outside"))
                    link_target = "pivot/nested/file"
                else:
                    (roots_path / "target").symlink_to(str(outside))
                    link_target = "target"
                archive_path = image.CACHE_DIR / f"old-hardlink-pivot-{pivot_parent}.tar"
                with tarfile.open(archive_path, "w") as archive:
                    hardlink = tarfile.TarInfo("payload")
                    hardlink.type = tarfile.LNKTYPE
                    hardlink.linkname = link_target
                    archive.addfile(hardlink)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    with self.assertRaises(SystemExit):
                        image.install_tarball(archive_path, str(roots_path), reseed=False)
                self.assertEqual(outside.stat(), outside_metadata)
                self.assertEqual(outside.read_bytes(), b"external original")
                self.assertFalse(os.path.lexists(roots_path / "payload"))
                self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
                self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_preserves_contained_absolute_hardlink(self):
        archive_path = image.CACHE_DIR / "absolute-hardlink.tar"
        payload = b"content"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("usr/opt/file")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
            hardlink = tarfile.TarInfo("hardlink")
            hardlink.type = tarfile.LNKTYPE
            hardlink.linkname = "/usr/opt/file"
            archive.addfile(hardlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        roots_path = Path(self.tmpdir.name)
        self.assertFalse((roots_path / "hardlink").is_symlink())
        self.assertEqual((roots_path / "hardlink").read_bytes(), payload)
        self.assertEqual(
            (roots_path / "hardlink").stat().st_ino,
            (roots_path / "usr/opt/file").stat().st_ino,
        )

    def test_install_tarball_preserves_absolute_symlink_chains_in_any_order(self):
        cases = (
            ("target-first", ("inside", "target", "link")),
            ("link-first", ("link", "target", "inside")),
        )
        for name, order in cases:
            with self.subTest(name=name):
                case_path = Path(self.tmpdir.name) / name
                roots_path = case_path / "roots"
                roots_path.mkdir(parents=True)
                archive_path = image.CACHE_DIR / f"absolute-chain-{name}.tar"
                with tarfile.open(archive_path, "w") as archive:
                    for member_name in order:
                        member = tarfile.TarInfo(member_name)
                        if member_name == "inside":
                            member.type = tarfile.DIRTYPE
                            member.mode = 0o755
                        else:
                            member.type = tarfile.SYMTYPE
                            member.linkname = (
                                "/inside" if member_name == "target" else "/target"
                            )
                        archive.addfile(member)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    image.install_tarball(archive_path, str(roots_path), reseed=False)
                self.assertTrue((roots_path / "inside").is_dir())
                self.assertEqual(os.readlink(roots_path / "target"), "/inside")
                self.assertEqual(os.readlink(roots_path / "link"), "/target")

    def test_install_tarball_ignores_replaced_old_root_link_targets(self):
        for member_type in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            with self.subTest(member_type=member_type):
                case_path = (
                    Path(self.tmpdir.name) / f"replaced-old-target-{member_type!r}"
                )
                roots_path = case_path / "roots"
                roots_path.mkdir(parents=True)
                outside = case_path / "outside"
                outside.write_bytes(b"external original")
                (roots_path / "target").symlink_to(str(outside))
                archive_path = image.CACHE_DIR / f"replaced-old-target-{member_type!r}.tar"
                payload = b"new target"
                with tarfile.open(archive_path, "w") as archive:
                    member = tarfile.TarInfo("target")
                    member.size = len(payload)
                    archive.addfile(member, io.BytesIO(payload))
                    link = tarfile.TarInfo("link")
                    link.type = member_type
                    link.linkname = "/target"
                    archive.addfile(link)
                with mock.patch.object(rc, "is_btrfs", return_value=True):
                    image.install_tarball(archive_path, str(roots_path), reseed=False)
                self.assertFalse((roots_path / "target").is_symlink())
                self.assertEqual((roots_path / "target").read_bytes(), payload)
                self.assertEqual(outside.read_bytes(), b"external original")
                if member_type == tarfile.SYMTYPE:
                    self.assertEqual(os.readlink(roots_path / "link"), "/target")
                else:
                    self.assertEqual(
                        (roots_path / "link").stat().st_ino,
                        (roots_path / "target").stat().st_ino,
                    )

    def test_install_tarball_preserves_nested_relative_symlink(self):
        archive_path = image.CACHE_DIR / "relative-symlink.tar"
        payload = b"content"
        with tarfile.open(archive_path, "w") as archive:
            for name in ("usr/local", "usr/opt"):
                directory = tarfile.TarInfo(name)
                directory.type = tarfile.DIRTYPE
                directory.mode = 0o755
                archive.addfile(directory)
            member = tarfile.TarInfo("usr/opt/file")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
            symlink = tarfile.TarInfo("usr/local/opt")
            symlink.type = tarfile.SYMTYPE
            symlink.linkname = "../opt"
            archive.addfile(symlink)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        symlink = Path(self.tmpdir.name) / "usr/local/opt"
        self.assertEqual(os.readlink(symlink), "../opt")
        self.assertEqual((symlink / "file").read_bytes(), payload)

    def test_install_tarball_preserves_setuid_and_sticky_modes(self):
        archive_path = image.CACHE_DIR / "modes.tar"
        payload = b"content"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("setuid-file")
            member.mode = 0o4751
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
            directory = tarfile.TarInfo("sticky-directory")
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o1777
            archive.addfile(directory)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        roots_path = Path(self.tmpdir.name)
        self.assertEqual(stat.S_IMODE((roots_path / "setuid-file").stat().st_mode), 0o4751)
        self.assertEqual(
            stat.S_IMODE((roots_path / "sticky-directory").stat().st_mode), 0o1777
        )

    def test_install_tarball_uses_numeric_owner_and_containment_only_filter(self):
        archive_path = self._archive_with_member("file")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(tarfile.TarFile, "extractall", autospec=True) as extract:
                with mock.patch.object(image.os, "rename", wraps=os.rename) as rename:
                    image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        kwargs = extract.call_args.kwargs
        self.assertIs(kwargs.get("numeric_owner"), True)
        containment_filter = kwargs["filter"]
        self.assertTrue(callable(containment_filter))
        member = tarfile.TarInfo("setuid-file")
        member.mode = 0o4751
        self.assertIs(containment_filter(member, self.tmpdir.name), member)
        self.assertEqual(member.mode, 0o4751)
        with self.assertRaises(tarfile.TarError):
            containment_filter(tarfile.TarInfo("../escape"), self.tmpdir.name)
        staging_path = Path(extract.call_args.args[1])
        backup_path = next(
            Path(call.args[1]).parent
            for call in rename.call_args_list
            if Path(call.args[1]).parent.name.startswith(".regicide-backup-")
        )
        for container_name in (staging_path.name, backup_path.name):
            with self.assertRaises(tarfile.TarError):
                containment_filter(
                    tarfile.TarInfo(f"{container_name}/file"), self.tmpdir.name
                )

    def test_install_tarball_preserves_destination_root_metadata(self):
        roots_path = Path(self.tmpdir.name)
        archive_path = self._archive_with_member("file")
        roots_path.chmod(0o755)
        os.utime(
            roots_path,
            ns=(1_600_000_000_000_000_000, 1_600_000_001_000_000_000),
        )
        original = roots_path.stat()
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        installed = roots_path.stat()
        self.assertEqual(stat.S_IMODE(installed.st_mode), 0o755)
        self.assertEqual((installed.st_uid, installed.st_gid), (original.st_uid, original.st_gid))
        self.assertEqual(installed.st_atime_ns, original.st_atime_ns)
        self.assertEqual(installed.st_mtime_ns, original.st_mtime_ns)
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
        self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])

    def test_install_tarball_rename_failure_rolls_back_installed_entries(self):
        roots_path = Path(self.tmpdir.name)
        canonical_roots_path = roots_path.resolve()
        (roots_path / "existing").write_text("keep")
        archive_path = image.CACHE_DIR / "rename-failure.tar"
        with tarfile.open(archive_path, "w") as archive:
            for name in ("new-one", "new-two"):
                payload = b"content"
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
        real_rename = os.rename
        moved_new_entries = 0
        rename_paths = []

        def fail_second_new_entry(source, destination):
            nonlocal moved_new_entries
            rename_paths.append((Path(source), Path(destination)))
            source_path = Path(source)
            if (
                source_path.parent.name.startswith(".regicide-image-")
                and Path(destination).parent == canonical_roots_path
            ):
                moved_new_entries += 1
                if moved_new_entries == 2:
                    raise OSError("injected primary rename failure")
            return real_rename(source, destination)

        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(image.os, "rename", side_effect=fail_second_new_entry):
                with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
                    with self.assertRaises(SystemExit):
                        image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertIn("injected primary rename failure", mock_die.call_args.args[0])
        self.assertEqual((roots_path / "existing").read_text(), "keep")
        self.assertFalse((roots_path / "new-one").exists())
        self.assertFalse((roots_path / "new-two").exists())
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
        self.assertEqual(list(roots_path.glob(".regicide-backup-*")), [])
        self.assertTrue(rename_paths)
        for source, destination in rename_paths:
            self.assertTrue(source.resolve().is_relative_to(canonical_roots_path))
            self.assertTrue(destination.resolve().is_relative_to(canonical_roots_path))

    def test_install_tarball_reports_rollback_failure_with_primary_error(self):
        roots_path = Path(self.tmpdir.name)
        canonical_roots_path = roots_path.resolve()
        (roots_path / "existing").write_text("keep")
        archive_path = image.CACHE_DIR / "rollback-failure.tar"
        with tarfile.open(archive_path, "w") as archive:
            for name in ("new-one", "new-two"):
                payload = b"content"
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
        real_rename = os.rename
        moved_new_entries = 0
        recovery_path = None

        def fail_handoff_and_rollback(source, destination):
            nonlocal moved_new_entries, recovery_path
            source_path = Path(source)
            if (
                source_path.parent.name.startswith(".regicide-image-")
                and Path(destination).parent == canonical_roots_path
            ):
                moved_new_entries += 1
                if moved_new_entries == 2:
                    raise OSError("injected primary rename failure")
            if (
                source_path.parent.name.startswith(".regicide-backup-")
                and Path(destination) == canonical_roots_path / "existing"
            ):
                recovery_path = source_path.parent
                raise OSError("injected rollback rename failure")
            return real_rename(source, destination)

        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(image.os, "rename", side_effect=fail_handoff_and_rollback):
                with mock.patch.object(rc, "die", wraps=rc.die) as mock_die:
                    with self.assertRaises(SystemExit):
                        image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        message = mock_die.call_args.args[0]
        self.assertIn("injected primary rename failure", message)
        self.assertIn("injected rollback rename failure", message)
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])
        self.assertIsNotNone(recovery_path)
        self.assertTrue(recovery_path.is_dir())
        self.assertEqual((recovery_path / "existing").read_bytes(), b"keep")
        self.assertIn(f"recovery backup retained at {recovery_path}", message)
        self.assertEqual(
            [path.resolve() for path in roots_path.glob(".regicide-backup-*")],
            [recovery_path],
        )
        shutil.rmtree(recovery_path)

    def test_install_tarball_late_traversal_leaves_destination_unchanged(self):
        roots_path = Path(self.tmpdir.name)
        (roots_path / "existing").write_text("keep")
        archive_path = image.CACHE_DIR / "late-traversal.tar"
        with tarfile.open(archive_path, "w") as archive:
            for name in ("new-file", "../escape"):
                payload = b"blocked"
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertEqual((roots_path / "existing").read_text(), "keep")
        self.assertFalse((roots_path / "new-file").exists())
        self.assertFalse((roots_path.parent / "escape").exists())
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])

    def test_install_tarball_late_extraction_error_leaves_destination_unchanged(self):
        roots_path = Path(self.tmpdir.name)
        (roots_path / "existing").write_text("keep")
        archive_path = image.CACHE_DIR / "late-error.tar"
        with tarfile.open(archive_path, "w") as archive:
            for name in ("new-file", "blocked", "blocked/child"):
                payload = b"content"
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertEqual((roots_path / "existing").read_text(), "keep")
        self.assertFalse((roots_path / "new-file").exists())
        self.assertFalse((roots_path / "blocked").exists())
        self.assertEqual(list(roots_path.glob(".regicide-image-*")), [])

    def test_install_tarball_extracts_xz_tarball(self):
        roots_mount = self.tmpdir.name
        image_file = image.CACHE_DIR / "release.tar.xz"
        payload = b"image payload"
        with tarfile.open(image_file, "w:xz") as archive:
            member = tarfile.TarInfo("etc/regicide-release")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            image.install_tarball(image_file, roots_mount, reseed=False)
        self.assertEqual((Path(roots_mount) / "etc/regicide-release").read_bytes(), payload)

    def test_install_tarball_runs_seed_script_when_present(self):
        roots_mount = self.tmpdir.name
        seed_script = os.path.join(
            roots_mount, "usr", "lib", "regicide-update", "seed-overlays.sh"
        )
        image_file = image.CACHE_DIR / "release.tar"
        payload = b"image payload"
        with tarfile.open(image_file, "w") as archive:
            for name, data in (
                ("etc/regicide-release", payload),
                ("usr/lib/regicide-update/seed-overlays.sh", b""),
            ):
                member = tarfile.TarInfo(name)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with mock.patch.object(rc, "execute", wraps=rc.execute) as mock_execute:
                image.install_tarball(image_file, roots_mount, reseed=True)
        self.assertEqual((Path(roots_mount) / "etc/regicide-release").read_bytes(), payload)
        seed_script_real = str(Path(seed_script).resolve())
        mock_execute.assert_any_call("bash", [seed_script_real, str(Path(roots_mount).resolve()), "/overlay"])


if __name__ == "__main__":
    unittest.main()
