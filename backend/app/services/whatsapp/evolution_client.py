"""کلاینت Evolution API v2 (متن‌باز، روی Docker) برای ارسال پیام و فایل اکسل واتساپ.

مسیرهای Evolution API v2:
  GET    /instance/connectionState/{instance}
  GET    /instance/fetchInstances?instanceName={instance}
  POST   /instance/create
  GET    /instance/connect/{instance}
  DELETE /instance/logout/{instance}
  POST   /chat/whatsappNumbers/{instance}
  POST   /message/sendText/{instance}
  POST   /message/sendMedia/{instance}
"""

from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.core.config import settings
from app.services.whatsapp.waha_client import XLSX_MIME, WahaClient, WahaError, normalize_mobile

GatewayError = WahaError
QR_CACHE_SECONDS = 35
_qr_lock = threading.Lock()
_qr_cache: dict[str, tuple[float, dict[str, Any]]] = {}

_STATE_MAP = {
    "open": "WORKING",
    "connecting": "SCAN_QR_CODE",
    "close": "STOPPED",
    "closed": "STOPPED",
}


def _extract_qr(res: Any) -> dict[str, Any]:
    if not isinstance(res, dict):
        return {"mimetype": "image/png", "data": "", "pairingCode": None}
    qr_obj = res.get("qrcode") if isinstance(res.get("qrcode"), dict) else {}
    b64 = str(res.get("base64") or qr_obj.get("base64") or "")
    if "," in b64 and b64.startswith("data:"):
        b64 = b64.split(",", 1)[1]
    pairing = res.get("pairingCode") or qr_obj.get("pairingCode")
    return {"mimetype": "image/png", "data": b64, "pairingCode": pairing}


class EvolutionClient:
    """کلاینت HTTP سبک برای Evolution API v2 بدون وابستگی اضافه (فقط urllib)."""

    supports_file_fallback = False
    can_skip_exists_for_known = True

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        instance: str | None = None,
        timeout: int = 60,
    ):
        self.base_url = (base_url or settings.evolution_url).rstrip("/")
        self.api_key = settings.evolution_api_key if api_key is None else api_key
        self.instance = instance or settings.evolution_instance
        self.timeout = timeout

    def _inst(self) -> str:
        return urllib.parse.quote(self.instance, safe="")

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None, accept: str = "application/json") -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method)
        req.add_header("Accept", accept)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("apikey", self.api_key)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise WahaError(f"Evolution {exc.code}: {detail}", exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise WahaError(f"Evolution در دسترس نیست ({self.base_url}): {exc}") from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return raw.decode("utf-8", "replace")

    def _cache_key(self) -> str:
        return f"{self.base_url}|{self.instance}"

    def _clear_qr_cache(self) -> None:
        with _qr_lock:
            _qr_cache.pop(self._cache_key(), None)

    def _set_qr_cache(self, qr_data: dict[str, Any]) -> None:
        if qr_data.get("data"):
            with _qr_lock:
                _qr_cache[self._cache_key()] = (time.monotonic(), qr_data)

    # ---------- نشست ----------
    def session_info(self) -> dict[str, Any] | None:
        try:
            res = self._call("GET", f"/instance/connectionState/{self._inst()}")
        except WahaError as exc:
            if exc.status == 404:
                return None
            raise
        if not isinstance(res, dict):
            return None
        inst = res.get("instance") if isinstance(res.get("instance"), dict) else res
        raw_state = str(inst.get("state") or res.get("state") or "").lower()
        status = _STATE_MAP.get(raw_state, raw_state.upper() or "NOT_CREATED")
        out: dict[str, Any] = {"status": status, "raw_state": raw_state, "instance": self.instance}
        if status == "WORKING":
            self._clear_qr_cache()
            try:
                rows = self._call("GET", f"/instance/fetchInstances?instanceName={self._inst()}")
                if isinstance(rows, list) and rows:
                    r0 = rows[0] if isinstance(rows[0], dict) else {}
                    owner = r0.get("ownerJid") or (r0.get("instance") or {}).get("owner")
                    if owner:
                        out["me"] = {"id": owner}
            except WahaError:
                pass
        return out

    def start_session(self) -> Any:
        info = self.session_info()
        if info is not None and info.get("status") == "STOPPED":
            self.delete_instance()
            time.sleep(1.5)
            info = None
        if info is None:
            res = self._call(
                "POST",
                "/instance/create",
                {"instanceName": self.instance, "integration": "WHATSAPP-BAILEYS", "qrcode": True},
            )
            self._set_qr_cache(_extract_qr(res))
            return res
        res = self._call("GET", f"/instance/connect/{self._inst()}")
        self._set_qr_cache(_extract_qr(res))
        return res

    def logout(self) -> Any:
        self._clear_qr_cache()
        return self._call("DELETE", f"/instance/logout/{self._inst()}")

    def delete_instance(self) -> Any:
        self._clear_qr_cache()
        try:
            return self._call("DELETE", f"/instance/delete/{self._inst()}")
        except WahaError as exc:
            if exc.status == 404:
                return None
            raise

    def qr(self, force: bool = False) -> dict[str, Any]:
        """{"mimetype": "image/png", "data": "<base64>"} — از کش ۳۵ ثانیه‌ای برای جلوگیری از سوکت تکراری استفاده می‌کند."""
        if not force:
            with _qr_lock:
                entry = _qr_cache.get(self._cache_key())
                if entry and (time.monotonic() - entry[0]) < QR_CACHE_SECONDS and entry[1].get("data"):
                    return entry[1]
        res = self._call("GET", f"/instance/connect/{self._inst()}")
        parsed = _extract_qr(res)
        self._set_qr_cache(parsed)
        return parsed

    # ---------- ارسال ----------
    def known_chat_id(self, phone: str) -> str:
        clean = normalize_mobile(phone) or str(phone)
        return f"{clean}@s.whatsapp.net"

    def check_exists(self, phone: str) -> str | None:
        """بررسی ثبت‌نام شماره روی واتساپ و برگرداندن شماره/JID قابل ارسال."""
        clean = normalize_mobile(phone) or str(phone)
        res = self._call("POST", f"/chat/whatsappNumbers/{self._inst()}", {"numbers": [clean]})
        if not isinstance(res, list):
            return None
        for row in res:
            if isinstance(row, dict) and row.get("exists"):
                return str(row.get("jid") or row.get("number") or clean)
        return None

    def send_text(self, to_chat_id: str, text: str) -> Any:
        return self._call("POST", f"/message/sendText/{self._inst()}", {"number": to_chat_id, "text": text})

    def send_file(
        self,
        to_chat_id: str,
        content: bytes,
        filename: str,
        caption: str = "",
        mimetype: str = XLSX_MIME,
    ) -> Any:
        return self._call(
            "POST",
            f"/message/sendMedia/{self._inst()}",
            {
                "number": to_chat_id,
                "mediatype": "document",
                "mimetype": mimetype,
                "fileName": filename,
                "caption": caption,
                "media": base64.b64encode(content).decode("ascii"),
            },
        )

    def update_profile_name(self, name: str) -> Any:
        """تنظیم نام نمایشی پروفایل واتساپ (مثلاً exirkadus) روی نشست فعال."""
        return self._call("POST", f"/chat/updateProfileName/{self._inst()}", {"name": name})


def get_client(timeout: int = 60) -> EvolutionClient | WahaClient:
    """ساخت کلاینت درگاه فعال بر اساس تنظیم WHATSAPP_PROVIDER (پیش‌فرض: Evolution API)."""
    provider = (settings.whatsapp_provider or "evolution").strip().lower()
    if provider == "waha":
        return WahaClient(timeout=timeout)
    return EvolutionClient(timeout=timeout)
