"""Regression tests for the --run-vm-test pipeline wiring.

The VM boot test is the acceptance gate that proves a built image actually
boots (firmware, GRUB, initrd, kernel, userspace) before artifacts are signed.
These tests lock the CLI surface and the wiring so the gate cannot silently
disappear.  They parse the pipeline source; they do not start Dagger or QEMU.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PIPELINE = ROOT / "build-system" / "dagger_pipeline.py"
STAGE8 = ROOT / "build-system" / "catalyst" / "stages" / "stage8-vm-test.sh"


def _source() -> str:
    return PIPELINE.read_text()


def test_run_vm_test_flag_exists():
    src = _source()
    assert '"--run-vm-test"' in src, "--run-vm-test flag missing from pipeline"
    # It must be a boolean switch, not a value-taking option.
    flag_block = re.search(
        r'add_argument\(\s*"--run-vm-test",\s*action="store_true"', src
    )
    assert flag_block, "--run-vm-test is not a store_true flag"


def test_run_vm_test_builds_qcow2_and_runs_stage8():
    src = _source()
    # The gate must build an unencrypted QCOW2 and then invoke stage8 on it.
    assert "if args.run_vm_test:" in src, "run_vm_test branch missing"
    assert "build_qcow2_locally(" in src, "run_vm_test does not build a QCOW2"
    assert "stage8-vm-test.sh" in src, "run_vm_test does not run stage8-vm-test.sh"
    # Ordering: the QCOW2 build must precede the stage8 invocation inside the
    # branch, so a failed build cannot leave a test running against a stale image.
    branch = src.split("if args.run_vm_test:", 1)[1]
    build_at = branch.find("build_qcow2_locally(")
    stage8_at = branch.find("stage8-vm-test.sh")
    assert build_at != -1 and stage8_at != -1
    assert build_at < stage8_at, "stage8 runs before the QCOW2 is built"


def test_run_vm_test_uses_unencrypted_image():
    src = _source()
    branch = src.split("if args.run_vm_test:", 1)[1]
    # The VM test must not consume the encrypted image; it builds its own.
    assert "encrypt=False" in branch, "run_vm_test QCOW2 is not unencrypted"


def test_stage8_script_exists_and_is_executable():
    assert STAGE8.exists(), f"stage8 script missing: {STAGE8}"
    assert STAGE8.stat().st_mode & 0o111, "stage8 script is not executable"


def test_stage8_invocation_passes_image_path():
    src = _source()
    # stage8 must be called with the QCOW2 path as an argument.
    m = re.search(
        r'"\.?/?build-system/catalyst/stages/stage8-vm-test\.sh",\s*str\(qcow2_path\)',
        src,
    )
    assert m, "stage8 is not invoked with the qcow2 path argument"
