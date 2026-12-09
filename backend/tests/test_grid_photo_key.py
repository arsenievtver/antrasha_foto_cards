from app.services.yc_storage import grid_key_for, is_image_key


def test_grid_key_sits_beside_original():
    assert grid_key_for("ai/abc.webp") == "grid/ai/abc.webp"
    assert grid_key_for("IMG_1.png") == "grid/IMG_1.webp"


def test_grid_copies_are_not_catalog_photos():
    assert is_image_key("ai/abc.webp")
    assert not is_image_key("grid/ai/abc.webp")
    assert not is_image_key("fashn-src/abc.jpg")
