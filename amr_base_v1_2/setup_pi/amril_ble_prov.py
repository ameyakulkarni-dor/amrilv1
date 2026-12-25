#!/usr/bin/env python3
"""AMRIL V1.2 Bluetooth (BLE) Wi-Fi Provisioning GATT Server.

Uses standard Ubuntu 22.04 BlueZ D-Bus (`dbus` + `gi.repository.GLib`) with
zero third-party pip packages. Advertises `AMRIL-Setup` and exposes a Nordic
UART-style GATT service so the AMRIL Android app can scan Wi-Fi networks,
provision persistent Wi-Fi credentials (priority 200, with `amril-hotspot`
at priority 100 as automatic fallback), switch back to hotspot mode, and read
the Pi's live IPv4 address + SSH command.

Shared BLE GATT Contract:
  - Local Name : AMRIL-Setup
  - Service    : 6e400001-b5a3-f393-e0a9-e50e24dcca9e
  - RX (Write) : 6e400002-b5a3-f393-e0a9-e50e24dcca9e
  - TX (Notify): 6e400003-b5a3-f393-e0a9-e50e24dcca9e
  - Framing    : UTF-8 JSON terminated by '\\n'

Run pure-Python selftest (no BlueZ hardware required):
  python3 amril_ble_prov.py --selftest
"""

import argparse
import json
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Shared BLE GATT Contract Constants
# ---------------------------------------------------------------------------
BLE_LOCAL_NAME = "AMRIL-Setup"
SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RX_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

DEFAULT_IFACE = os.environ.get("AMRIL_WIFI_IFACE", "wlan0")
DEFAULT_HOTSPOT_CON = os.environ.get("AMRIL_HOTSPOT_CON", "amril-hotspot")
DEFAULT_HOTSPOT_SSID = os.environ.get("AMRIL_HOTSPOT_SSID", "AMRIL-Bot")
DEFAULT_HOTSPOT_IP = os.environ.get("AMRIL_AP_IP", "10.42.0.1")
DEFAULT_DASHBOARD_PORT = int(os.environ.get("AMRIL_PORT", "8080"))
DEFAULT_SSH_USER = os.environ.get("AMRIL_SSH_USER", "amril")
DEFAULT_HOSTNAME = os.environ.get("AMRIL_HOSTNAME", "amril.local")
WIFI_AUTOCONNECT_PRIORITY = 200
MAX_SCAN_NETWORKS = 12
MAX_RX_BUFFER_BYTES = 8192
DEFAULT_BLE_CHUNK_SIZE = 20


# ---------------------------------------------------------------------------
# Pure-Python Wire Framing & Parsing Helpers (Testable without BlueZ)
# ---------------------------------------------------------------------------
class LineFramingBuffer:
    """Reassembles chunked BLE RX writes into '\\n'-terminated UTF-8 strings."""

    def __init__(self, max_bytes: int = MAX_RX_BUFFER_BYTES) -> None:
        self._buf = bytearray()
        self._max_bytes = max_bytes

    def feed(self, chunk: bytes) -> List[str]:
        if not chunk:
            return []
        if len(self._buf) + len(chunk) > self._max_bytes:
            self._buf.clear()
        self._buf.extend(chunk)
        lines: List[str] = []
        while True:
            idx = self._buf.find(b"\n")
            if idx == -1:
                break
            raw_line = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            text = raw_line.decode("utf-8", errors="replace").strip()
            if text:
                lines.append(text)
        return lines

    def clear(self) -> None:
        self._buf.clear()


def encode_json_frame(payload: Dict[str, Any]) -> bytes:
    """Encode a dict as compact UTF-8 JSON terminated by '\\n'."""
    return (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def chunk_bytes(data: bytes, chunk_size: int = DEFAULT_BLE_CHUNK_SIZE) -> List[bytes]:
    """Split a byte payload into BLE-safe chunks."""
    size = max(20, int(chunk_size))
    return [data[i : i + size] for i in range(0, len(data), size)]


def split_nmcli_terse_line(line: str) -> List[str]:
    """Split a `nmcli -t` line on unescaped colons and unescape '\\:' -> ':'."""
    fields: List[str] = []
    current: List[str] = []
    escaped = False
    for ch in line:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
    if escaped:
        current.append("\\")
    fields.append("".join(current))
    return fields


def normalize_security(sec: str) -> str:
    cleaned = sec.strip()
    if not cleaned or cleaned == "--":
        return "OPEN"
    return cleaned


def parse_nmcli_wifi_list(stdout: str, limit: int = MAX_SCAN_NETWORKS) -> List[Dict[str, Any]]:
    """Parse `nmcli -t -f SSID,SIGNAL,SECURITY dev wifi list` output.

    Returns top `limit` unique non-empty SSIDs sorted by signal descending.
    """
    best_by_ssid: Dict[str, Dict[str, Any]] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = split_nmcli_terse_line(line)
        if len(parts) < 3:
            continue
        ssid = parts[0].strip()
        if not ssid:
            continue
        try:
            signal_val = int(parts[1].strip())
        except ValueError:
            signal_val = 0
        signal_val = max(0, min(100, signal_val))
        sec = normalize_security(parts[2])
        existing = best_by_ssid.get(ssid)
        if existing is None or signal_val > existing["signal"]:
            best_by_ssid[ssid] = {"ssid": ssid, "signal": signal_val, "sec": sec}

    ranked = sorted(
        best_by_ssid.values(),
        key=lambda item: (-item["signal"], item["ssid"].lower()),
    )
    return ranked[:limit]


def parse_ipv4_from_nmcli(stdout: str) -> str:
    """Extract first IPv4 address (without CIDR suffix) from nmcli dev show output."""
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        # Matches e.g. "IP4.ADDRESS[1]:192.168.1.42/24" or "192.168.1.42/24"
        match = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})(?:/\d+)?", line)
        if match:
            return match.group(1)
    return ""


def parse_active_wifi_connection(stdout: str, iface: str = DEFAULT_IFACE) -> Tuple[str, str]:
    """Parse `nmcli -t -f NAME,TYPE,DEVICE connection show --active` for `iface`.

    Returns (connection_name, connection_type) or ("", "") if none active.
    """
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = split_nmcli_terse_line(line)
        if len(parts) >= 3 and parts[2].strip() == iface:
            return parts[0].strip(), parts[1].strip()
    return "", ""


def build_status_payload(
    state: str,
    ssid: str = "",
    ip: str = "",
    error: str = "",
    *,
    hostname: str = DEFAULT_HOSTNAME,
    dashboard_port: int = DEFAULT_DASHBOARD_PORT,
    ssh_user: str = DEFAULT_SSH_USER,
) -> Dict[str, Any]:
    """Build a contract-compliant status/result JSON payload."""
    dashboard_url = f"http://{ip}:{dashboard_port}" if ip else ""
    ssh_cmd = f"ssh {ssh_user}@{ip}" if ip else ""
    return {
        "state": state,
        "ssid": ssid,
        "ip": ip,
        "hostname": hostname,
        "dashboard_url": dashboard_url,
        "ssh": ssh_cmd,
        "error": error,
    }


# ---------------------------------------------------------------------------
# NetworkManager Command Controller
# ---------------------------------------------------------------------------
CmdRunner = Callable[[List[str], int], Tuple[int, str, str]]


def default_cmd_runner(cmd: List[str], timeout: int = 30) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout}s: {' '.join(cmd)}"
    except FileNotFoundError:
        return 127, "", f"Command not found: {cmd[0]}"
    except Exception as exc:  # pragma: no cover - defensive
        return 1, "", str(exc)


class ProvisioningController:
    """Executes BLE provisioning commands via NetworkManager (`nmcli`)."""

    def __init__(
        self,
        notify_cb: Callable[[Dict[str, Any]], None],
        *,
        iface: str = DEFAULT_IFACE,
        hotspot_con: str = DEFAULT_HOTSPOT_CON,
        hotspot_ssid: str = DEFAULT_HOTSPOT_SSID,
        hotspot_ip: str = DEFAULT_HOTSPOT_IP,
        dashboard_port: int = DEFAULT_DASHBOARD_PORT,
        ssh_user: str = DEFAULT_SSH_USER,
        hostname: str = DEFAULT_HOSTNAME,
        runner: CmdRunner = default_cmd_runner,
        ip_wait_seconds: float = 12.0,
        ip_poll_interval: float = 0.5,
    ) -> None:
        self._notify_cb = notify_cb
        self.iface = iface
        self.hotspot_con = hotspot_con
        self.hotspot_ssid = hotspot_ssid
        self.hotspot_ip = hotspot_ip
        self.dashboard_port = dashboard_port
        self.ssh_user = ssh_user
        self.hostname = hostname
        self._runner = runner
        self._ip_wait_seconds = ip_wait_seconds
        self._ip_poll_interval = ip_poll_interval

        self._queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._stop_event.clear()
        self._worker = threading.Thread(
            target=self._worker_loop, name="amril-ble-worker", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put({"_stop": True})

    def enqueue_json_line(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            self._emit_status("failed", error=f"Invalid JSON: {exc.msg}")
            return
        if not isinstance(msg, dict):
            self._emit_status("failed", error="Command payload must be a JSON object")
            return
        self._queue.put(msg)

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            msg = self._queue.get()
            if msg.get("_stop"):
                break
            try:
                self.handle_command(msg)
            except Exception as exc:  # pragma: no cover - defensive
                self._emit_status("failed", error=f"Internal error: {exc}")

    def _emit(self, payload: Dict[str, Any]) -> None:
        self._notify_cb(payload)

    def _emit_status(
        self, state: str, ssid: str = "", ip: str = "", error: str = ""
    ) -> None:
        self._emit(
            build_status_payload(
                state,
                ssid=ssid,
                ip=ip,
                error=error,
                hostname=self.hostname,
                dashboard_port=self.dashboard_port,
                ssh_user=self.ssh_user,
            )
        )

    def _get_active_connection(self) -> Tuple[str, str]:
        rc, out, _ = self._runner(
            ["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"],
            10,
        )
        if rc != 0:
            return "", ""
        return parse_active_wifi_connection(out, self.iface)

    def _get_active_ssid(self, con_name: str) -> str:
        if con_name == self.hotspot_con:
            return self.hotspot_ssid
        rc, out, _ = self._runner(
            ["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", con_name],
            10,
        )
        if rc == 0 and out.strip():
            return out.strip().splitlines()[0].strip()
        return con_name

    def _get_iface_ipv4(self) -> str:
        rc, out, _ = self._runner(
            ["nmcli", "-t", "-f", "IP4.ADDRESS", "dev", "show", self.iface], 10
        )
        if rc == 0:
            ip = parse_ipv4_from_nmcli(out)
            if ip:
                return ip
        return ""

    def _wait_for_ipv4(self) -> str:
        deadline = time.monotonic() + self._ip_wait_seconds
        while True:
            ip = self._get_iface_ipv4()
            if ip:
                return ip
            if time.monotonic() >= deadline:
                return ""
            time.sleep(self._ip_poll_interval)

    def handle_command(self, msg: Dict[str, Any]) -> None:
        cmd = str(msg.get("cmd", "")).strip().lower()
        if cmd == "status":
            self._cmd_status()
        elif cmd == "scan":
            self._cmd_scan()
        elif cmd == "wifi":
            ssid = str(msg.get("ssid", "")).strip()
            password = str(msg.get("pass", ""))
            self._cmd_wifi(ssid, password)
        elif cmd == "hotspot":
            self._cmd_hotspot()
        else:
            self._emit_status("failed", error=f"Unknown command: {cmd or '(empty)'}")

    def _cmd_status(self) -> None:
        con_name, _ = self._get_active_connection()
        ip = self._get_iface_ipv4()
        if con_name == self.hotspot_con:
            self._emit_status("ap", ssid=self.hotspot_ssid, ip=ip or self.hotspot_ip)
        elif con_name and ip:
            ssid = self._get_active_ssid(con_name)
            self._emit_status("connected", ssid=ssid, ip=ip)
        elif con_name:
            ssid = self._get_active_ssid(con_name)
            self._emit_status("connecting", ssid=ssid, ip="")
        else:
            self._emit_status("idle", ssid="", ip="")

    def _cmd_scan(self) -> None:
        rc, out, err = self._runner(
            [
                "nmcli",
                "-t",
                "-f",
                "SSID,SIGNAL,SECURITY",
                "dev",
                "wifi",
                "list",
                "ifname",
                self.iface,
                "--rescan",
                "yes",
            ],
            20,
        )
        if rc != 0:
            # Fallback without --rescan yes (e.g., if AP mode or driver rejects immediate rescan)
            rc2, out2, err2 = self._runner(
                [
                    "nmcli",
                    "-t",
                    "-f",
                    "SSID,SIGNAL,SECURITY",
                    "dev",
                    "wifi",
                    "list",
                    "ifname",
                    self.iface,
                ],
                15,
            )
            if rc2 == 0:
                out = out2
            else:
                self._emit_status("failed", error=(err2 or err or "Wi-Fi scan failed").strip())
                return

        networks = parse_nmcli_wifi_list(out, limit=MAX_SCAN_NETWORKS)
        self._emit({"state": "scan", "networks": networks})

    def _cmd_wifi(self, ssid: str, password: str) -> None:
        if not ssid:
            self._emit_status("failed", error="SSID is required")
            return

        self._emit_status("connecting", ssid=ssid, ip="")

        # Disconnect hotspot first if active so wlan0 can switch to client mode
        active_con, _ = self._get_active_connection()
        if active_con == self.hotspot_con:
            self._runner(["nmcli", "connection", "down", self.hotspot_con], 15)

        # Trigger a fresh scan so NetworkManager sees the target SSID
        self._runner(["nmcli", "dev", "wifi", "rescan", "ifname", self.iface], 15)

        connect_cmd = [
            "nmcli",
            "device",
            "wifi",
            "connect",
            ssid,
            "ifname",
            self.iface,
        ]
        if password:
            connect_cmd.extend(["password", password])

        rc, out, err = self._runner(connect_cmd, 35)
        if rc != 0:
            reason = (err or out or "Failed to connect to Wi-Fi").strip()
            self._emit_status("failed", ssid=ssid, error=reason)
            return

        # Persist across reboots with priority 200 (higher than amril-hotspot's 100)
        new_con, _ = self._get_active_connection()
        target_con = new_con or ssid
        self._runner(
            [
                "nmcli",
                "connection",
                "modify",
                target_con,
                "connection.autoconnect",
                "yes",
                "connection.autoconnect-priority",
                str(WIFI_AUTOCONNECT_PRIORITY),
            ],
            10,
        )

        ip = self._wait_for_ipv4()
        if not ip:
            self._emit_status(
                "failed",
                ssid=ssid,
                error="Connected to Wi-Fi but no IPv4 address was assigned",
            )
            return

        self._emit_status("connected", ssid=ssid, ip=ip)

    def _cmd_hotspot(self) -> None:
        self._emit_status("connecting", ssid=self.hotspot_ssid, ip="")
        rc, out, err = self._runner(
            ["nmcli", "connection", "up", self.hotspot_con], 20
        )
        if rc != 0:
            reason = (err or out or f"Failed to start {self.hotspot_con}").strip()
            self._emit_status("failed", ssid=self.hotspot_ssid, error=reason)
            return

        ip = self._wait_for_ipv4() or self.hotspot_ip
        self._emit_status("ap", ssid=self.hotspot_ssid, ip=ip)


# ---------------------------------------------------------------------------
# BlueZ D-Bus GATT Server & LE Advertisement (Linux / Raspberry Pi Runtime)
# ---------------------------------------------------------------------------
def run_bluez_server(args: argparse.Namespace) -> None:
    try:
        import dbus
        import dbus.exceptions
        import dbus.mainloop.glib
        import dbus.service
        from gi.repository import GLib
    except ImportError as exc:
        sys.stderr.write(
            f"[amril-ble-prov] Missing BlueZ D-Bus Python bindings ({exc}).\n"
            "Install on Ubuntu/Raspberry Pi with:\n"
            "  sudo apt-get install -y bluez python3-dbus python3-gi\n"
        )
        sys.exit(1)

    BLUEZ_SERVICE_NAME = "org.bluez"
    DBUS_OM_IFACE = "org.freedesktop.DBus.ObjectManager"
    DBUS_PROP_IFACE = "org.freedesktop.DBus.Properties"
    GATT_MANAGER_IFACE = "org.bluez.GattManager1"
    LE_ADV_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
    GATT_SERVICE_IFACE = "org.bluez.GattService1"
    GATT_CHRC_IFACE = "org.bluez.GattCharacteristic1"
    LE_ADVERTISEMENT_IFACE = "org.bluez.LEAdvertisement1"
    ADAPTER_IFACE = "org.bluez.Adapter1"

    class InvalidArgsException(dbus.exceptions.DBusException):
        _dbus_error_name = "org.freedesktop.DBus.Error.InvalidArgs"

    class NotSupportedException(dbus.exceptions.DBusException):
        _dbus_error_name = "org.bluez.Error.NotSupported"

    class Advertisement(dbus.service.Object):
        PATH_BASE = "/org/amril/ble/advertisement"

        def __init__(self, bus, index: int) -> None:
            self.path = f"{self.PATH_BASE}{index}"
            super().__init__(bus, self.path)

        def get_path(self) -> dbus.ObjectPath:
            return dbus.ObjectPath(self.path)

        def get_properties(self) -> Dict[str, Any]:
            return {
                LE_ADVERTISEMENT_IFACE: {
                    "Type": "peripheral",
                    "ServiceUUIDs": dbus.Array([SERVICE_UUID], signature="s"),
                    "LocalName": dbus.String(BLE_LOCAL_NAME),
                    "IncludeTxPower": dbus.Boolean(True),
                }
            }

        @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
        def GetAll(self, interface):
            if interface != LE_ADVERTISEMENT_IFACE:
                raise InvalidArgsException()
            return self.get_properties()[LE_ADVERTISEMENT_IFACE]

        @dbus.service.method(LE_ADVERTISEMENT_IFACE, in_signature="", out_signature="")
        def Release(self):
            print("[amril-ble-prov] Advertisement released by BlueZ", flush=True)

    class GattApplication(dbus.service.Object):
        def __init__(self, bus) -> None:
            self.path = "/org/amril/ble"
            self.services: List[Any] = []
            super().__init__(bus, self.path)

        def get_path(self) -> dbus.ObjectPath:
            return dbus.ObjectPath(self.path)

        def add_service(self, service) -> None:
            self.services.append(service)

        @dbus.service.method(DBUS_OM_IFACE, out_signature="a{oa{sa{sv}}}")
        def GetManagedObjects(self):
            response: Dict[Any, Any] = {}
            for service in self.services:
                response[service.get_path()] = service.get_properties()
                for chrc in service.characteristics:
                    response[chrc.get_path()] = chrc.get_properties()
            return response

    class GattService(dbus.service.Object):
        def __init__(self, bus, index: int, uuid: str, primary: bool) -> None:
            self.path = f"/org/amril/ble/service{index}"
            self.uuid = uuid
            self.primary = primary
            self.characteristics: List[Any] = []
            super().__init__(bus, self.path)

        def get_path(self) -> dbus.ObjectPath:
            return dbus.ObjectPath(self.path)

        def add_characteristic(self, chrc) -> None:
            self.characteristics.append(chrc)

        def get_properties(self) -> Dict[str, Any]:
            return {
                GATT_SERVICE_IFACE: {
                    "UUID": self.uuid,
                    "Primary": self.primary,
                    "Characteristics": dbus.Array(
                        [c.get_path() for c in self.characteristics], signature="o"
                    ),
                }
            }

        @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
        def GetAll(self, interface):
            if interface != GATT_SERVICE_IFACE:
                raise InvalidArgsException()
            return self.get_properties()[GATT_SERVICE_IFACE]

    class GattCharacteristic(dbus.service.Object):
        def __init__(self, bus, index: int, uuid: str, flags: List[str], service) -> None:
            self.path = f"{service.path}/char{index}"
            self.uuid = uuid
            self.flags = flags
            self.service = service
            super().__init__(bus, self.path)

        def get_path(self) -> dbus.ObjectPath:
            return dbus.ObjectPath(self.path)

        def get_properties(self) -> Dict[str, Any]:
            return {
                GATT_CHRC_IFACE: {
                    "Service": self.service.get_path(),
                    "UUID": self.uuid,
                    "Flags": dbus.Array(self.flags, signature="s"),
                    "Descriptors": dbus.Array([], signature="o"),
                }
            }

        @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
        def GetAll(self, interface):
            if interface != GATT_CHRC_IFACE:
                raise InvalidArgsException()
            return self.get_properties()[GATT_CHRC_IFACE]

        @dbus.service.method(GATT_CHRC_IFACE, in_signature="a{sv}", out_signature="ay")
        def ReadValue(self, options):
            raise NotSupportedException()

        @dbus.service.method(GATT_CHRC_IFACE, in_signature="aya{sv}")
        def WriteValue(self, value, options):
            raise NotSupportedException()

        @dbus.service.method(GATT_CHRC_IFACE)
        def StartNotify(self):
            raise NotSupportedException()

        @dbus.service.method(GATT_CHRC_IFACE)
        def StopNotify(self):
            raise NotSupportedException()

        @dbus.service.signal(DBUS_PROP_IFACE, signature="sa{sv}as")
        def PropertiesChanged(self, interface, changed, invalidated):
            pass

    class TxCharacteristic(GattCharacteristic):
        def __init__(self, bus, index: int, service) -> None:
            super().__init__(bus, index, TX_CHAR_UUID, ["read", "notify"], service)
            self._notifying = False
            self._last_payload: bytes = encode_json_frame(
                build_status_payload("idle", hostname=args.hostname)
            )
            self._chunk_size = DEFAULT_BLE_CHUNK_SIZE
            self._lock = threading.Lock()

        def set_mtu(self, mtu: int) -> None:
            if mtu >= 23:
                with self._lock:
                    self._chunk_size = min(mtu - 3, 509)

        def send_json(self, payload: Dict[str, Any]) -> None:
            raw = encode_json_frame(payload)
            with self._lock:
                self._last_payload = raw
                notifying = self._notifying
                chunk_size = self._chunk_size
            print(
                f"[amril-ble-prov] TX ({len(raw)}B, chunk={chunk_size}B): "
                f"{raw.decode('utf-8', errors='replace').strip()}",
                flush=True,
            )
            if not notifying:
                return
            chunks = chunk_bytes(raw, chunk_size)
            for idx, part in enumerate(chunks):
                delay_ms = idx * 15
                GLib.timeout_add(delay_ms, self._emit_chunk, part)

        def _emit_chunk(self, part: bytes) -> bool:
            if not self._notifying:
                return False
            value = dbus.Array([dbus.Byte(b) for b in part], signature="y")
            self.PropertiesChanged(GATT_CHRC_IFACE, {"Value": value}, [])
            return False

        def ReadValue(self, options):
            if "mtu" in options:
                try:
                    self.set_mtu(int(options["mtu"]))
                except (TypeError, ValueError):
                    pass
            with self._lock:
                raw = self._last_payload
            return dbus.Array([dbus.Byte(b) for b in raw], signature="y")

        def StartNotify(self):
            self._notifying = True
            print("[amril-ble-prov] Client subscribed to TX notifications", flush=True)

        def StopNotify(self):
            self._notifying = False
            print("[amril-ble-prov] Client unsubscribed from TX notifications", flush=True)

    class RxCharacteristic(GattCharacteristic):
        def __init__(self, bus, index: int, service, controller: ProvisioningController, tx: TxCharacteristic) -> None:
            super().__init__(
                bus, index, RX_CHAR_UUID, ["write", "write-without-response"], service
            )
            self._controller = controller
            self._tx = tx
            self._framer = LineFramingBuffer()

        def WriteValue(self, value, options):
            if "mtu" in options:
                try:
                    self._tx.set_mtu(int(options["mtu"]))
                except (TypeError, ValueError):
                    pass
            raw = bytes(int(b) for b in value)
            lines = self._framer.feed(raw)
            for line in lines:
                print(f"[amril-ble-prov] RX: {line}", flush=True)
                self._controller.enqueue_json_line(line)

    def find_adapter_path(bus) -> Optional[str]:
        om = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, "/"), DBUS_OM_IFACE)
        objects = om.GetManagedObjects()
        for path, ifaces in objects.items():
            if GATT_MANAGER_IFACE in ifaces and LE_ADV_MANAGER_IFACE in ifaces:
                return str(path)
        return None

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    adapter_path = find_adapter_path(bus)
    if not adapter_path:
        sys.stderr.write(
            "[amril-ble-prov] No BLE-capable BlueZ adapter found (check bluetooth.service & rfkill).\n"
        )
        sys.exit(1)

    print(f"[amril-ble-prov] Using BlueZ adapter: {adapter_path}", flush=True)

    # Ensure adapter is powered on and named AMRIL-Setup
    adapter_props = dbus.Interface(
        bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), DBUS_PROP_IFACE
    )
    try:
        adapter_props.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))
        adapter_props.Set(ADAPTER_IFACE, "Alias", dbus.String(BLE_LOCAL_NAME))
    except Exception as exc:
        print(f"[amril-ble-prov] Warning setting adapter properties: {exc}", flush=True)

    app = GattApplication(bus)
    service = GattService(bus, 0, SERVICE_UUID, True)
    tx_char = TxCharacteristic(bus, 0, service)

    controller = ProvisioningController(
        notify_cb=tx_char.send_json,
        iface=args.iface,
        hotspot_con=args.hotspot_con,
        hotspot_ssid=args.hotspot_ssid,
        hotspot_ip=args.hotspot_ip,
        dashboard_port=args.dashboard_port,
        ssh_user=args.ssh_user,
        hostname=args.hostname,
    )
    rx_char = RxCharacteristic(bus, 1, service, controller, tx_char)
    service.add_characteristic(tx_char)
    service.add_characteristic(rx_char)
    app.add_service(service)

    adv = Advertisement(bus, 0)

    gatt_manager = dbus.Interface(
        bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), GATT_MANAGER_IFACE
    )
    adv_manager = dbus.Interface(
        bus.get_object(BLUEZ_SERVICE_NAME, adapter_path), LE_ADV_MANAGER_IFACE
    )

    mainloop = GLib.MainLoop()

    def _on_gatt_ok():
        print("[amril-ble-prov] GATT application registered", flush=True)

    def _on_gatt_err(err):
        sys.stderr.write(f"[amril-ble-prov] Failed to register GATT application: {err}\n")
        mainloop.quit()

    def _on_adv_ok():
        print(
            f"[amril-ble-prov] Advertising '{BLE_LOCAL_NAME}' ({SERVICE_UUID})",
            flush=True,
        )

    def _on_adv_err(err):
        sys.stderr.write(f"[amril-ble-prov] Failed to register BLE advertisement: {err}\n")
        mainloop.quit()

    controller.start()

    gatt_manager.RegisterApplication(
        app.get_path(),
        {},
        reply_handler=_on_gatt_ok,
        error_handler=_on_gatt_err,
    )
    adv_manager.RegisterAdvertisement(
        adv.get_path(),
        {},
        reply_handler=_on_adv_ok,
        error_handler=_on_adv_err,
    )

    def _shutdown(signum, _frame):
        print(f"[amril-ble-prov] Received signal {signum}, shutting down...", flush=True)
        controller.stop()
        try:
            adv_manager.UnregisterAdvertisement(adv.get_path())
        except Exception:
            pass
        mainloop.quit()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        mainloop.run()
    finally:
        controller.stop()


# ---------------------------------------------------------------------------
# Pure-Python Self-Test (--selftest)
# ---------------------------------------------------------------------------
def run_selftest() -> int:
    """Verify contract constants, chunking, nmcli parsing, and command flows."""
    # 1. Contract constants
    assert BLE_LOCAL_NAME == "AMRIL-Setup"
    assert SERVICE_UUID == "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
    assert RX_CHAR_UUID == "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
    assert TX_CHAR_UUID == "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

    # 2. Chunked RX reassembly (20-byte chunks)
    framer = LineFramingBuffer()
    raw_cmd = b'{"cmd":"wifi","ssid":"College:Lab_5G","pass":"supersecret123"}\n'
    collected: List[str] = []
    for piece in chunk_bytes(raw_cmd, 20):
        collected.extend(framer.feed(piece))
    assert len(collected) == 1, collected
    parsed = json.loads(collected[0])
    assert parsed == {"cmd": "wifi", "ssid": "College:Lab_5G", "pass": "supersecret123"}

    # Multi-message + partial trailing chunk
    out_lines = framer.feed(b'{"cmd":"status"}\n{"cmd":"sc')
    assert out_lines == ['{"cmd":"status"}']
    out_lines2 = framer.feed(b'an"}\n')
    assert out_lines2 == ['{"cmd":"scan"}']

    # 3. TX framing & chunk round-trip
    frame = encode_json_frame(build_status_payload("connected", ssid="LabWiFi", ip="192.168.1.55"))
    assert frame.endswith(b"\n")
    reassembled = b"".join(chunk_bytes(frame, 20))
    assert reassembled == frame
    decoded = json.loads(reassembled.decode("utf-8"))
    assert decoded == {
        "state": "connected",
        "ssid": "LabWiFi",
        "ip": "192.168.1.55",
        "hostname": DEFAULT_HOSTNAME,
        "dashboard_url": f"http://192.168.1.55:{DEFAULT_DASHBOARD_PORT}",
        "ssh": f"ssh {DEFAULT_SSH_USER}@192.168.1.55",
        "error": "",
    }

    # 4. nmcli Wi-Fi scan parsing (escaped colons, dedup max signal, empty SSIDs, top 12)
    sample_scan = "\n".join(
        [
            ":95:WPA2",  # hidden/empty SSID -> skipped
            "Lab\\:Net:72:WPA2",
            "Lab\\:Net:88:WPA2",  # duplicate -> keep 88
            "OpenCafe:60:--",
            "Guest:40:",
        ]
        + [f"Net{i:02d}:{50 + i}:WPA2" for i in range(15)]
    )
    nets = parse_nmcli_wifi_list(sample_scan)
    assert len(nets) == 12
    assert nets[0] == {"ssid": "Lab:Net", "signal": 88, "sec": "WPA2"}
    assert all(n["ssid"] != "" for n in nets)
    assert [n["signal"] for n in nets] == sorted((n["signal"] for n in nets), reverse=True)
    open_nets = parse_nmcli_wifi_list("OpenCafe:60:--\nGuest:40:\n")
    assert open_nets == [
        {"ssid": "OpenCafe", "signal": 60, "sec": "OPEN"},
        {"ssid": "Guest", "signal": 40, "sec": "OPEN"},
    ]

    # 5. IPv4 + active connection parsing
    assert parse_ipv4_from_nmcli("IP4.ADDRESS[1]:10.42.0.1/24\n") == "10.42.0.1"
    assert parse_ipv4_from_nmcli("IP4.ADDRESS[1]:192.168.43.105/24") == "192.168.43.105"
    assert parse_active_wifi_connection(
        "lo:loopback:lo\namril-hotspot:802-11-wireless:wlan0\n"
    ) == ("amril-hotspot", "802-11-wireless")

    # 6. Controller command flows with mocked nmcli
    events: List[Dict[str, Any]] = []
    calls: List[List[str]] = []
    state_mock = {"con": "amril-hotspot", "ip": "10.42.0.1", "fail_wifi": False}

    def fake_runner(cmd: List[str], _timeout: int) -> Tuple[int, str, str]:
        calls.append(cmd)
        if cmd[:5] == ["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection"]:
            if state_mock["con"]:
                return 0, f"{state_mock['con']}:802-11-wireless:wlan0\n", ""
            return 0, "", ""
        if cmd[:5] == ["nmcli", "-t", "-f", "IP4.ADDRESS", "dev"]:
            return 0, (f"IP4.ADDRESS[1]:{state_mock['ip']}/24\n" if state_mock["ip"] else ""), ""
        if cmd[:3] == ["nmcli", "-g", "802-11-wireless.ssid"]:
            return 0, f"{state_mock['con']}\n", ""
        if cmd[:5] == ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev"]:
            return 0, "CampusWiFi:91:WPA2\nHome5G:77:WPA2\n", ""
        if cmd[:3] == ["nmcli", "connection", "down"]:
            state_mock["con"] = ""
            state_mock["ip"] = ""
            return 0, "", ""
        if cmd[:3] == ["nmcli", "dev", "wifi"] and cmd[3] == "rescan":
            return 0, "", ""
        if cmd[:4] == ["nmcli", "device", "wifi", "connect"]:
            if state_mock["fail_wifi"]:
                return 4, "", "Secrets were required, but not provided."
            state_mock["con"] = cmd[4]
            state_mock["ip"] = "192.168.10.24"
            return 0, "Device 'wlan0' successfully activated.", ""
        if cmd[:3] == ["nmcli", "connection", "modify"]:
            return 0, "", ""
        if cmd[:3] == ["nmcli", "connection", "up"]:
            state_mock["con"] = "amril-hotspot"
            state_mock["ip"] = "10.42.0.1"
            return 0, "", ""
        return 1, "", f"Unexpected cmd: {cmd}"

    ctrl = ProvisioningController(
        notify_cb=events.append,
        runner=fake_runner,
        ip_wait_seconds=1.0,
        ip_poll_interval=0.05,
    )

    # 6a. status in AP mode
    ctrl.handle_command({"cmd": "status"})
    assert events[-1]["state"] == "ap" and events[-1]["ip"] == "10.42.0.1"

    # 6b. scan
    ctrl.handle_command({"cmd": "scan"})
    assert events[-1] == {
        "state": "scan",
        "networks": [
            {"ssid": "CampusWiFi", "signal": 91, "sec": "WPA2"},
            {"ssid": "Home5G", "signal": 77, "sec": "WPA2"},
        ],
    }

    # 6c. wifi connect -> emits connecting, then connected + sets priority 200
    events.clear()
    calls.clear()
    ctrl.handle_command({"cmd": "wifi", "ssid": "CampusWiFi", "pass": "pass1234"})
    assert [e["state"] for e in events] == ["connecting", "connected"]
    assert events[-1]["ssid"] == "CampusWiFi"
    assert events[-1]["ip"] == "192.168.10.24"
    assert events[-1]["dashboard_url"] == "http://192.168.10.24:8080"
    assert events[-1]["ssh"] == "ssh amril@192.168.10.24"
    assert any(
        "connection.autoconnect-priority" in c and "200" in c for c in calls
    ), f"Expected priority 200 modify call in {calls}"

    # 6d. wifi failure
    events.clear()
    state_mock["fail_wifi"] = True
    ctrl.handle_command({"cmd": "wifi", "ssid": "BadNet", "pass": "wrong"})
    assert [e["state"] for e in events] == ["connecting", "failed"]
    assert "Secrets" in events[-1]["error"]
    state_mock["fail_wifi"] = False

    # 6e. hotspot switch
    events.clear()
    ctrl.handle_command({"cmd": "hotspot"})
    assert [e["state"] for e in events] == ["connecting", "ap"]
    assert events[-1]["ssid"] == "AMRIL-Bot" and events[-1]["ip"] == "10.42.0.1"

    print("AMRIL_BLE_PROV_SELFTEST_PASSED (6/6)")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AMRIL V1.2 Bluetooth (BLE) Wi-Fi Provisioning GATT Server"
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="Run pure-Python self-tests without BlueZ hardware and exit",
    )
    parser.add_argument("--iface", default=DEFAULT_IFACE)
    parser.add_argument("--hotspot-con", default=DEFAULT_HOTSPOT_CON)
    parser.add_argument("--hotspot-ssid", default=DEFAULT_HOTSPOT_SSID)
    parser.add_argument("--hotspot-ip", default=DEFAULT_HOTSPOT_IP)
    parser.add_argument("--dashboard-port", type=int, default=DEFAULT_DASHBOARD_PORT)
    parser.add_argument("--ssh-user", default=DEFAULT_SSH_USER)
    parser.add_argument(
        "--hostname",
        default=os.environ.get("AMRIL_HOSTNAME", DEFAULT_HOSTNAME),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.selftest:
        sys.exit(run_selftest())
    run_bluez_server(args)


if __name__ == "__main__":
    main()
