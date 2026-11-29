import sys
import tempfile
import unittest
from pathlib import Path


ASSETS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ASSETS_DIR))
import run_eval


class EvaluationReportTests(unittest.TestCase):
    def test_report_states_local_scope_and_omits_unrun_baselines(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_json, old_md = run_eval.REPORT_JSON, run_eval.REPORT_MD
            try:
                run_eval.REPORT_JSON = Path(tmpdir) / 'report.json'
                run_eval.REPORT_MD = Path(tmpdir) / 'report.md'
                report = run_eval.evaluate_all()
                summary = report['summary']
                self.assertEqual(summary['total_cases'], 50)
                self.assertEqual(summary['local_passed'], 50)
                self.assertEqual(summary['scope']['agentarts_invoked'], False)
                self.assertEqual(summary['scope']['maas_invoked'], False)
                self.assertEqual(summary['scope']['physical_devices'], False)
                self.assertNotIn('static_scene_pass_rate_pct', summary)
                self.assertNotIn('unconstrained_llm_pass_rate_pct', summary)
                markdown = run_eval.REPORT_MD.read_text(encoding='utf-8')
                self.assertIn('本地', markdown)
                self.assertIn('没有运行真实静态场景或大模型基线', markdown)
                self.assertNotIn('| 基线 A', markdown)
                self.assertNotIn('| 基线 B', markdown)
            finally:
                run_eval.REPORT_JSON, run_eval.REPORT_MD = old_json, old_md


if __name__ == '__main__':
    unittest.main()
