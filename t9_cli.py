"""Initialize a writable workspace before importing the installed CLI."""
import os
from pathlib import Path
import shutil


def main():
    home = Path(os.environ.get("T9_HOME") or Path.home() / ".local/share/t9").expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    os.environ["T9_HOME"] = str(home)
    root = Path(__file__).resolve().parent
    # These defaults are editable in the application. Keep user edits on upgrade.
    for name in ("genres.json", "translation_repair_prompt.txt", "cleaning_prompt.txt",
                 "categorizer_prompt.txt"):
        if not (home / name).exists():
            shutil.copyfile(root / name, home / name)
    (home / "prompts").mkdir(exist_ok=True)
    for prompt in (root / "prompts").glob("*.txt"):
        if not (home / "prompts" / prompt.name).exists():
            shutil.copyfile(prompt, home / "prompts" / prompt.name)

    from translator import main as run
    run()
