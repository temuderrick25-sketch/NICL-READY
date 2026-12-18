# change_password.py - changes one staff password WITHOUT deleting any data.
# How to use: stop the website (Ctrl+C), then run:  python change_password.py
import sqlite3
import getpass                                   # lets you type a password without it showing on screen
from pathlib import Path
from werkzeug.security import generate_password_hash

DB_FILE = Path(__file__).parent / "nicl.db"      # the database file next to this script


def change_password(db_file, username, new_password):
    """Save a new (scrambled) password for one user. Returns True if the user exists."""
    db = sqlite3.connect(db_file)
    cursor = db.execute("UPDATE users SET password_hash = ? WHERE username = ?",
                        (generate_password_hash(new_password), username))
    db.commit()
    db.close()
    return cursor.rowcount == 1                  # 1 means one user was found and updated


if __name__ == "__main__":
    if not DB_FILE.exists():
        print("nicl.db was not found. Run 'python app.py' once first, then try again.")
    else:
        username = input("Username (admin, stock, ceo or delivery): ").strip().lower()
        password = getpass.getpass("New password (nothing shows while you type): ")
        again = getpass.getpass("Type the new password again: ")
        if password != again:
            print("The two passwords are different. Nothing was changed.")
        elif len(password) < 8:
            print("Use at least 8 characters. Nothing was changed.")
        elif change_password(DB_FILE, username, password):
            print(f"Done. The password for '{username}' is changed. All your data is safe.")
        else:
            print(f"There is no user called '{username}'. Nothing was changed.")
