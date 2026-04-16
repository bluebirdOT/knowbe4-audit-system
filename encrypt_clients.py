"""
Utility: Encrypt clients.json with Fernet symmetric encryption.
Run once to migrate from plaintext to encrypted storage.

Usage:
    python encrypt_clients.py

Output:
    - Prints the encryption key (save it securely — env var, NOT on disk)
    - Overwrites clients.json with encrypted binary content
    - Backs up original to clients.json.bak

To decrypt at runtime, set: KNOWBE4_ENCRYPTION_KEY=<key>
audit.py's load_clients() handles decryption automatically.
"""

import json
import shutil
from pathlib import Path
from cryptography.fernet import Fernet


def main():
    clients_file = Path("clients.json")
    if not clients_file.exists():
        print("ERROR: clients.json not found in current directory.")
        return

    # Read and validate JSON
    with open(clients_file) as f:
        data = json.load(f)
    print(f"Found {len(data)} client records.")

    # Generate key
    key = Fernet.generate_key()
    fernet = Fernet(key)

    # Backup original
    backup = Path("clients.json.bak")
    shutil.copy2(clients_file, backup)
    print(f"Backup saved to {backup}")

    # Encrypt and overwrite
    plaintext = json.dumps(data).encode("utf-8")
    encrypted = fernet.encrypt(plaintext)
    with open(clients_file, "wb") as f:
        f.write(encrypted)

    print(f"clients.json encrypted successfully ({len(encrypted)} bytes).")
    print()
    print("=" * 60)
    print("SAVE THIS KEY — you will need it to run the server:")
    print(f"  {key.decode()}")
    print()
    print("Set it as an environment variable:")
    print(f'  Windows:  set KNOWBE4_ENCRYPTION_KEY={key.decode()}')
    print(f'  Linux:    export KNOWBE4_ENCRYPTION_KEY="{key.decode()}"')
    print("=" * 60)
    print()
    print("To verify: set the env var, then run python audit.py")
    print("To restore: copy clients.json.bak back to clients.json")


if __name__ == "__main__":
    main()
