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
