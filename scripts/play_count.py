"""Print the number of plays in a database (0 if the file doesn't exist). Used by the workflows.

Exits with an error if SQLite's integrity check fails, so a damaged database is never uploaded.
"""

import sqlite3
import sys
from pathlib import Path

from radio_spotify import store

path = Path(sys.argv[1])
if not path.exists():
    print(0)
    sys.exit(0)
try:
    check = sqlite3.connect(path).execute("PRAGMA integrity_check").fetchone()[0]
except sqlite3.DatabaseError as e:
    check = str(e)
if check != "ok":
    sys.exit(f"{path} failed SQLite's integrity check: {check}")
print(store.play_count(store.connect(path)))
