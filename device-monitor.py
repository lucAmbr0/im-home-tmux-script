#!/usr/bin/env python
import csv
import hashlib
import hmac
import json
import os
from pathlib import Path
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
TOKEN_FILE = ROOT / ".device-monitor-token"
STATE_FILE = ROOT / ".device-monitor-state.json"
DEVICE_FILE = ROOT / "device-list.csv"
SSL_CONTEXT = ssl._create_unverified_context()
TIMEOUT = 10
DASHBOARD_TIMEOUT = 3
MAX_DASHBOARD_REPORTS = 32
MAX_DASHBOARD_KEY_LENGTH = 64


def request(host, port, path, method="GET", body=None, session_token=None):
    headers = {"Content-Type": "application/json"}
    if session_token:
        headers["X-Fbx-App-Auth"] = session_token
    data = json.dumps(body).encode() if body is not None else None
    req = Request(
        f"https://{host}:{port}{path}", data=data, headers=headers, method=method
    )
    try:
        with urlopen(req, timeout=TIMEOUT, context=SSL_CONTEXT) as response:
            payload = json.loads(response.read())
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
        raise RuntimeError(f"Freebox request failed: {error}") from error
    if not payload.get("success"):
        raise RuntimeError(f"Freebox API error: {payload.get('error_code', 'unknown')}")
    return payload["result"]


def save_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def authorize(host, port):
    result = request(
        host,
        port,
        "/api/v8/login/authorize/",
        "POST",
        {
            "app_id": "im-home-device-monitor",
            "app_version": "2.0",
            "app_name": "Freebox Device Monitor",
            "device_name": "Freebox Monitor",
        },
    )
    token = result["app_token"]
    track_id = quote(str(result["track_id"]), safe="")
    print("Approve the authorization request on the Freebox.")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        status = request(
            host, port, f"/api/v8/login/authorize/{track_id}"
        ).get("status")
        if status == "granted":
            save_json(TOKEN_FILE, {"appToken": token})
            print(f"Authorization saved to {TOKEN_FILE}")
            return
        if status in ("denied", "timeout"):
            raise RuntimeError(f"Freebox authorization {status}")
        time.sleep(2)
    raise RuntimeError("Freebox authorization timed out")


def load_token():
    try:
        token = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))["appToken"]
        os.chmod(TOKEN_FILE, 0o600)
        return token
    except FileNotFoundError as error:
        raise RuntimeError("No app token; run `python device-monitor.py --authorize`") from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"Invalid app token file {TOKEN_FILE}: {error}") from error


def open_session(host, port, app_token):
    challenge = request(host, port, "/api/v8/login/")["challenge"]
    password = hmac.new(
        app_token.encode(), challenge.encode(), hashlib.sha1
    ).hexdigest()
    return request(
        host,
        port,
        "/api/v8/login/session/",
        "POST",
        {
            "app_id": "im-home-device-monitor",
            "app_version": "2.0",
            "password": password,
        },
    )["session_token"]


def load_devices():
    devices = []
    report_labels = set()
    with DEVICE_FILE.open(newline="", encoding="utf-8") as file:
        for row in csv.reader(file, delimiter=";"):
            if not row or not any(value.strip() for value in row):
                continue
            if row[0].lstrip().startswith("#"):
                continue
            if len(row) > 3:
                raise RuntimeError(f"{DEVICE_FILE}: unexpected extra column")
            device_name = row[0].strip()
            label = row[1].strip() if len(row) > 1 else ""
            if not device_name or not label:
                raise RuntimeError(f"{DEVICE_FILE}: each device needs a name and label")
            report_flag = row[2].strip().casefold() if len(row) > 2 else ""
            if report_flag not in ("", "true", "false"):
                raise RuntimeError(
                    f"{DEVICE_FILE}: dashboard flag must be true or false"
                )
            report_status = report_flag == "true"
            if report_status:
                if len(label) > MAX_DASHBOARD_KEY_LENGTH:
                    raise RuntimeError(
                        f"{DEVICE_FILE}: dashboard labels must be at most "
                        f"{MAX_DASHBOARD_KEY_LENGTH} characters"
                    )
                if label in report_labels:
                    raise RuntimeError(f"{DEVICE_FILE}: duplicate dashboard label {label!r}")
                report_labels.add(label)
            devices.append((device_name, label, report_status))
    if not devices:
        raise RuntimeError(f"No devices configured in {DEVICE_FILE}")
    if len(report_labels) > MAX_DASHBOARD_REPORTS:
        raise RuntimeError(
            f"{DEVICE_FILE}: at most {MAX_DASHBOARD_REPORTS} devices can report "
            "to the dashboard"
        )
    return devices


def report_dashboard(statuses):
    if not statuses:
        return
    dashboard_url = os.environ.get("MANAGER_DASHBOARD_URL", "").rstrip("/")
    parsed_url = urlsplit(dashboard_url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        raise RuntimeError(
            "Set MANAGER_DASHBOARD_URL in the task's .env file to report device status"
        )

    endpoint = f"{dashboard_url}/api/report/{quote(ROOT.name, safe='')}"
    for label, online in statuses:
        body = json.dumps(
            {
                "key": label,
                "value": "online" if online else "offline",
                "color": "green" if online else "red",
            }
        ).encode()
        req = Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=DASHBOARD_TIMEOUT):
                pass
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
            raise RuntimeError(f"Dashboard status report failed: {error}") from error


def send_notification(host, topic, title, message, tags):
    headers = {
        "Title": title.encode("ascii", "ignore").decode().strip(),
        "Tags": ",".join(tags),
        "Content-Type": "text/plain; charset=utf-8",
    }
    req = Request(
        f"https://{host}/{quote(topic, safe='')}",
        data=message.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(req, timeout=TIMEOUT) as response:
            if response.status >= 300:
                raise RuntimeError(f"ntfy returned HTTP {response.status}")
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        raise RuntimeError(f"ntfy request failed: {error}") from error


def poll():
    host = os.environ.get("ROUTER_HOST", "mafreebox.freebox.fr")
    port = int(os.environ.get("ROUTER_PORT", "443"))
    interface = os.environ.get("ROUTER_INTERFACE", "pub")
    ntfy_host = os.environ.get("NTFY_HOST", "ntfy.sh")
    topic = os.environ.get("NTFY_TOPIC", "")
    if not topic:
        raise RuntimeError("Set NTFY_TOPIC in the task's .env file before monitoring")

    app_token = load_token()
    session = open_session(host, port, app_token)
    response = request(
        host,
        port,
        f"/api/v8/lan/browser/{quote(interface, safe='')}/",
        session_token=session,
    )
    state = {}
    if STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8")).get("devices", {})
        except (OSError, ValueError, AttributeError) as error:
            raise RuntimeError(f"Invalid state file {STATE_FILE}: {error}") from error

    by_mac = {}
    by_name = {}
    for device in response:
        identity = device.get("l2ident") or {}
        mac = identity.get("id")
        name = device.get("primary_name") or ""
        if mac:
            entry = {"mac": mac, "name": name, "online": device.get("active") is True}
            by_mac[mac] = entry
            if name:
                by_name[name.casefold()] = entry

    changes = []
    updated = {}
    dashboard_statuses = []
    for device_name, label, report_status in load_devices():
        previous = state.get(device_name, {})
        current = by_mac.get(previous.get("mac")) if previous.get("mac") else None
        current = current or by_name.get(device_name.casefold())
        if report_status:
            dashboard_statuses.append((label, bool(current and current["online"])))
        if current is None:
            if previous.get("mac"):
                current = {
                    "mac": previous["mac"],
                    "name": device_name,
                    "online": False,
                }
            else:
                continue
        updated[device_name] = {"mac": current["mac"], "online": current["online"]}
        if "online" in previous and previous.get("mac") == current["mac"]:
            if previous["online"] != current["online"]:
                changes.append((device_name, label, current["online"]))

    for device_name, label, online in changes:
        status = "ONLINE" if online else "OFFLINE"
        message = f"{label}: device {'connected' if online else 'disconnected'}"
        title = f"Freebox device {status.lower()}"
        print(f"{status}: {message}", flush=True)
        send_notification(
            ntfy_host,
            topic,
            title,
            message,
            ["freebox", "online" if online else "offline"],
        )

    save_json(STATE_FILE, {"devices": updated})
    report_dashboard(dashboard_statuses)
    if changes:
        change_summary = ", ".join(
            f"{label} {'ONLINE' if online else 'OFFLINE'}"
            for _, label, online in changes
        )
    else:
        change_summary = "none"
    print(
        f"Checked {len(updated)} tracked device(s); "
        f"status changes: {change_summary}",
        flush=True,
    )


def main():
    try:
        if sys.argv[1:] == ["--authorize"]:
            authorize(
                os.environ.get("ROUTER_HOST", "mafreebox.freebox.fr"),
                int(os.environ.get("ROUTER_PORT", "443")),
            )
        elif sys.argv[1:]:
            raise RuntimeError("Usage: python device-monitor.py [--authorize]")
        else:
            poll()
    except (RuntimeError, ValueError, KeyError) as error:
        print(f"im-home: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
