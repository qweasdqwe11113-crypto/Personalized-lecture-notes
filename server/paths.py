"""Where the program files are. What an install writes (.env, .runtime) lives in edition.data_dir()."""
from pathlib import Path

SERVER = Path(__file__).resolve().parent
REPO = SERVER.parent
PROMPTS = SERVER / 'prompts'
SEED = SERVER / 'seed'
