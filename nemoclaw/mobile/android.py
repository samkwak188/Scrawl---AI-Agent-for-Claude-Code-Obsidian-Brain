"""
Android emulator + Appium environment helpers.

This module does not require Appium's Python client. It focuses on:
- detecting local Android/Appium tooling
- reporting readiness to the GUI/API
- optionally starting the emulator and Appium server when configured
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any
from urllib.error import URLError
from urllib.parse import urljoin, urlparse
from urllib.request import urlopen


def _common_android_sdk_root() -> Path:
    return Path.home() / "Library" / "Android" / "sdk"


def _find_tool(name: str, candidates: list[Path] | None = None) -> str:
    direct = shutil.which(name)
    if direct:
        return direct
    for candidate in candidates or []:
        if candidate.exists():
            return str(candidate)
    return ""


def _run_command(cmd: list[str], timeout: float = 8.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        return False, str(exc)

    output = (proc.stdout or proc.stderr or "").strip()
    return proc.returncode == 0, output


def _probe_http_json(url: str, timeout: float = 3.0) -> tuple[bool, dict[str, Any] | None]:
    try:
        with urlopen(url, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except (URLError, ValueError):
        return False, None
    except Exception:
        return False, None

    import json

    try:
        return True, json.loads(raw)
    except Exception:
        return True, None


@dataclass
class ToolStatus:
    name: str
    found: bool
    path: str = ""
    detail: str = ""


@dataclass
class AndroidEnvironmentReport:
    platform: str = "android"
    enabled: bool = False
    ready: bool = False
    chosen_stack: list[str] = field(default_factory=list)
    tools: list[ToolStatus] = field(default_factory=list)
    devices: list[str] = field(default_factory=list)
    avds: list[str] = field(default_factory=list)
    appium_server_url: str = "http://127.0.0.1:4723"
    appium_server_reachable: bool = False
    appium_uiautomator2_installed: bool = False
    artifacts_dir: str = ""
    warnings: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    references: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tools"] = [asdict(tool) for tool in self.tools]
        return data


class AndroidAutomationEnvironment:
    """Environment detection and runtime bootstrap for Android native automation."""

    def __init__(self, config: dict):
        self.config = config
        self.native_cfg = config.get("instagram_native", {})
        sdk_root = (
            os.environ.get("ANDROID_HOME")
            or os.environ.get("ANDROID_SDK_ROOT")
            or str(_common_android_sdk_root())
        )
        sdk_path = Path(sdk_root).expanduser()
        self.adb_path = _find_tool(
            "adb",
            [sdk_path / "platform-tools" / "adb"],
        )
        self.emulator_path = _find_tool(
            "emulator",
            [sdk_path / "emulator" / "emulator"],
        )
        self.appium_path = _find_tool("appium")
        self.maestro_path = _find_tool("maestro")

    def detect(self) -> AndroidEnvironmentReport:
        server_url = self.native_cfg.get("appium_server_url", "http://127.0.0.1:4723").strip()
        artifacts_dir = Path(
            self.native_cfg.get("artifacts_dir", "./artifacts/instagram-native")
        ).expanduser()

        tools = [
            ToolStatus("adb", bool(self.adb_path), self.adb_path),
            ToolStatus("emulator", bool(self.emulator_path), self.emulator_path),
            ToolStatus("appium", bool(self.appium_path), self.appium_path),
            ToolStatus("maestro", bool(self.maestro_path), self.maestro_path, "Optional fallback / inspector"),
            ToolStatus("node", bool(shutil.which("node")), shutil.which("node") or ""),
            ToolStatus("java", bool(shutil.which("java")), shutil.which("java") or ""),
        ]

        devices = self._list_adb_devices()
        avds = self._list_avds()
        appium_server_reachable = self._appium_server_reachable(server_url)
        appium_uiautomator2_installed = self._appium_has_uiautomator2()

        warnings: list[str] = []
        next_steps: list[str] = []

        if not self.adb_path:
            warnings.append("`adb` is not available. Android SDK platform-tools are missing or not on PATH.")
            next_steps.append("Install Android Studio and Android SDK Platform-Tools, then expose `adb` on PATH.")

        if not self.emulator_path:
            warnings.append("Android Emulator binary is not available.")
            next_steps.append("Install Android Studio's Android Emulator component and create an AVD.")

        if not avds:
            warnings.append("No Android Virtual Devices were detected yet.")
            next_steps.append("Create a Google Play-enabled AVD in Android Studio Device Manager.")

        if not self.appium_path:
            warnings.append("Appium server CLI is not installed.")
            next_steps.append("Install Appium globally with `npm install -g appium`.")

        if self.appium_path and not appium_uiautomator2_installed:
            warnings.append("Appium is installed, but the UiAutomator2 driver was not detected.")
            next_steps.append("Run `appium driver install uiautomator2`.")

        if self.appium_path and not appium_server_reachable:
            next_steps.append("Start Appium with `appium --address 127.0.0.1 --port 4723`.")

        if self.adb_path and not devices:
            next_steps.append("Boot an emulator or connect a device so `adb devices` shows an Android target.")

        ready = bool(
            self.native_cfg.get("enabled")
            and self.adb_path
            and self.appium_path
            and appium_uiautomator2_installed
            and appium_server_reachable
            and devices
        )

        report = AndroidEnvironmentReport(
            enabled=bool(self.native_cfg.get("enabled")),
            ready=ready,
            chosen_stack=[
                "Android Emulator",
                "Appium",
                "UiAutomator2",
                "Appium Python Client",
            ],
            tools=tools,
            devices=devices,
            avds=avds,
            appium_server_url=server_url,
            appium_server_reachable=appium_server_reachable,
            appium_uiautomator2_installed=appium_uiautomator2_installed,
            artifacts_dir=str(artifacts_dir),
            warnings=warnings,
            next_steps=next_steps,
            references=[
                {"label": "Android Emulator", "url": "https://developer.android.com/studio/run/emulator"},
                {"label": "Install APK on Emulator", "url": "https://developer.android.com/studio/run/emulator-install-add-files"},
                {"label": "Appium Server", "url": "https://github.com/appium/appium"},
                {"label": "Appium Python Client", "url": "https://github.com/appium/python-client"},
                {"label": "UiAutomator2 Driver", "url": "https://appium.io/docs/en/2.17/quickstart/uiauto2-driver/"},
                {"label": "Maestro", "url": "https://github.com/mobile-dev-inc/Maestro"},
            ],
        )
        return report

    def ensure_runtime_ready(self) -> AndroidEnvironmentReport:
        report = self.detect()

        if report.devices and report.appium_server_reachable:
            return report

        if not report.devices and self.native_cfg.get("auto_start_emulator") and self.native_cfg.get("avd_name"):
            self._start_emulator(self.native_cfg["avd_name"])
            self._wait_for_device(timeout_s=120)
            report = self.detect()

        if not report.appium_server_reachable and self.native_cfg.get("auto_start_appium"):
            self._start_appium_server()
            self._wait_for_appium(timeout_s=30)
            report = self.detect()

        return report

    def _list_adb_devices(self) -> list[str]:
        if not self.adb_path:
            return []
        ok, output = _run_command([self.adb_path, "devices"], timeout=6.0)
        if not ok or not output:
            return []

        devices: list[str] = []
        for line in output.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices attached"):
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                devices.append(parts[0])
        return devices

    def _list_avds(self) -> list[str]:
        if not self.emulator_path:
            return []
        ok, output = _run_command([self.emulator_path, "-list-avds"], timeout=6.0)
        if not ok or not output:
            return []
        return [line.strip() for line in output.splitlines() if line.strip()]

    def _appium_server_reachable(self, server_url: str) -> bool:
        status_url = urljoin(server_url if server_url.endswith("/") else server_url + "/", "status")
        ok, payload = _probe_http_json(status_url)
        if not ok:
            return False
        if isinstance(payload, dict):
            return True
        return True

    def _appium_has_uiautomator2(self) -> bool:
        if not self.appium_path:
            return False
        ok, output = _run_command([self.appium_path, "driver", "list", "--installed"], timeout=8.0)
        if not ok:
            return False
        return "uiautomator2" in output.lower()

    def _start_emulator(self, avd_name: str) -> None:
        if not self.emulator_path:
            return
        subprocess.Popen(
            [self.emulator_path, "-avd", avd_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def _start_appium_server(self) -> None:
        if not self.appium_path:
            return
        parsed = urlparse(self.native_cfg.get("appium_server_url", "http://127.0.0.1:4723"))
        host = parsed.hostname or "127.0.0.1"
        port = str(parsed.port or 4723)
        cmd = [self.appium_path, "--address", host, "--port", port]
        if self.native_cfg.get("appium_relaxed_security", True):
            cmd.append("--relaxed-security")
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def _wait_for_device(self, timeout_s: float = 120.0) -> None:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if self._list_adb_devices():
                return
            time.sleep(2.0)

    def _wait_for_appium(self, timeout_s: float = 30.0) -> None:
        deadline = time.time() + timeout_s
        server_url = self.native_cfg.get("appium_server_url", "http://127.0.0.1:4723")
        while time.time() < deadline:
            if self._appium_server_reachable(server_url):
                return
            time.sleep(1.0)
