"""Temporary SmartLife / Tuya App QR-code login for local key & datamodel retrieval.

The cloud session token is kept strictly in memory during setup and discarded
immediately after fetching device metadata. Runtime device control remains 100% local.
"""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    CATEGORY_SOCKETS,
    PROTOCOL_AUTO,
    TUYA_SHARING_CLIENT_ID,
    TUYA_SHARING_SCHEMA,
)

_LOGGER = logging.getLogger(__name__)


def parse_datamodel_response(response: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract local-capable DP metadata from Tuya's /v1.0/m/life/devices/{id}/status response."""
    if not isinstance(response, dict):
        return []
    payload = response.get("result") if isinstance(response.get("result"), dict) else response
    dtos = payload.get("dpStatusRelationDTOS")
    if not isinstance(dtos, list):
        return []

    parsed: list[dict[str, Any]] = []
    for entry in dtos:
        if not isinstance(entry, dict):
            continue
        if not entry.get("supportLocal", True):
            continue
        dp_id = entry.get("dpId")
        dp_code = entry.get("dpCode")
        if dp_id is None:
            continue
        parsed.append(
            {
                "id": str(dp_id),
                "name": str(dp_code or ""),
                "type": str(entry.get("valueType") or ""),
                "format": entry.get("valueDesc") or "",
                "enumMap": entry.get("enumMappingMap") or {},
            }
        )
    return parsed


class TuyaQRCloudClient:
    """Ephemeral Tuya/SmartLife App QR-code client using tuya-device-sharing-sdk."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the ephemeral QR login client."""
        self._hass = hass
        self._user_code: str | None = None
        self._qr_token: str | None = None
        self._auth: dict[str, Any] = {}
        self.last_error: str | None = None
        self._login_control = None

    def _ensure_sdk(self):
        """Import tuya_sharing lazily so the integration still loads if SDK is absent."""
        try:
            from tuya_sharing import LoginControl, Manager, SharingTokenListener
        except ImportError as err:
            raise RuntimeError(
                "Das Paket 'tuya-device-sharing-sdk' ist nicht installiert."
            ) from err
        return LoginControl, Manager, SharingTokenListener

    async def async_get_qr_code(self, user_code: str | None = None) -> str | None:
        """Request a QR login token for the given SmartLife/Tuya App user code."""
        code = (user_code or self._user_code or "").strip()
        if not code:
            self.last_error = "Bitte einen gültigen Benutzercode eingeben."
            return None

        LoginControl, _, _ = self._ensure_sdk()
        if self._login_control is None:
            self._login_control = LoginControl()

        response = await self._hass.async_add_executor_job(
            self._login_control.qr_code,
            TUYA_SHARING_CLIENT_ID,
            TUYA_SHARING_SCHEMA,
            code,
        )
        if isinstance(response, dict) and response.get("success"):
            result = response.get("result") or {}
            qr_token = result.get("qrcode")
            if qr_token:
                self._user_code = code
                self._qr_token = str(qr_token)
                self.last_error = None
                return self._qr_token

        self.last_error = str(
            (response or {}).get("msg") or "QR-Code konnte nicht erzeugt werden."
        )
        _LOGGER.warning("Tuya QR code request failed: %s", response)
        return None

    async def async_login(self) -> bool:
        """Check whether the user has confirmed the QR login in the SmartLife/Tuya app."""
        if not self._user_code or not self._qr_token or self._login_control is None:
            self.last_error = "Kein aktiver QR-Code vorhanden."
            return False

        success, info = await self._hass.async_add_executor_job(
            self._login_control.login_result,
            self._qr_token,
            TUYA_SHARING_CLIENT_ID,
            self._user_code,
        )
        if success and isinstance(info, dict):
            self._auth = {
                "user_code": self._user_code,
                "terminal_id": info.get("terminal_id"),
                "endpoint": info.get("endpoint"),
                "token_info": {
                    "t": info.get("t"),
                    "uid": info.get("uid"),
                    "expire_time": info.get("expire_time"),
                    "access_token": info.get("access_token"),
                    "refresh_token": info.get("refresh_token"),
                },
            }
            self.last_error = None
            return True

        self.last_error = str(
            (info or {}).get("msg") if isinstance(info, dict) else "QR-Login nicht bestätigt."
        )
        _LOGGER.warning("Tuya QR login failed: %s", info)
        self._auth = {}
        return False

    async def async_get_devices(
        self,
        *,
        extract_ip_fn,
        fetch_datamodels: bool = True,
    ) -> list[dict[str, Any]]:
        """Fetch all devices with local_key and optional DP datamodel, then discard session."""
        if not self._auth:
            raise RuntimeError("Nicht authentifiziert.")

        _, Manager, SharingTokenListener = self._ensure_sdk()

        class _NoopTokenListener(SharingTokenListener):
            def update_token(self, token_info: dict[str, Any]) -> None:
                pass

        manager = Manager(
            TUYA_SHARING_CLIENT_ID,
            self._auth["user_code"],
            self._auth["terminal_id"],
            self._auth["endpoint"],
            self._auth["token_info"],
            _NoopTokenListener(),
        )

        await self._hass.async_add_executor_job(manager.update_device_cache)

        devices: list[dict[str, Any]] = []
        for dev in manager.device_map.values():
            dev_id = str(getattr(dev, "id", "") or "").strip()
            local_key = str(getattr(dev, "local_key", "") or "").strip()
            if not dev_id or not local_key:
                continue

            category = str(getattr(dev, "category", "") or "").lower().strip()
            default_name = (
                f"Tuya Steckdose {dev_id[-6:]}"
                if category in CATEGORY_SOCKETS
                else f"Tuya Lamp {dev_id[-6:]}"
            )
            name = str(getattr(dev, "name", "") or getattr(dev, "product_name", "") or default_name)
            raw_ip = str(getattr(dev, "ip", "") or "")
            ip = extract_ip_fn({"ip": raw_ip, "id": dev_id}) if raw_ip else ""
            product_id = str(getattr(dev, "product_id", "") or "")

            datamodel: list[dict[str, Any]] = []
            if fetch_datamodels:
                try:
                    resp = await self._hass.async_add_executor_job(
                        manager.customer_api.get,
                        f"/v1.0/m/life/devices/{dev_id}/status",
                    )
                    datamodel = parse_datamodel_response(resp)
                except Exception as err:
                    _LOGGER.debug("Optional datamodel fetch failed for %s: %s", dev_id, err)

            devices.append(
                {
                    "name": name,
                    "id": dev_id,
                    "key": local_key,
                    "ip": ip,
                    "version": PROTOCOL_AUTO,
                    "category": category,
                    "product_id": product_id,
                    "datamodel": datamodel,
                }
            )

        self.logout()
        return devices

    def logout(self) -> None:
        """Clear all temporary authentication data from memory."""
        self._auth = {}
        self._qr_token = None
