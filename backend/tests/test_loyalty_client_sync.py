"""Добор клиентов кошелька и снимок покупок. SQLite в памяти."""

from __future__ import annotations

import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.loyalty import BonusGrant, BonusOperation, LoyaltyAccount
from app.services.loyalty import get_account_by_phone, list_accounts, update_account
from app.services.loyalty_client_sync import refresh_purchase_profiles, sync_counterparties
from app.services.moysklad_loyalty import ensure_account_from_agent, recalc_sale


class LoyaltyClientSyncTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _record):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        LoyaltyAccount.__table__.create(engine)
        BonusGrant.__table__.create(engine)
        BonusOperation.__table__.create(engine)
        self.Session = sessionmaker(bind=engine, autoflush=False)
        self.engine = engine
        self.addCleanup(engine.dispose)

    def db(self):
        session = self.Session()
        self.addCleanup(session.close)
        return session

    def test_sync_creates_card_without_discount_or_bonus(self):
        db = self.db()
        result = sync_counterparties(
            db,
            [
                {
                    "id": "cp-1",
                    "companyType": "individual",
                    "name": "Анна Тест",
                    "phone": "8 910 111-22-33",
                    "sex": "FEMALE",
                },
                {
                    "id": "cp-2",
                    "companyType": "individual",
                    "name": "Без телефона",
                    "phone": "",
                },
                {
                    "id": "cp-3",
                    "companyType": "legal",
                    "name": "ООО Поставка",
                    "phone": "+79102223344",
                },
            ],
        )
        db.commit()
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["skipped_no_phone"], 1)
        account = get_account_by_phone(db, "+79101112233")
        self.assertEqual(account.ms_counterparty_id, "cp-1")
        self.assertEqual(account.sex, "FEMALE")
        self.assertIsNone(account.discount_percent)
        self.assertEqual(account.grants, [])

    def test_duplicate_phone_keeps_first_card(self):
        db = self.db()
        result = sync_counterparties(
            db,
            [
                {"id": "cp-1", "companyType": "individual", "name": "Анна", "phone": "+79101112233"},
                {"id": "cp-2", "companyType": "individual", "name": "Анна 2", "phone": "+79101112233"},
            ],
        )
        db.commit()
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["phone_conflicts"], 1)
        account = get_account_by_phone(db, "+79101112233")
        self.assertEqual(account.ms_counterparty_id, "cp-1")

    def test_notes_are_searchable(self):
        db = self.db()
        sync_counterparties(
            db,
            [{"id": "cp-1", "companyType": "individual", "name": "Анна", "phone": "+79101112233"}],
        )
        account = get_account_by_phone(db, "+79101112233")
        update_account(db, account.id, notes="любит пальто Max Mara", fields={"notes"})
        db.commit()
        rows = list_accounts(db, query="Max Mara")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["notes"], "любит пальто Max Mara")

    def test_purchase_profile_marks_mixed_gender(self):
        db = self.db()
        sync_counterparties(
            db,
            [{"id": "cp-1", "companyType": "individual", "name": "Анна", "phone": "+79101112233"}],
        )
        db.commit()
        touched = refresh_purchase_profiles(
            db,
            [
                {
                    "agent_id": "cp-1",
                    "agent_phone": "+79101112233",
                    "product_id": "p-w",
                    "qty": 1,
                    "size": "42",
                    "day": "2026-12-01",
                },
                {
                    "agent_id": "cp-1",
                    "agent_phone": "+79101112233",
                    "product_id": "p-m",
                    "qty": 1,
                    "size": "50",
                    "day": "2026-12-20",
                },
            ],
            {
                "p-w": {"brand": "Max Mara", "gender": "W", "category": "Платья", "path": "Женская коллекция"},
                "p-m": {"brand": "Zegna", "gender": "M", "category": "Брюки", "path": "Мужская коллекция"},
            },
        )
        db.commit()
        self.assertEqual(touched, 1)
        account = db.scalar(select(LoyaltyAccount))
        self.assertEqual(account.purchase_profile["buy_gender"], "both")
        self.assertEqual(account.purchase_profile["brands"], ["Max Mara", "Zegna"])
        self.assertEqual(account.purchase_profile["last_visit"], "2026-12-20")

    def test_first_receipt_creates_card(self):
        db = self.db()
        account = ensure_account_from_agent(
            db,
            {"phone": "+79101112233", "name": "Анна", "meta": {"id": "cp-9", "href": "/counterparty/cp-9"}},
        )
        db.commit()
        self.assertIsNotNone(account)
        payload = recalc_sale(
            db,
            {
                "agent": {"phone": "+79101112233", "meta": {"id": "cp-9"}},
                "positions": [{"assortment": {"meta": {"id": "prod-1"}}, "quantity": 1, "price": 10000}],
                "bonusProgram": {"transactionType": "SPENDING"},
            },
        )
        self.assertEqual(payload["positions"][0]["discountedPrice"], 10000)
        self.assertEqual(payload["bonusProgram"]["bonusValueToSpend"], 0)


if __name__ == "__main__":
    unittest.main()
