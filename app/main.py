"""Single entry point:  main.py [launch | server | overlay | watchdog] [args]

GameLock.exe (PyInstaller build) is this file, so the one exe can start its
own elevated backend, overlay and crash watchdog.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SUBS = ("launch", "server", "overlay", "watchdog")


def main():
    sub = "launch"
    if len(sys.argv) > 1 and sys.argv[1] in SUBS:
        sub = sys.argv.pop(1)
    if sub == "server":
        import server
        server.main()
    elif sub == "overlay":
        import overlay
        overlay.main()
    elif sub == "watchdog":
        import watchdog
        watchdog.main()
    else:
        import launch
        sys.exit(launch.main())


if __name__ == "__main__":
    main()
