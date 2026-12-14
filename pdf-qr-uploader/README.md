# Kadus PDF → QR Uploader

Windows desktop tool (`KadusPdfQrUploader.exe`) that uploads PDF files to WordPress (e.g. `exirkadus.co`) or via **FTP**, **FTPS**, or **SFTP**, and generates print-ready QR codes (**1200×1200 PNG** and **vector SVG**) pointing to the live PDF URL.

## Usage

1. Run `dist\KadusPdfQrUploader.exe`.
2. In **Server Settings**, choose your protocol (**WordPress**, **FTP**, **FTPS**, or **SFTP**) and enter your credentials:
   - For **WordPress**: enter your site URL (e.g. `https://exirkadus.co`) and WordPress **Username** / **Password**.
   - For **FTP / FTPS / SFTP**: enter **Host**, **Port**, **Username**, **Password**, **Remote Folder**, and **Public Base URL**.
3. Click **Test Connection** and **Save Settings** (settings are saved locally in `%APPDATA%\KadusPdfQrUploader\config.json`).
4. Click **Select PDF…** and choose your PDF (the tool automatically suggests a clean URL-safe filename).
5. Click **Upload & Generate QR**.
6. Export the QR code using **Save PNG (Print 1200×1200)** or **Save SVG (Vector)**.

## Development & Build

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
.\build_exe.ps1
```
