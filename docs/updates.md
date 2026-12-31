# Update Solar Sentinel

[Setup](setup.md) · [Troubleshooting](troubleshooting.md) · [Release history](https://github.com/bracebishop-cell/Solar-Sentinel/releases)

## Before updating

Read the release notes and save a Home Assistant backup. Check the minimum Core version in [hacs.json](../hacs.json). Keep the existing configuration entry so that entity assignments and history remain available.

## Marketplace or HACS

Open Solar Sentinel in the same manager you used for installation. Select the stable update, restart Home Assistant and reopen the app. Confirm that the integration loaded under **Settings → Devices & services**.

## Manual installation

Download the versioned integration ZIP and its matching `.sha256` file from the same release. On Linux, run `sha256sum -c <filename>.zip.sha256` next to the ZIP. On Windows, compare `Get-FileHash .\<filename>.zip -Algorithm SHA256` with the checksum file. Replace the entire `custom_components/solar_sentinel` folder in the configuration directory with the extracted folder. Restart Home Assistant. Do not mix manual and managed installations.

## Rollback and removal

If setup fails, save the redacted error before restarting. Restore the previous version using the same installation method. If stored data was migrated, restore the matching backup. To uninstall, first review dependent automations, then remove the integration entry and its installed files. Restart Home Assistant.
