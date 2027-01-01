"""Сервис кошелька: начисление, отмена, кампания, журнал. SQLite в памяти."""

from __future__ import annotations

import unittest
from datetime import date

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.loyalty import BonusGrant, BonusOperation, LoyaltyAccount
from app.services.loyalty import (
    LoyaltyError,
    account_detail,
    cancel_grant,
    get_account,
    issue_batch,
    issue_grant,
    journal_matches_remaining,
    list_accounts,
    quote_account,
    update_account,
)
from app.services.loyalty_rules import grant_expires_on


class LoyaltyServiceTests(unittest.TestCase):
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

    def test_issue_creates_account_and_grant_journal(self):
        db = self.db()
        account, grant = issue_grant(
            db,
            phone="8 910 111-22-33",
            amount=5000,
            name="Анна",
            employee="Оля",
            issued_on=date(2027, 1, 1),
        )
        db.commit()
        self.assertEqual(account.phone, "+79101112233")
        self.assertEqual(grant.remaining, 5000)
        self.assertEqual(grant.expires_on, grant_expires_on(date(2027, 1, 1), 3))
        self.assertEqual(grant.expires_on, date(2027, 4, 1))
        loaded = get_account(db, account.id)
        self.assertTrue(journal_matches_remaining(db, loaded.grants[0]))
        detail = account_detail(loaded)
        self.assertEqual(detail["balance"], 5000)
        self.assertEqual(detail["operations"][0]["kind"], "GRANT")
        self.assertEqual(detail["operations"][0]["delta"], 5000)

    def test_duplicate_campaign_rejected_until_cancel(self):
        db = self.db()
        account, grant = issue_grant(
            db,
            phone="+79101112233",
            amount=1000,
            campaign="NY2027",
        )
        db.commit()
        with self.assertRaises(LoyaltyError):
            issue_grant(db, phone="+79101112233", amount=1000, campaign="NY2027")
        db.rollback()
        cancel_grant(db, grant.id, reason="ошибка кассы")
        db.commit()
        _account, second = issue_grant(
            db, phone="+79101112233", amount=1500, campaign="NY2027"
        )
        db.commit()
        self.assertEqual(second.amount, 1500)
        self.assertNotEqual(second.id, grant.id)

    def test_cancel_remainder_writes_journal(self):
        db = self.db()
        account, grant = issue_grant(db, phone="+79101112233", amount=2000)
        db.commit()
        cancel_grant(db, grant.id, reason="клиент отказался", employee="Оля")
        db.commit()
        loaded = get_account(db, account.id)
        row = loaded.grants[0]
        self.assertEqual(row.remaining, 0)
        self.assertIsNotNone(row.cancelled_at)
        self.assertTrue(journal_matches_remaining(db, row))
        kinds = [item.kind for item in loaded.grants[0].operations]
        self.assertEqual(kinds, ["GRANT", "CANCEL"])
        self.assertEqual(account_detail(loaded)["balance"], 0)

    def test_cancel_requires_reason(self):
        db = self.db()
        _account, grant = issue_grant(db, phone="+79101112233", amount=2000)
        db.commit()
        with self.assertRaises(LoyaltyError):
            cancel_grant(db, grant.id, reason="  ")

    def test_discount_and_quote_do_not_spend(self):
        db = self.db()
        account, grant = issue_grant(db, phone="+79101112233", amount=20000)
        update_account(db, account.id, discount_percent=10, fields={"discount_percent"})
        db.commit()
        quote = quote_account(db, account_id=account.id, list_amount=40000)
        self.assertEqual(quote["after"], 36000)
        self.assertEqual(quote["cap"], 18000)
        self.assertEqual(quote["spend"], 18000)
        self.assertEqual(quote["to_pay"], 18000)
        self.assertTrue(quote["quote_only"])
        db.refresh(grant)
        self.assertEqual(grant.remaining, 20000)

    def test_rejects_bad_discount_and_amount(self):
        db = self.db()
        account, _grant = issue_grant(db, phone="+79101112233", amount=1000)
        db.commit()
        with self.assertRaises(LoyaltyError):
            update_account(db, account.id, discount_percent=12, fields={"discount_percent"})
        with self.assertRaises(LoyaltyError):
            issue_grant(db, phone="+79101112233", amount=0)
        with self.assertRaises(LoyaltyError):
            issue_grant(db, phone="+79101112233", amount=100001)

    def test_list_search_by_phone_and_name(self):
        db = self.db()
        issue_grant(db, phone="+79101112233", amount=1000, name="Анна", last_name="Иванова")
        issue_grant(db, phone="+79104445566", amount=2000, name="Мария")
        db.commit()
        found = list_accounts(db, query="Анна")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["phone"], "+79101112233")
        found = list_accounts(db, query="9104445566")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["name"], "Мария")

    def test_batch_dry_run_and_skip(self):
        db = self.db()
        preview = issue_batch(
            db,
            recipients=[{"phone": "+79101112233", "name": "Анна"}],
            amount=3000,
            campaign="VIPJAN",
            dry_run=True,
        )
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["created_count"], 1)
        self.assertEqual(db.scalar(select(LoyaltyAccount.id)), None)

        live = issue_batch(
            db,
            recipients=[
                {"phone": "+79101112233", "name": "Анна"},
                {"phone": "не телефон"},
                {"phone": "+79101112233"},
            ],
            amount=3000,
            campaign="VIPJAN",
            dry_run=False,
        )
        db.commit()
        self.assertEqual(live["created_count"], 1)
        self.assertEqual(live["error_count"], 1)
        self.assertEqual(live["skipped_count"], 1)
        again = issue_batch(
            db,
            recipients=[{"phone": "+79101112233"}],
            amount=3000,
            campaign="VIPJAN",
            dry_run=False,
        )
        self.assertEqual(again["skipped_count"], 1)
        self.assertEqual(again["created_count"], 0)


if __name__ == "__main__":
    unittest.main()
