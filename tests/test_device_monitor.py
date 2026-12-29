import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit


SCRIPT = Path(__file__).resolve().parents[1] / "device-monitor.py"
SPEC = importlib.util.spec_from_file_location("device_monitor", SCRIPT)
monitor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(monitor)


class DashboardStatusTests(unittest.TestCase):
    def test_device_list_flag_defaults_to_false_and_accepts_explicit_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "device-list.csv"
            path.write_text(
                "# device;label;report\n"
                "phone;Phone;true\n"
                "tablet;Tablet;false\n"
                "laptop;Laptop;\n",
                encoding="utf-8",
            )
            with patch.object(monitor, "DEVICE_FILE", path):
                self.assertEqual(
                    monitor.load_devices(),
                    [
                        ("phone", "Phone", True),
                        ("tablet", "Tablet", False),
                        ("laptop", "Laptop", False),
                    ],
                )

    def test_poll_reports_only_opted_in_device_status_to_manager(self):
        with tempfile.TemporaryDirectory(prefix="im-home-tmux-script-") as temporary:
            root = Path(temporary) / "im-home-tmux-script"
            root.mkdir()
            device_file = root / "device-list.csv"
            device_file.write_text(
                "phone;Phone;true\n"
                "tablet;Tablet;false\n"
                "laptop;Laptop;\n"
                "unknown;Unknown;true\n",
                encoding="utf-8",
            )
            saved_state = root / ".device-monitor-state.json"
            saved_state.write_text(
                json.dumps(
                    {"devices": {"phone": {"mac": "aa:bb", "online": False}}}
                ),
                encoding="utf-8",
            )
            devices = [
                {
                    "l2ident": {"id": "aa:bb"},
                    "primary_name": "phone",
                    "active": True,
                },
                {
                    "l2ident": {"id": "cc:dd"},
                    "primary_name": "tablet",
                    "active": False,
                },
                {
                    "l2ident": {"id": "ee:ff"},
                    "primary_name": "laptop",
                    "active": True,
                },
            ]
            requests = []

            class Response:
                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            def capture(request, timeout):
                requests.append((request, timeout))
                return Response()

            environment = {
                "NTFY_TOPIC": "test-topic",
                "MANAGER_DASHBOARD_URL": "http://manager.local:8765/",
            }
            with (
                patch.object(monitor, "ROOT", root),
                patch.object(monitor, "DEVICE_FILE", device_file),
                patch.object(monitor, "STATE_FILE", saved_state),
                patch.object(monitor, "load_token", return_value="token"),
                patch.object(monitor, "open_session", return_value="session"),
                patch.object(monitor, "request", return_value=devices),
                patch.object(monitor, "send_notification"),
                patch.object(monitor, "urlopen", side_effect=capture),
                patch("builtins.print") as print_mock,
                patch.dict(monitor.os.environ, environment, clear=False),
            ):
                monitor.poll()

            print_mock.assert_called_with(
                "Checked 3 tracked device(s); status changes: Phone ONLINE",
                flush=True,
            )
            self.assertEqual(len(requests), 2)
            self.assertTrue(all(timeout == monitor.DASHBOARD_TIMEOUT for _, timeout in requests))
            parsed = [
                (urlsplit(request.full_url).path, json.loads(request.data))
                for request, _ in requests
            ]
            self.assertEqual(
                parsed,
                [
                    (
                        "/api/report/im-home-tmux-script",
                        {"key": "Phone", "value": "online", "color": "green"},
                    ),
                    (
                        "/api/report/im-home-tmux-script",
                        {"key": "Unknown", "value": "offline", "color": "red"},
                    ),
                ],
            )

    def test_invalid_dashboard_flag_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "device-list.csv"
            path.write_text("phone;Phone;yes\n", encoding="utf-8")
            with patch.object(monitor, "DEVICE_FILE", path):
                with self.assertRaisesRegex(RuntimeError, "must be true or false"):
                    monitor.load_devices()

    def test_false_flag_does_not_require_or_send_dashboard_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            device_file = root / "device-list.csv"
            device_file.write_text("phone;Phone;false\n", encoding="utf-8")
            devices = [
                {
                    "l2ident": {"id": "aa:bb"},
                    "primary_name": "phone",
                    "active": True,
                }
            ]
            with (
                patch.object(monitor, "ROOT", root),
                patch.object(monitor, "DEVICE_FILE", device_file),
                patch.object(monitor, "STATE_FILE", root / ".state.json"),
                patch.object(monitor, "load_token", return_value="token"),
                patch.object(monitor, "open_session", return_value="session"),
                patch.object(monitor, "request", return_value=devices),
                patch.object(monitor, "send_notification"),
                patch.object(monitor, "urlopen") as urlopen,
                patch.dict(
                    monitor.os.environ,
                    {"NTFY_TOPIC": "test-topic"},
                    clear=True,
                ),
            ):
                monitor.poll()
            urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
