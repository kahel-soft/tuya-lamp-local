"""Conservative active LAN discovery and DHCP IP recovery for Tuya Local Direct.

Protocol 3.4/3.5 Tuya devices often remain silent unless actively queried via UDP
port 7000. This module uses tinytuya.deviceScan (which sends port 7000 discovery
probes and listens on 6666/6667) ONLY when a configured device has failed multiple
consecutive times, and verifies the new IP with the stored local_key before updating
the config entry.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from typing import Any, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
import tinytuya

from .const import (
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_PROTOCOL_VERSION,
    DOMAIN,
    PROTOCOL_AUTO,
)

_LOGGER = logging.getLogger(__name__)

RECOVERY_COOLDOWN_SECONDS = 300.0


def _is_private_lan_ip(ip_str: str | None) -> bool:
    """Return True if ip_str is a valid private/link-local IP address."""
    if not ip_str or not isinstance(ip_str, str):
        return False
    try:
        ip_obj = ipaddress.ip_address(ip_str.strip())
        return ip_obj.is_private or ip_obj.is_link_local
    except ValueError:
        return False


def _sync_active_lan_scan(want_ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Run active TinyTuya UDP scan (ports 6666, 6667, and 7000 for v3.4/v3.5)."""
    found: Any = None
    try:
        scanner_mod = getattr(tinytuya, "scanner", None)
        if scanner_mod is None:
            try:
                from tinytuya import scanner as scanner_mod  # type: ignore[no-redef]
            except Exception:
                scanner_mod = None

        if scanner_mod is not None and callable(getattr(scanner_mod, "devices", None)):
            found = scanner_mod.devices(
                verbose=False,
                scantime=7,
                color=False,
                poll=False,
                wantids=list(want_ids) if want_ids else None,
            )
        else:
            try:
                found = tinytuya.deviceScan(verbose=False, poll=False, maxretry=6)
            except TypeError:
                found = tinytuya.deviceScan(verbose=False, maxretry=6)
    except Exception as err:
        _LOGGER.debug("Active LAN scan failed: %s", err)
        return {}

    by_id: dict[str, dict[str, Any]] = {}
    if isinstance(found, dict):
        for ip, info in found.items():
            if not isinstance(info, dict):
                continue
            dev_id = str(info.get("gwId") or info.get("id") or "").strip()
            if dev_id and _is_private_lan_ip(ip):
                by_id[dev_id] = {
                    "ip": str(ip).strip(),
                    "version": str(info.get("version") or PROTOCOL_AUTO),
                    "product_key": str(info.get("productKey") or ""),
                }
    return by_id


class TuyaDHCPDiscoveryManager:
    """Event-driven DHCP IP recovery manager for offline Tuya devices."""

    def __init__(
        self,
        hass: HomeAssistant,
        validate_connection_fn: Callable[[dict[str, Any]], tuple[bool, str | None, dict[str, Any] | None]],
    ) -> None:
        """Initialize the recovery manager."""
        self._hass = hass
        self._validate_fn = validate_connection_fn
        self._last_attempt: dict[str, float] = {}
        self._pending_ids: set[str] = set()
        self._scan_task: asyncio.Task[None] | None = None

    def notify_device_offline(self, device_id: str) -> None:
        """Queue a conservative DHCP IP recovery scan for a repeatedly failing device."""
        now = time.monotonic()
        last = self._last_attempt.get(device_id)
        if last is not None and (now - last) < RECOVERY_COOLDOWN_SECONDS:
            return
        self._last_attempt[device_id] = now
        self._pending_ids.add(device_id)

        if self._scan_task is None or self._scan_task.done():
            coro = self._async_run_recovery()
            create_bg = getattr(self._hass, "async_create_background_task", None)
            if callable(create_bg):
                self._scan_task = create_bg(coro, name=f"{DOMAIN}_dhcp_recovery")
            else:
                self._scan_task = self._hass.async_create_task(coro)

    async def _async_run_recovery(self) -> None:
        """Scan LAN once and verify/update hosts for any queued offline devices."""
        # Small debounce so simultaneous offline events share one UDP scan
        await asyncio.sleep(1.0)
        target_ids = set(self._pending_ids)
        self._pending_ids.clear()
        if not target_ids:
            return

        _LOGGER.debug("Running active LAN DHCP recovery scan for %s", sorted(target_ids))
        lan_by_id = await self._hass.async_add_executor_job(
            _sync_active_lan_scan, sorted(target_ids)
        )
        if not lan_by_id:
            return

        entries: list[ConfigEntry] = self._hass.config_entries.async_entries(DOMAIN)
        for entry in entries:
            dev_id = str(entry.data.get(CONF_DEVICE_ID, "")).strip()
            if dev_id not in target_ids or dev_id not in lan_by_id:
                continue

            new_ip = lan_by_id[dev_id]["ip"]
            opts = entry.options or {}
            current_ip = str(opts.get(CONF_HOST, entry.data.get(CONF_HOST, ""))).strip()
            if not new_ip or new_ip == current_ip:
                continue

            # Verify the candidate IP with our local_key before modifying the entry
            test_payload = {
                CONF_HOST: new_ip,
                CONF_DEVICE_ID: dev_id,
                CONF_LOCAL_KEY: opts.get(CONF_LOCAL_KEY, entry.data.get(CONF_LOCAL_KEY, "")),
                CONF_PROTOCOL_VERSION: opts.get(
                    CONF_PROTOCOL_VERSION,
                    entry.data.get(CONF_PROTOCOL_VERSION, PROTOCOL_AUTO),
                ),
            }
            ok, detected_version, _ = await self._hass.async_add_executor_job(
                self._validate_fn, test_payload
            )
            if not ok:
                _LOGGER.debug(
                    "DHCP recovery candidate %s for %s failed verification; ignoring",
                    new_ip,
                    dev_id,
                )
                continue

            _LOGGER.warning(
                "Tuya device '%s' (%s) moved from %s to %s; updating host automatically",
                entry.title,
                dev_id,
                current_ip,
                new_ip,
            )
            new_data = {**entry.data, CONF_HOST: new_ip}
            new_options = dict(opts)
            if CONF_HOST in new_options:
                new_options[CONF_HOST] = new_ip
            if detected_version and CONF_PROTOCOL_VERSION in new_options:
                new_options[CONF_PROTOCOL_VERSION] = detected_version
            self._hass.config_entries.async_update_entry(
                entry,
                data=new_data,
                options=new_options,
            )

    def stop(self) -> None:
        """Cancel any running recovery task."""
        self._pending_ids.clear()
        if self._scan_task is not None and not self._scan_task.done():
            self._scan_task.cancel()
        self._scan_task = None
