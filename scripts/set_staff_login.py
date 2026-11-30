import getpass
import re

from api.auth import hash_password
from api.db import get_connection


def main():
    user_id_text = input("Active staff user ID: ").strip()
    if not user_id_text.isdigit() or int(user_id_text) < 1:
        raise SystemExit("Enter a positive staff user ID.")
    user_id = int(user_id_text)

    username = input("Login username: ").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", username):
        raise SystemExit("Username must be 3-64 letters, numbers, dots, underscores or hyphens.")

    password = getpass.getpass("Password (minimum 12 characters): ")
    if len(password) < 12 or len(password) > 128:
        raise SystemExit("Password must contain 12 to 128 characters.")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")

    password_hash = hash_password(password)
    with get_connection() as conn:
        user = conn.execute(
            """update careflow.users
               set username = %s, password_hash = %s
               where id = %s and is_active
               returning id, name, role""",
            (username, password_hash, user_id),
        ).fetchone()
    if user is None:
        raise SystemExit("No active staff user has that ID.")
    print(f"Login configured for {user['name']} ({user['role']}).")


if __name__ == "__main__":
    main()
