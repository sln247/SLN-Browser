import pathlib
import unittest


class InteractiveBrowserUiTests(unittest.TestCase):
    def test_agent_workspace_offers_resume_for_incomplete_runs(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('"/api/agent/history/" + encodeURIComponent(resumeFrom) + "/resume"', html)
        self.assertIn('আগের জায়গা থেকে কাজ চালিয়ে যান', html)
        self.assertIn('pendingResumeRunId = data.run_id', html)

    def test_agent_workspace_shows_approval_card_before_form_submit(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('progress.pending_confirmation', html)
        self.assertIn('"/api/agent/history/" + encodeURIComponent(started.run_id) + "/approval"', html)
        self.assertIn('অনুমোদন করে Submit', html)
        self.assertIn('প্রত্যাখ্যান', html)
        self.assertIn('Destination', html)

    def test_agent_workspace_lists_saved_runs_for_resume_after_restart(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="agentRunHistory"', html)
        self.assertIn('fetch("/api/agent/history?limit=10"', html)
        self.assertIn('pendingResumeRunId = run.id', html)
        self.assertIn('agentTaskForm.requestSubmit()', html)
        self.assertIn('loadAgentRunHistory()', html)

    def test_agent_workspace_exposes_cooperative_cancel_control(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="agentCancelButton"', html)
        self.assertIn('"/api/agent/history/" + encodeURIComponent(activeAgentRunId) + "/cancel"', html)
        self.assertIn('agentCancelRequested = true', html)
        self.assertIn('Cancel হলো cooperative', html)

    def test_agent_workspace_uses_async_run_and_live_progress_polling(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('fetch("/api/agent/start"', html)
        self.assertIn('"/api/agent/history/" + encodeURIComponent(started.run_id)', html)
        self.assertIn('setTimeout(resolve, 800)', html)
        self.assertIn('লাইভ কাজের ধাপ', html)

    def test_dataset_workspace_supports_schema_jobs_evidence_and_export(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="datasetCreateForm"', html)
        self.assertIn('id="datasetEngine"', html)
        self.assertIn('name="browser_engine"', html)
        self.assertIn('name="fields"', html)
        self.assertIn('datasetApi("/api/datasets"', html)
        self.assertIn('datasetApi("/api/datasets?limit=20"', html)
        self.assertIn('/export.csv', html)
        self.assertIn('loadDatasetList()', html)
        self.assertIn('পরবর্তী scheduler', html) if 'পরবর্তী scheduler' in html else self.assertIn('Evidence-সহ Dataset তৈরি', html)
        self.assertIn('cell.evidence', html)
        self.assertIn('Source CSV তৈরি', html)

    def test_monitor_workspace_creates_and_manages_durable_schedules(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="monitorCreateForm"', html)
        self.assertIn('name="interval_minutes"', html)
        self.assertIn('monitorApi("/api/monitors"', html)
        self.assertIn('method:"PATCH"', html)
        self.assertIn('method:"DELETE"', html)
        self.assertIn('function loadMonitorList()', html)
        self.assertIn('পরীক্ষার ইতিহাস', html)
        self.assertIn('Monitor তৈরি হয়েছে', html)

    def test_browser_page_offers_localhost_only_android_wireless_adb_pairing(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="browserAndroidAdb"', html)
        self.assertIn('id="browserAdbHost"', html)
        self.assertIn('id="browserAdbPairPort"', html)
        self.assertIn('id="browserAdbCode"', html)
        self.assertIn('id="browserAdbConnectPort"', html)
        self.assertIn('/api/browser/android-adb/status', html)
        self.assertIn('/api/browser/android-adb/connect', html)
        self.assertIn('/api/browser/android-adb/disconnect', html)
        self.assertIn('chrome://flags/#enable-command-line-on-non-rooted-devices', html)
        self.assertIn('interactive.name || "SLN Interactive · CDP"', html)
        self.assertIn('document.getElementById("browserAdbCode").value = ""', html)

    def test_browser_page_has_capability_discovery_and_real_controls(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="browserEngine"', html)
        self.assertIn('id="browserInteractiveControls"', html)
        self.assertIn('/api/browser/interactive/navigate', html)
        self.assertIn('/api/browser/interactive/type', html)
        self.assertIn('/api/browser/interactive/scroll', html)
        self.assertIn('/api/browser/interactive/screenshot', html)
        self.assertIn('/api/browser/interactive/session/', html)
        self.assertIn('browser_engine:useInteractive ? "playwright_cdp" : "local"', html)
        self.assertIn('interactive.name || "SLN Interactive · CDP"', html)
        self.assertIn('window.confirm(error.message', html)


if __name__ == "__main__":
    unittest.main()
