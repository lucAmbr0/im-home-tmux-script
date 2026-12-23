# Freebox device-monitor add-on

This add-on checks configured clients on a Freebox network and sends ntfy
notifications when their online status changes. Install the independent
scheduler from the `tmux-scripts-manager` project, then clone this repository
into its `scripts` directory:

```sh
git clone <manager-repository-url> ~/tmux-scripts-manager
git clone <im-home-repository-url> ~/tmux-scripts-manager/scripts/im-home
```

In Termux, install Python and Git (`pkg install python git`), then authorize
the app with the router from the add-on directory:

```sh
cd ~/tmux-scripts-manager/scripts/im-home
python device-monitor.py --authorize
```

Approve the request on the Freebox. The app token is saved locally in
`.device-monitor-token` with owner-only permissions. Add device names and
notification labels to `device-list.csv` as
`device-name;label;report-to-manager`, one per line. Set the third column to
`true` to report the latest online/offline status on the manager dashboard;
`false` or an empty column does not report it. The label is used as the
dashboard status name. Create `.env` in this directory and set the ntfy topic.
If any device is opted in for dashboard reporting, also set the manager
dashboard URL:

```sh
NTFY_TOPIC=your-topic
MANAGER_DASHBOARD_URL=http://<manager-device-ip>:8765
# ROUTER_HOST=mafreebox.freebox.fr
# ROUTER_PORT=443
# ROUTER_INTERFACE=pub
# NTFY_HOST=ntfy.sh
```

Protect the file with `chmod 600 .env`. The task manifest schedules the
monitor every five minutes. Its first successful run establishes a baseline;
later online/offline changes send ntfy notifications. Router and notification
and dashboard-report errors are logged and retried on the next run. Dashboard
reports are sent on each successful router check for rows enabled with `true`.
A configured device not found in the Freebox device list is reported as
offline. The run log includes each online/offline transition and ends with a
summary listing changed devices (or `none` when there were no changes).

Update this add-on independently over SSH:

```sh
git -C ~/tmux-scripts-manager/scripts/im-home pull
```

The manager discovers it automatically; no manager changes or restart are
needed. See the `tmux-scripts-manager` project for manager installation and
boot setup.
