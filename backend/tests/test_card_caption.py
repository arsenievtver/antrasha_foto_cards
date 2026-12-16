from types import SimpleNamespace

from app.services.card_caption import caption_for_job, caption_from_products, garment_label


def test_strips_article_and_brand():
    assert (
        garment_label(
            "Жакет Transit EW320/12.26",
            article="EW320/12.26",
            brands=["Transit"],
        )
        == "Жакет"
    )


def test_article_only_name_is_empty():
    assert garment_label("EW320/12.26", article="EW320/12.26", brands=["Transit"]) is None


def test_frame_lists_every_piece_in_scan_order():
    text = caption_from_products(
        name="Пиджак Transit 22570/12.26",
        article="22570/12.26",
        brands=["Transit"],
        linked=[
            {"name": "Брюки Transit 22572/12.26", "article": "22572/12.26"},
            {"name": "Лонгслив Transit E6411/12.26", "article": "E6411/12.26"},
        ],
    )
    assert text == "Пиджак, брюки и лонгслив"


def test_two_pieces_and_same_kind_once():
    text = caption_from_products(
        name="Брюки Transit G162/12.26",
        article="G162/12.26",
        brands=["Transit"],
        linked=[
            {"name": "Кардиган Transit 13484/12.26", "article": "13484/12.26"},
            {"name": "Брюки Transit OTHER/12.26", "article": "OTHER/12.26"},
        ],
    )
    assert text == "Брюки и кардиган"


def test_job_uses_brand_and_supplier():
    job = SimpleNamespace(
        product_name="Кофта Transit 11464/12.26",
        article="11464/12.26",
        supplier_name="Transit",
        brand=SimpleNamespace(name="Transit"),
        linked_products=[{"name": "Брюки Transit 11465/12.26", "article": "11465/12.26"}],
    )
    assert caption_for_job(job) == "Кофта и брюки"


def test_upload_without_product_has_no_caption():
    job = SimpleNamespace(
        product_name=None,
        article=None,
        supplier_name=None,
        brand=None,
        linked_products=None,
    )
    assert caption_for_job(job) is None
