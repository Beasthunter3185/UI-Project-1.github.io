"""Run on the coordinator machine, from the project folder:

    python dashboard/admin.py passkey-code     a one-time code to add a passkey
    python dashboard/admin.py reset-passkeys   forget all passkeys, e.g. after losing a device
"""

import sys

import server
import signin


def main(args: list[str]) -> int:
    gate = signin.from_config(server.load_config(), server.BASE_DIR)
    if gate is None:
        print("Sign-in is not set up in dashboard_config.json (docs/sign-in.md).")
        return 1
    if args == ["passkey-code"]:
        print(f"Setup code: {gate.store.new_code()}\nValid for 10 minutes and one passkey. "
              "Enter it in the dashboard under Settings > Sign-in and passkeys.")
        return 0
    if args == ["reset-passkeys"]:
        print(f"Removed {gate.store.reset()} passkey(s). Next: python dashboard/admin.py passkey-code")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
