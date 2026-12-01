"""Print the number of plays in a database (0 if the file doesn't exist). Used by CI."""

import sys
from pathlib import Path

from top_radio_to_spotify import store

path = Path(sys.argv[1])
print(store.play_count(store.connect(path)) if path.exists() else 0)
