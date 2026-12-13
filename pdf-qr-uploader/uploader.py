"""Core upload, URL verification, configuration, and QR generation logic."""

from __future__ import annotations

import ftplib
import hashlib
import http.cookiejar
import io
import json
import os
import posixpath
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import paramiko
import qrcode
import qrcode.constants
import qrcode.image.svg
from PIL import Image

Protocol = Literal["WordPress", "FTP", "FTPS", "SFTP"]


@dataclass
class ServerConfig:
    """Connection and URL configuration for uploading PDFs."""

    protocol: Protocol = "WordPress"
    host: str = "https://exirkadus.co"
    port: int = 443
    username: str = ""
    password: str = ""
    remote_dir: str = "/public_html/cards"
    base_url: str = "https://exirkadus.co"


def get_config_path() -> Path:
    """Return the per-user config file path under %APPDATA%."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata)
    else:
        base = Path.home() / ".config"
    return base / "KadusPdfQrUploader" / "config.json"


def load_config() -> ServerConfig:
    """Load saved configuration from %APPDATA%, falling back to defaults."""
    path = get_config_path()
    if not path.is_file():
        return ServerConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        defaults = ServerConfig()
        protocol = raw.get("protocol", defaults.protocol)
        if protocol not in ("WordPress", "FTP", "FTPS", "SFTP"):
            protocol = defaults.protocol
        port_raw = raw.get("port", defaults.port)
        try:
            port = int(port_raw)
        except (TypeError, ValueError):
            if protocol == "WordPress":
                port = 443
            elif protocol == "SFTP":
                port = 22
            else:
                port = 21
        return ServerConfig(
            protocol=protocol,
            host=str(raw.get("host", defaults.host)),
            port=port,
            username=str(raw.get("username", defaults.username)),
            password=str(raw.get("password", defaults.password)),
            remote_dir=str(raw.get("remote_dir", defaults.remote_dir)),
            base_url=str(raw.get("base_url", defaults.base_url)),
        )
    except Exception:
        return ServerConfig()


def save_config(cfg: ServerConfig) -> Path:
    """Persist configuration as JSON to %APPDATA%."""
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(asdict(cfg), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def sanitize_filename(filename: str) -> str:
    """Normalize a PDF filename to a clean lowercase ASCII hyphenated .pdf name.

    If the stem contains no ASCII letters or digits, returns
    ``document-<8-char-hash>.pdf``.
    """
    base_name = os.path.basename(filename.strip())
    stem, ext = os.path.splitext(base_name)
    if ext.lower() != ".pdf":
        stem = base_name if not ext else stem

    ascii_only = stem.encode("ascii", errors="ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    if not slug:
        digest = hashlib.sha256(base_name.encode("utf-8")).hexdigest()[:8]
        slug = f"document-{digest}"
    return f"{slug}.pdf"


def build_public_url(base_url: str, remote_filename: str) -> str:
    """Join base_url and URL-encoded remote_filename without double slashes."""
    clean_base = base_url.strip().rstrip("/")
    clean_name = remote_filename.strip().lstrip("/")
    encoded_name = urllib.parse.quote(clean_name, safe="")
    if not clean_base:
        return encoded_name
    return f"{clean_base}/{encoded_name}"


def _normalize_remote_dir(remote_dir: str) -> str:
    cleaned = remote_dir.strip().replace("\\", "/")
    if not cleaned:
        return "/"
    return posixpath.normpath(cleaned)


def _open_ftp(cfg: ServerConfig) -> ftplib.FTP:
    if cfg.protocol == "FTPS":
        client: ftplib.FTP = ftplib.FTP_TLS(timeout=15)
        client.connect(cfg.host.strip(), int(cfg.port))
        client.login(cfg.username.strip(), cfg.password)
        client.prot_p()
        return client
    client = ftplib.FTP(timeout=15)
    client.connect(cfg.host.strip(), int(cfg.port))
    client.login(cfg.username.strip(), cfg.password)
    return client


def _ensure_ftp_dir(ftp: ftplib.FTP, remote_dir: str) -> None:
    norm = _normalize_remote_dir(remote_dir)
    if norm in ("/", "."):
        return
    if norm.startswith("/"):
        ftp.cwd("/")
        parts = [p for p in norm.split("/") if p]
    else:
        parts = [p for p in norm.split("/") if p]
    for part in parts:
        try:
            ftp.cwd(part)
        except ftplib.error_perm:
            ftp.mkd(part)
            ftp.cwd(part)


def _ensure_sftp_dir(sftp: paramiko.SFTPClient, remote_dir: str) -> str:
    norm = _normalize_remote_dir(remote_dir)
    if norm == "/":
        sftp.chdir("/")
        return "/"
    current = "/" if norm.startswith("/") else ""
    parts = [p for p in norm.split("/") if p]
    for part in parts:
        current = posixpath.join(current, part) if current else part
        try:
            sftp.stat(current)
        except OSError:
            sftp.mkdir(current)
    sftp.chdir(norm)
    return norm


def _validate_config(cfg: ServerConfig) -> None:
    if not cfg.host.strip():
        raise ValueError("Host / Site URL is required.")
    if not cfg.username.strip():
        raise ValueError("Username is required.")
    if cfg.protocol != "WordPress" and (int(cfg.port) <= 0 or int(cfg.port) > 65535):
        raise ValueError("Port must be between 1 and 65535.")


def _normalize_wp_site_url(host: str) -> str:
    """Normalize a WordPress host/URL into an https:// base URL without trailing slash."""
    cleaned = host.strip().rstrip("/")
    if not cleaned:
        raise ValueError("WordPress site URL is required.")
    if not re.match(r"^https?://", cleaned, flags=re.IGNORECASE):
        cleaned = f"https://{cleaned}"
    return cleaned


def _wp_login_opener(cfg: ServerConfig) -> tuple[urllib.request.OpenerDirector, str]:
    """Authenticate to WordPress wp-login.php and return (cookie_opener, site_url)."""
    site_url = _normalize_wp_site_url(cfg.host)
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]

    login_url = f"{site_url}/wp-login.php"
    with opener.open(login_url, timeout=15) as resp:
        resp.read()

    form_data = urllib.parse.urlencode(
        {
            "log": cfg.username.strip(),
            "pwd": cfg.password,
            "wp-submit": "Log In",
            "redirect_to": f"{site_url}/wp-admin/",
            "testcookie": "1",
        }
    ).encode("utf-8")
    with opener.open(login_url, data=form_data, timeout=20) as resp:
        final_url = resp.geturl()
        resp.read()

    has_logged_in_cookie = any(c.name.startswith("wordpress_logged_in_") for c in cj)
    if "/wp-admin" not in final_url and not has_logged_in_cookie:
        raise PermissionError("WordPress login failed. Check username/password.")
    return opener, site_url


def _extract_wp_upload_nonce(html: str) -> str:
    """Extract the plupload/media upload _wpnonce from media-new.php HTML."""
    m = re.search(r'"_wpnonce"\s*:\s*"([a-f0-9]+)"', html)
    if m:
        return m.group(1)
    m = re.search(r'name="_wpnonce"\s+value="([a-f0-9]+)"', html)
    if m:
        return m.group(1)
    raise RuntimeError("Could not find WordPress media upload nonce on media-new.php.")


def _build_multipart_body(
    fields: dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str = "application/pdf",
) -> tuple[bytes, str]:
    """Build a multipart/form-data payload and return (body_bytes, content_type_header)."""
    boundary = f"----KadusBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, val in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{val}\r\n"
            ).encode("utf-8")
        )
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def test_connection(cfg: ServerConfig) -> str:
    """Verify login and remote directory access without modifying files."""
    _validate_config(cfg)
    if cfg.protocol == "WordPress":
        opener, site_url = _wp_login_opener(cfg)
        with opener.open(f"{site_url}/wp-admin/media-new.php", timeout=15) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise RuntimeError(f"WordPress media-new.php returned HTTP {status}.")
            html = resp.read().decode("utf-8", errors="ignore")
        _extract_wp_upload_nonce(html)
        return f"Connected (WordPress) to {site_url} — Media Library ready."

    remote_dir = _normalize_remote_dir(cfg.remote_dir)

    if cfg.protocol in ("FTP", "FTPS"):
        ftp = _open_ftp(cfg)
        try:
            if remote_dir not in ("/", "."):
                try:
                    ftp.cwd(remote_dir)
                    return f"Connected ({cfg.protocol}) and found '{remote_dir}'."
                except ftplib.error_perm:
                    return (
                        f"Connected ({cfg.protocol}), but '{remote_dir}' does not exist yet "
                        "(it will be created on upload)."
                    )
            return f"Connected ({cfg.protocol}) to '{ftp.pwd()}'."
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()

    if cfg.protocol == "SFTP":
        transport = paramiko.Transport((cfg.host.strip(), int(cfg.port)))
        try:
            transport.connect(username=cfg.username.strip(), password=cfg.password)
            sftp = paramiko.SFTPClient.from_transport(transport)
            try:
                try:
                    sftp.stat(remote_dir)
                    return f"Connected (SFTP) and found '{remote_dir}'."
                except OSError:
                    return (
                        f"Connected (SFTP), but '{remote_dir}' does not exist yet "
                        "(it will be created on upload)."
                    )
            finally:
                sftp.close()
        finally:
            transport.close()

    raise ValueError(f"Unsupported protocol: {cfg.protocol}")


def upload_pdf(cfg: ServerConfig, local_path: str, remote_filename: str) -> str:
    """Upload a local PDF file to the configured server and return its public URL."""
    _validate_config(cfg)
    src = Path(local_path)
    if not src.is_file():
        raise FileNotFoundError(f"PDF file not found: {local_path}")
    if src.suffix.lower() != ".pdf":
        raise ValueError("Selected file must be a .pdf file.")

    target_name = sanitize_filename(remote_filename or src.name)
    if cfg.protocol == "WordPress":
        opener, site_url = _wp_login_opener(cfg)
        with opener.open(f"{site_url}/wp-admin/media-new.php", timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        nonce = _extract_wp_upload_nonce(html)

        body, content_type_hdr = _build_multipart_body(
            fields={
                "name": target_name,
                "action": "upload-attachment",
                "_wpnonce": nonce,
            },
            file_field="async-upload",
            filename=target_name,
            file_bytes=src.read_bytes(),
            content_type="application/pdf",
        )
        req = urllib.request.Request(
            f"{site_url}/wp-admin/async-upload.php",
            data=body,
            headers={
                "Content-Type": content_type_hdr,
                "Content-Length": str(len(body)),
            },
            method="POST",
        )
        with opener.open(req, timeout=60) as resp:
            raw_json = resp.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"WordPress async-upload.php returned non-JSON response: {raw_json[:200]}"
            ) from exc

        if not payload.get("success"):
            err_msg = payload.get("data", {}).get("message") or raw_json[:200]
            raise RuntimeError(f"WordPress upload failed: {err_msg}")
        uploaded_url = payload.get("data", {}).get("url")
        if not uploaded_url:
            raise RuntimeError("WordPress upload succeeded but response did not contain data.url.")
        return str(uploaded_url)

    remote_dir = _normalize_remote_dir(cfg.remote_dir)

    if cfg.protocol in ("FTP", "FTPS"):
        ftp = _open_ftp(cfg)
        try:
            _ensure_ftp_dir(ftp, remote_dir)
            with src.open("rb") as fh:
                ftp.storbinary(f"STOR {target_name}", fh)
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()
        return build_public_url(cfg.base_url, target_name)

    if cfg.protocol == "SFTP":
        transport = paramiko.Transport((cfg.host.strip(), int(cfg.port)))
        try:
            transport.connect(username=cfg.username.strip(), password=cfg.password)
            sftp = paramiko.SFTPClient.from_transport(transport)
            try:
                target_dir = _ensure_sftp_dir(sftp, remote_dir)
                remote_path = posixpath.join(target_dir, target_name)
                sftp.put(str(src), remote_path)
            finally:
                sftp.close()
        finally:
            transport.close()
        return build_public_url(cfg.base_url, target_name)

    raise ValueError(f"Unsupported protocol: {cfg.protocol}")


def verify_public_url(url: str, timeout: int = 8) -> tuple[bool, str]:
    """Check whether the uploaded PDF URL is publicly reachable (HTTP 200)."""
    headers = {"User-Agent": "KadusPdfQrUploader/1.0"}

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = getattr(resp, "status", 200)
                if 200 <= code < 300:
                    return True, f"Public URL verified (HTTP {code})."
                return False, f"Public URL returned HTTP {code}."
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code == 405:
                continue
            if exc.code == 404:
                return (
                    False,
                    "Public URL returned HTTP 404. Check that Remote Folder maps to Public Base URL.",
                )
            return False, f"Public URL check returned HTTP {exc.code}."
        except urllib.error.URLError as exc:
            return False, f"Could not reach public URL: {exc.reason}"
        except Exception as exc:
            return False, f"URL verification error: {exc}"

    return False, "Could not verify public URL."


def _build_qr(url: str) -> qrcode.QRCode:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=12,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)
    return qr


def generate_qr_png(url: str, size_px: int = 1200) -> bytes:
    """Generate a high-error-correction print-ready PNG QR code."""
    qr = _build_qr(url)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    resized = img.resize((size_px, size_px), Image.Resampling.NEAREST)
    buf = io.BytesIO()
    resized.save(buf, format="PNG")
    return buf.getvalue()


def generate_qr_svg(url: str) -> bytes:
    """Generate a vector SVG QR code for lossless print scaling."""
    qr = _build_qr(url)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()
