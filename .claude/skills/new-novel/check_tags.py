"""Check a proposed tag list against NovelUpdates and the house vocabulary.

  python3 .claude/skills/new-novel/check_tags.py "xianxia, comedy, male protagonist, ..."

Valid: any NU genre or tag (logs/nu_vocabulary.json, case-insensitive) and the
house tags in tag_vocab.json `axes`. Aliases are folded to their canonical tag,
`drop` tags are rejected. Prints the cleaned lowercase list (genres first) and
everything it changed or couldn't place.
"""

import json
import sys
from pathlib import Path


def validate(text, root=Path(__file__).resolve().parents[3]):
    nu = json.loads((root / "logs/nu_vocabulary.json").read_text())
    voc = json.loads((root / "tag_vocab.json").read_text())
    genres = {g["name"].lower() for g in nu["genres"]} | set(
        voc["axes"].get("genre", [])
    )
    valid = (
        genres
        | {t["name"].lower() for t in nu["tags"]}
        | {t for axis in voc["axes"].values() for t in axis}
    )
    out, notes, errors = [], [], []
    for value in text.replace("\n", ",").split(","):
        tag = value.strip().lower()
        if not tag:
            continue
        new = voc.get("aliases", {}).get(tag, tag)
        if tag != new:
            notes.append(f"alias: {tag} → {new}")
        if new in voc.get("drop", []):
            errors.append(f"dropped (retired): {new}")
        elif new not in valid:
            errors.append(f"UNKNOWN (not NU, not house): {new}")
        elif new not in out:
            out.append(new)
    if not {"male protagonist", "female protagonist"}.intersection(out):
        errors.append("MISSING protagonist tag")
    return (
        [t for t in out if t in genres],
        [t for t in out if t not in genres],
        notes,
        errors,
    )


if __name__ == "__main__":
    genres, tags, notes, errors = validate(" ".join(sys.argv[1:]))
    print(f"genres ({len(genres)}): " + ", ".join(genres))
    print(f"tags ({len(tags)}): " + ", ".join(tags))
    print(
        "protagonist tag:", "MISSING" if "MISSING protagonist tag" in errors else "ok"
    )
    for note in notes + errors:
        print(note)
    print("\nset_book_tags list:", json.dumps(genres + tags, ensure_ascii=False))
