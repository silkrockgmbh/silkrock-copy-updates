# silkrock copy - Auto-Updates

<div align="center">

<img src="assets/SILKROCK-LOGO-PURPLE.png" alt="Silkrock Logo" width="400">

**Professional File Transfer Suite**

Fast, reliable, and verified file copying for professionals.

[![Latest Release](https://img.shields.io/github/v/release/silkrockgmbh/silkrock-copy-updates?label=Latest%20Version)](https://github.com/silkrockgmbh/silkrock-copy-updates/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/silkrockgmbh/silkrock-copy-updates/total)](https://github.com/silkrockgmbh/silkrock-copy-updates/releases)
[![License](https://img.shields.io/badge/license-Proprietary-blue)](https://silkrock.de)

</div>

---

## 📥 Download Latest Version

**[→ View All Releases and Download](https://github.com/silkrockgmbh/silkrock-copy-updates/releases/latest)**

silkrock copy runs on macOS 11 or later. Download the disk image for your Mac:

-   **Apple Silicon (M1 or later)**: the file that ends with `aarch64.dmg`
-   **Intel**: the file that ends with `x64.dmg`

The app is signed with a Developer ID and notarized by Apple. When you open it for the first time, macOS asks once whether you want to open an app from the internet: click **Open**.

---

## 🚀 What is silkrock copy?

**silkrock copy** is a professional-grade file transfer application designed for:

-   **🎬 Video Production Teams** - Copy large video files with integrity verification
-   **📸 Photographers** - Transfer photo libraries between storage devices
-   **💿 Media Professionals** - Duplicate and verify media assets
-   **🏢 IT Departments** - Reliable file deployment and backup

### Key Features

✅ **Checksum Verification** - Automatically verifies file integrity using multiple hash algorithms (MD5, SHA1, SHA256, xxHash)

✅ **Multi-Destination Copying** - Copy to multiple destinations simultaneously

✅ **Volume Detection** - Automatically detects and works with external drives

✅ **Progress Tracking** - Real-time progress with speed and ETA
✅ **MHL (ASC)** - Generate XML manifests per destination and verify against existing manifests

✅ **Error Recovery** - Intelligent retry mechanism for failed transfers

✅ **Multi-Format Reports** - Generate detailed reports in PDF, CSV, and TXT formats

✅ **Preset Management** - Save and reuse common copy configurations

✅ **Extension Filtering** - Filter files by type during copy operations

✅ **Auto-Updates** - Stay up to date automatically

---

## 🔒 Security & Privacy

-   All releases are **cryptographically signed** to ensure authenticity
-   From version 2.3.0 on the app sends error reports as codes (with your account ID while you are signed in) and usage statistics as codes and rough sizes, with their time and approximate place (from the IP address); never names, paths or pictures; one switch in the settings turns both off
-   Backups work completely offline after installation: only these reports, updates and signing in need a network

---

## 📖 Installation

1. Download the `.dmg` file for your Mac (Apple Silicon or Intel)
2. Open the `.dmg` file
3. Drag **silkrock copy** to your Applications folder

---

## 🔄 Auto-Updates

silkrock copy includes automatic update checking:

1. The app checks for updates on startup
2. Click the update button in the header to manually check
3. When an update is available, you'll see a dialog with release notes
4. Click "Update Now" to download and install automatically
5. The app will restart with the new version

All updates are downloaded from this repository and verified with cryptographic signatures.

---

## 📊 Copy Reports

silkrock copy automatically generates comprehensive reports for every copy operation.

### Available Formats

-   **PDF** - Professional formatted report with visual layout
-   **CSV** - Excel-compatible spreadsheet for data analysis
-   **TXT** - Plain text report for easy reading

### Report Contents

Each report includes:

-   **Operation Summary** - Total files, sizes, duration, success/failure counts
-   **Settings Snapshot** - Complete record of all settings used for the operation
-   **Destination Details** - Statistics for each copy destination
-   **File-Level Details** - Individual file status, checksums, and errors (in "Full" layout)
-   **Metadata** - Preset info, app version, checksum algorithm, timestamps

### CSV Format

The CSV format uses a normalized schema with a `RecordType` column:

-   **Summary** rows contain overall operation statistics
-   **Destination** rows show per-destination stats
-   **File** rows list individual file details (Full layout only)

The CSV files are optimized for Excel:

-   UTF-8 BOM encoding (automatic Excel recognition)
-   CRLF line endings (Windows standard)
-   RFC4180-compliant quoting and escaping
-   ISO-8601 timestamps, sizes in bytes, durations in milliseconds

### Finding Your Reports

Reports are saved to `~/Documents/SilkRock Reports/`.

Each copy operation creates a timestamped folder containing all selected formats plus a `manifest.json` file.

You can customize report settings in **Settings → General → Copy Reports**.

---

## 📋 System Requirements

-   macOS 11 (Big Sur) or later
-   Apple Silicon or Intel processor
-   4 GB RAM minimum
-   100 MB free disk space

---

## 🆘 Support

For technical support, feature requests, or bug reports:

-   **Website**: [https://silkrock.de](https://silkrock.de)
-   **Documentation**: See release notes for version-specific information
-   **Issues**: Check existing releases for known issues

---

## 📜 License

Copyright © 2025 Silkrock GmbH. All rights reserved.

This software is proprietary and confidential. Unauthorized copying, distribution, or use is strictly prohibited.

---

## 🏢 About Silkrock GmbH

Silkrock GmbH specializes in professional media workflow solutions. We build tools that help creative professionals work more efficiently and reliably.

Visit us at [silkrock.de](https://silkrock.de)

---

<div align="center">

**Made with ❤️ by Silkrock GmbH**

</div>
