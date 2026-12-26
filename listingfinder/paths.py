"""Where the project keeps its files."""
from pathlib import Path

ROOT = Path(__file__).parents[1]  # .env and the local databases stay here, so earlier installations keep their data
DATA = ROOT / 'data'
WEB = ROOT / 'web'
