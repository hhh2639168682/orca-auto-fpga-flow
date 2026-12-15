"""Exercise the actual CLI and both the positive and negative RTL cases."""

import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "timing-optimization"
ICARUS = bool(shutil.which("iverilog") and shutil.which("vvp"))


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


demo = load(EXAMPLE / "run_demo.py")
verifier = load(EXAMPLE / "scripts" / "verify_sim.py")


class DemoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="fpga-flow-demo-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_end_to_end_demo_closes_timing_and_enforces_guardrails(self):
        result = demo.run_demo(self.root, mock=True, quiet=True)
        self.assertEqual(result["baseline_wns"], "-0.820")
        self.assertEqual(result["final_wns"], "0.285")
        self.assertEqual(result["final_phase"], "closed")
        self.assertNotEqual(result["baseline_commit"], result["candidate_commit"])
        self.assertEqual(result["hourly_report"]["accepted_baseline_wns_ns"], "0.285")
        self.assertEqual(result["hourly_report"]["stage"], "closed")
        self.assertEqual(result["timing_source"], "SYNTHETIC")
        self.assertTrue(result["verification"]["mock"])
        log = (self.root / "artifacts/verification/sim.log").read_text()
        self.assertNotIn("FPGA_FLOW_PASS", log)

    def test_no_implicit_fallback(self):
        with patch.object(shutil, "which", return_value=None):
            for use_vivado in (False, True):
                with self.assertRaisesRegex(RuntimeError, "Missing iverilog"):
                    demo.run_demo(self.root, use_vivado=use_vivado, quiet=True)
        with self.assertRaises(ValueError):
            demo.run_demo(self.root, mock=True, use_vivado=True, quiet=True)

    def broken_candidate(self):
        candidate = self.root / "broken"
        (candidate / "rtl").mkdir(parents=True)
        source = (EXAMPLE / "candidates/prio_encoder64_grouped.v").read_text()
        broken = source.replace("(in_valid && any_valid) ? idx_comb : 6'd0", "6'd0")
        self.assertNotEqual(source, broken)
        (candidate / "rtl/prio_encoder64.v").write_text(broken)
        return candidate

    def test_mock_rejects_modified_rtl(self):
        with self.assertRaisesRegex(ValueError, "Modified candidate"):
            verifier.verify(EXAMPLE / "project", self.broken_candidate(), self.root, mock=True)

    @unittest.skipUnless(ICARUS, "Icarus Verilog required")
    def test_iverilog_checks_both_revisions(self):
        result = demo.run_demo(self.root, quiet=True)
        self.assertEqual(result["verification"]["backend"], "iverilog")
        self.assertEqual(result["verification"]["cases"]["passed"], 152)
        self.assertEqual(result["timing_source"], "SYNTHETIC")
        self.assertTrue(result["promoted"])
        for rtl in ("baseline", "candidate"):
            src = self.root / rtl / "rtl"
            subprocess.run(["iverilog", "-g2012", "-s", "timing_top", "-tnull",
                            str(src / "timing_top.v"), str(src / "prio_encoder64.v")], check=True)

    @unittest.skipUnless(ICARUS, "Icarus Verilog required")
    def test_iverilog_rejects_constant_zero_grant(self):
        with self.assertRaisesRegex(RuntimeError, r"(?s)candidate.*RTL simulation failed.*FAIL req="):
            verifier.verify(EXAMPLE / "project", self.broken_candidate(), self.root)
