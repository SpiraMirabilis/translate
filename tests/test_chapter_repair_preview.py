def test_preview_does_not_publish_model_edits(web_app, admin_client, monkeypatch):
    import pronoun_repair

    db = web_app.state._t9_ctx["entity_manager"]
    book = db.create_book("Preview")
    db.save_chapter(book, 2, "Saved", ["小雨"], ["Xiaoyu tied his shoes."])
    db.add_entity("characters", "小雨", "Xiaoyu", book_id=book, origin_chapter=1, gender="female")
    payload = {"entity_id": db.get_entity_id(book, "小雨")}
    url = f"/api/books/{book}/chapters/2/pronoun-repair"
    monkeypatch.setattr(pronoun_repair, "_get_provider", lambda: (None, "mock"))
    monkeypatch.setattr(pronoun_repair, "_classify_window", lambda *args: {
        "changed": True, "corrected_paragraph": "Xiaoyu tied her shoes.",
    })
    original = db.get_chapter(book_id=book, chapter_number=2)
    response = admin_client.post(url + "/preview", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["diffs"] == [{
        "chapter_number": 2, "before": original["content"],
        "after": ["Xiaoyu tied her shoes."], "changed_indices": [0],
    }]
    assert db.get_chapter(book_id=book, chapter_number=2) == original
    # Existing book-page action still commits immediately.
    assert admin_client.post(url, json=payload).json()["paragraphs_changed"] == 1
    assert db.get_chapter(book_id=book, chapter_number=2)["content"] == ["Xiaoyu tied her shoes."]
