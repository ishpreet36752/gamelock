"""Crash watchdog: waits for the server process to end, then replays the
lock journal if the server died while a lock was active. A clean Unlock or
Quit deletes the journal first, so this then does nothing."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gamelock  # noqa: E402
import win  # noqa: E402


def main():
    if len(sys.argv) < 2:
        return
    pid = int(sys.argv[1])
    win.wait_process(pid)
    st = gamelock.read_state()
    if st and st.get("locked") and st.get("server_pid") in (pid, None):
        gamelock.recover_if_needed()


if __name__ == "__main__":
    main()
