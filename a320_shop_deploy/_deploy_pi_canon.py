"""Deploy Pi bridge + fix CRLF on shell scripts + Canon CUPS setup."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _deploy_pi_bridge import PI_USER, connect, run  # noqa: E402


def main() -> int:
    client, host = connect()
    remote = f"/home/{PI_USER}/SkyPanel-Raspi"
    run(
        client,
        f"find {remote}/scripts -name '*.sh' -exec sed -i 's/\\r$//' {{}} \\;",
    )
    run(
        client,
        f'cd "{remote}" && ./scripts/ensure_bridge.sh',
        sudo=True,
    )
    run(
        client,
        "journalctl -u skypanel-bridge -n 20 --no-pager | tail -15; "
        "lpstat -a 2>/dev/null || true; "
        "grep -i canon ~/.config/SkyPanelLager/hub.log 2>/dev/null | tail -5 || true",
    )
    client.close()
    print(f"Pi {host} — Canon-Bridge deployed.")
    return 0


if __name__ == "__main__":
    # Upload first via standard deploy
    from _deploy_pi_bridge import main as deploy_main

    deploy_main()
    raise SystemExit(main())
