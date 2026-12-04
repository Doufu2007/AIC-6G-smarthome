import json
import sys
import tempfile
import unittest
from pathlib import Path


ASSETS_DIR = Path(__file__).resolve().parents[1]
if str(ASSETS_DIR) not in sys.path:
    sys.path.insert(0, str(ASSETS_DIR))

import capture_evidence
import run_ablation


class AblationAndEvidenceTests(unittest.TestCase):
    def test_real_code_ablation_reports_honest_local_scope_and_positive_delta(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_json, old_md = run_ablation.ABLATION_JSON, run_ablation.ABLATION_MD
            try:
                run_ablation.ABLATION_JSON = Path(tmpdir) / 'ablation.json'
                run_ablation.ABLATION_MD = Path(tmpdir) / 'ablation.md'
                report = run_ablation.run_ablation()
                summary = report['summary']
                self.assertEqual(summary['total_cases'], 50)
                self.assertEqual(summary['upgraded_v11_1_passed'], 50)
                self.assertGreater(summary['delta_cases'], 0)
                self.assertEqual(summary['scope']['agentarts_invoked'], False)
                self.assertEqual(summary['scope']['maas_invoked'], False)
                self.assertEqual(summary['scope']['physical_devices'], False)
                md = run_ablation.ABLATION_MD.read_text(encoding='utf-8')
                self.assertIn('未调用华为云 AgentArts/MaaS', md)
            finally:
                run_ablation.ABLATION_JSON, run_ablation.ABLATION_MD = old_json, old_md

    def test_local_evidence_bundle_passes_all_six_scenarios_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle = capture_evidence.capture_local()
            self.assertTrue(bundle['all_passed'])
            self.assertEqual(len(bundle['scenarios']), 6)
            self.assertFalse(bundle['agentarts_invoked'])
            self.assertFalse(bundle['physical_devices'])
            self.assertEqual(bundle['mcp_security_posture']['actuator_execution_tools'], 0)
            json_path, md_path = capture_evidence.write_bundle(bundle, Path(tmpdir))
            raw_text = json_path.read_text(encoding='utf-8') + md_path.read_text(encoding='utf-8')
            self.assertNotIn('evidence-local-operator', raw_text)
            self.assertNotIn('evidence-local-tool', raw_text)
            parsed = json.loads(json_path.read_text(encoding='utf-8'))
            self.assertTrue(parsed['all_passed'])

    def test_live_capture_rejects_remote_http(self):
        with self.assertRaises(ValueError):
            capture_evidence.capture_live('http://example.com', 'op-key')


if __name__ == '__main__':
    unittest.main()
