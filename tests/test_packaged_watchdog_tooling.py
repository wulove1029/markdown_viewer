"""Static checks for the packaged Watchdog verification tooling."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "verify_packaged_watchdog.ps1"
TEMPLATE = ROOT / "tools" / "verify_packaged_watchdog.wsb.template"
DOC = ROOT / "tools" / "VERIFY_PACKAGED_WATCHDOG.md"


def test_verification_script_exposes_required_parameters():
    text = SCRIPT.read_text(encoding="utf-8")
    for name in (
        "$Installer",
        "$OldInstaller",
        "$Scenario",
        "$ReportDir",
        "$AiwatchHome",
    ):
        assert name in text
    for scenario in ("clean", "port", "install", "ssh", "all"):
        assert scenario in text
    assert "report.json" in text
    assert "report.md" in text
    assert "--agent-watchdog" in text
    assert "--set-port" in text
    assert "remotes.json" in text


def test_sandbox_template_maps_payload_and_report():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "HOST_PAYLOAD" in text
    assert "HOST_REPORT" in text
    assert "verify_packaged_watchdog.ps1" in text
    assert "<Networking>Enable</Networking>" in text


def test_usage_doc_covers_four_scenarios():
    text = DOC.read_text(encoding="utf-8")
    assert "without Python" in text
    assert "port" in text
    assert "upgrade" in text
    assert "SSH" in text
