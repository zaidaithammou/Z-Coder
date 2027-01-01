"""PyInstaller entry point for the Z Pulse desktop app."""

from agent.webui import main

if __name__ == "__main__":
    raise SystemExit(main())
