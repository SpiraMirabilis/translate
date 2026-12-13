import sqlite3

from web.api import dictionary_api


def test_dictionary_line_matches_both_scripts_and_preserves_readings(tmp_path, monkeypatch):
    db = tmp_path / 'cedict.db'
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE cedict (id INTEGER PRIMARY KEY, traditional, simplified, pinyin, definitions)")
        conn.executemany("INSERT INTO cedict VALUES (NULL, ?, ?, ?, ?)", [
            ('圖書館', '图书馆', 'tu2 shu1 guan3', 'library'),
            ('行', '行', 'hang2', 'row/profession'),
            ('行', '行', 'xing2', 'to go'),
            ('銀行', '银行', 'yin2 hang2', 'bank'),
            ('館行', '馆行', 'guan3 hang2', 'should not span punctuation'),
        ])
    monkeypatch.setattr(dictionary_api, '_dict_db_path', str(db))
    monkeypatch.setattr(dictionary_api, '_dict_load_attempted', False)
    text = '图书馆，行！圖書館。行，银行。' * 8
    matches = dictionary_api.line_lookup(dictionary_api.LineLookup(text=text))['matches']
    assert set(matches) == {'图书馆', '圖書館', '行', '银行'}
    assert matches['图书馆'] == matches['圖書館']
    assert [entry['pinyin'] for entry in matches['行']] == ['hang2', 'xing2']
    assert matches['行'][0]['definitions'] == ['row', 'profession']
    assert dictionary_api.lookup('行')['exact'] == matches['行']
