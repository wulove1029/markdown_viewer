# Packaged Watchdog verification

`CHANGELOG.md` still lists four packaged Watchdog cases that were never run on
a real installer:

1. Clean Windows without Python
2. Changing the Watchdog port in a packaged build
3. Admin install / upgrade / uninstall
4. SSH remote monitoring from the bundled Watchdog

## Script

```powershell
powershell -ExecutionPolicy Bypass -File tools\verify_packaged_watchdog.ps1 `
  -Installer installer_output\MarkdownViewer_Setup_v1.40.0.exe `
  -OldInstaller C:\old\MarkdownViewer_Setup_v1.39.3.exe `
  -Scenario all `
  -ReportDir tmp\watchdog-verify `
  -AiwatchHome tmp\watchdog-verify\aiwatch-home
```

Parameters:

| Parameter | Purpose |
|---|---|
| `-Installer` | Current setup executable (required) |
| `-OldInstaller` | Previous setup used by the upgrade path |
| `-Scenario` | `clean`, `port`, `install`, `ssh`, or `all` |
| `-ReportDir` | Folder for `report.json` and `report.md` |
| `-AiwatchHome` | Isolated Watchdog data directory (`AIWATCH_HOME`) |
| `-SshHost` | Optional SSH alias; otherwise `remotes.json` in `-AiwatchHome` |
| `-Port` | Alternate port for the port scenario (default 18787) |

Silent install needs an elevated PowerShell because `installer.iss` sets
`PrivilegesRequired=admin`. The script writes reports even when a scenario
fails, then exits 1.

The SSH scenario is skipped unless `-SshHost` or `remotes.json` is present.
The remote machine must already accept key-based SSH and have the Watchdog
scanner files.

## Windows Sandbox

1. Enable Windows Sandbox.
2. Copy `tools/verify_packaged_watchdog.wsb.template` to a `.wsb` file.
3. Put the installer and `verify_packaged_watchdog.ps1` in one host folder and
   point `HOST_PAYLOAD` at it. Rename the installer to
   `MarkdownViewer_Setup.exe`, or edit the logon command.
4. Point `HOST_REPORT` at an empty host folder.
5. Open the `.wsb` file. The sandbox starts, runs `-Scenario all`, and writes
   reports to the mapped report folder.

Windows Sandbox is a clean image, so it is the intended environment for the
"no Python" scenario.
