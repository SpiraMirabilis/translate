"""Check a proposed tag list against NovelUpdates and the house vocabulary.

  python3 .claude/skills/new-novel/check_tags.py "xianxia, comedy, male protagonist, ..."

Valid: any NU genre or tag (logs/nu_vocabulary.json, case-insensitive) and the
house tags in tag_vocab.json `axes`. Aliases are folded to their canonical tag,
`drop` tags are rejected. Prints the cleaned lowercase list (genres first) and
everything it changed or couldn't place.
"""
import json, sys
root = '/home/mdm/t9'
nu = json.load(open(f'{root}/logs/nu_vocabulary.json'))
voc = json.load(open(f'{root}/tag_vocab.json'))
nu_genres = {g['name'].lower() for g in nu['genres']}
nu_tags = {t['name'].lower() for t in nu['tags']}
house = {t for ts in voc['axes'].values() for t in ts}
aliases, drop = voc.get('aliases', {}), set(voc.get('drop', []))
tags = [t.strip().lower() for t in ' '.join(sys.argv[1:]).replace('\n', ',').split(',') if t.strip()]
out, notes = [], []
for t in tags:
    if t in aliases:
        notes.append(f'alias: {t} → {aliases[t]}'); t = aliases[t]
    if t in drop:
        notes.append(f'dropped (retired): {t}'); continue
    if t not in nu_genres | nu_tags | house:
        notes.append(f'UNKNOWN (not NU, not house): {t}'); continue
    if t not in out:
        out.append(t)
genres = [t for t in out if t in nu_genres or t in voc['axes'].get('genre', [])]
rest = [t for t in out if t not in genres]
print(f'genres ({len(genres)}): ' + ', '.join(genres))
print(f'tags ({len(rest)}): ' + ', '.join(rest))
print('protagonist tag:', 'ok' if {'male protagonist', 'female protagonist'} & set(out) else 'MISSING')
for n in notes:
    print(n)
print('\nset_book_tags list:', json.dumps(genres + rest, ensure_ascii=False))
