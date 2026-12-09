import uuid

from app.services.wardrobe import classify_marks


def test_latest_save_and_taste_are_independent():
    photo = uuid.uuid4()
    other = uuid.uuid4()
    rows = [
        (photo, "favorite"),
        (photo, "like"),
        (photo, "unfavorite"),
        (photo, "dislike"),
        (other, "dislike"),
        (other, "unfavorite"),
        (other, "like"),
        (other, "favorite"),
    ]
    saved, liked, disliked = classify_marks(rows)
    assert saved == [photo]
    assert liked == [photo]
    assert disliked == [other]


def test_unfavorite_and_dislike_drop_the_thing():
    photo = uuid.uuid4()
    rows = [
        (photo, "unfavorite"),
        (photo, "favorite"),
        (photo, "dislike"),
        (photo, "like"),
    ]
    saved, liked, disliked = classify_marks(rows)
    assert saved == []
    assert liked == []
    assert disliked == [photo]
