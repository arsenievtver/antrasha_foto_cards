"""Касса: продажа, повтор, возврат и сертификат. SQLite в памяти."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.gift_certificate import (
    GiftCertificate,
    GiftCertificateTransaction,
    GiftTransactionStatus,
)
from app.models.loyalty import BonusGrant, BonusOperation, LoyaltyAccount
from app.models.loyalty_pos import LoyaltyPosDocument
from app.config import settings
from app.services.gift_certificates import new_ulid
from app.services.loyalty import (
    cancel_grant,
    get_account_by_phone,
    issue_grant,
    journal_matches_remaining,
    update_account,
)
from app.services.loyalty_rules import moscow_today
from app.services.moysklad_loyalty import (
    apply_return,
    apply_sale,
    confirm_certificate_for_pos,
    convert_certificate_to_bonuses,
    giftcard_lookup,
    recalc_sale,
    verify_spend,
)
from app.services.moysklad_loyalty_rules import LoyaltyApiError, ulid_to_uuid

STORE = "store-1"


def _sale_body(**kwargs):
    body = {
        "retailStore": {"meta": {"id": STORE}},
        "name": "00001",
        "moment": "2027-01-10 12:00:00",
        "meta": {"id": "sale-1", "href": ""},
        "agent": {
            "meta": {"id": "cp-1", "href": "https://api.moysklad.ru/entity/counterparty/cp-1"},
            "phone": "+79101112233",
            "name": "Анна",
        },
        "positions": [
            {
                "assortment": {"meta": {"id": "prod-1"}},
                "quantity": 1,
                "price": 10000,
                "discountedPrice": 9000,
            }
        ],
        "bonusProgram": {"bonusValueToSpend": 1000, "bonusValueToEarn": 0},
    }
    body.update(kwargs)
    return body


class MoySkladLoyaltyServiceTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _record):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        for table in (
            LoyaltyAccount.__table__,
            BonusGrant.__table__,
            BonusOperation.__table__,
            LoyaltyPosDocument.__table__,
            GiftCertificate.__table__,
            GiftCertificateTransaction.__table__,
        ):
            table.create(engine)
        self.Session = sessionmaker(bind=engine, autoflush=False)
        self.engine = engine
        self.addCleanup(engine.dispose)

    def db(self):
        session = self.Session()
        self.addCleanup(session.close)
        return session

    def _client(self, db, *, amount=5000, discount=10):
        account, grant = issue_grant(
            db,
            phone="+79101112233",
            amount=amount,
            name="Анна",
            issued_on=date(2027, 1, 1),
        )
        if discount:
            update_account(db, account.id, discount_percent=discount, fields={"discount_percent"})
        db.commit()
        return account, grant

    def test_recalc_spending_and_unknown(self):
        db = self.db()
        self._client(db)
        payload = recalc_sale(
            db,
            {
                "agent": {"phone": "+79101112233", "meta": {"id": "cp-1"}},
                "positions": [
                    {"assortment": {"meta": {"id": "prod-1"}}, "quantity": 1, "price": 10000}
                ],
                "bonusProgram": {"transactionType": "SPENDING"},
            },
        )
        self.assertEqual(payload["bonusProgram"]["bonusValueToSpend"], 4500)
        self.assertTrue(payload["needVerification"])
        unknown = recalc_sale(
            db,
            {
                "agent": {"phone": "+79000000000"},
                "positions": [
                    {"assortment": {"meta": {"id": "prod-1"}}, "quantity": 1, "price": 10000}
                ],
                "bonusProgram": {"transactionType": "SPENDING"},
            },
        )
        self.assertEqual(unknown["bonusProgram"]["bonusValueToSpend"], 0)
        self.assertEqual(unknown["positions"][0]["discountedPrice"], 10000)

    def test_sale_spends_fifo_and_repeat_is_idempotent(self):
        db = self.db()
        account, grant = self._client(db, amount=3000)
        apply_sale(db, _sale_body(), STORE)
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 2000)
        apply_sale(db, _sale_body(), STORE)
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 2000)
        ops = db.scalars(select(BonusOperation).where(BonusOperation.kind == "SPEND")).all()
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0].sale_ref, "sale-1")

    def test_sale_shortage_still_records_issue(self):
        db = self.db()
        _account, grant = self._client(db, amount=200)
        apply_sale(db, _sale_body(bonusProgram={"bonusValueToSpend": 1000}), STORE)
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 0)
        doc = db.scalar(select(LoyaltyPosDocument))
        self.assertEqual(doc.bonus_applied, 200)
        self.assertIn("Недостаточно бонусов", doc.issue or "")

    def test_return_restores_bonus(self):
        db = self.db()
        _account, grant = self._client(db, amount=3000)
        apply_sale(db, _sale_body(), STORE)
        db.commit()
        apply_return(
            db,
            {
                "retailStore": {"meta": {"id": STORE}},
                "name": "ret-1",
                "moment": "2027-01-11 12:00:00",
                "meta": {"id": "return-1"},
                "demand": {"meta": {"id": "sale-1"}},
                "positions": [
                    {
                        "assortment": {"meta": {"id": "prod-1"}},
                        "quantity": 1,
                        "price": 10000,
                        "discountedPrice": 9000,
                    }
                ],
            },
            STORE,
        )
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 3000)
        apply_return(
            db,
            {
                "meta": {"id": "return-1"},
                "demand": {"meta": {"id": "sale-1"}},
                "moment": "2027-01-11 12:00:00",
            },
            STORE,
        )
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 3000)

    def test_return_without_sale_does_not_touch_bonus(self):
        db = self.db()
        _account, grant = self._client(db, amount=3000)
        apply_return(
            db,
            {
                "meta": {"id": "return-missing"},
                "demand": {"meta": {"id": "no-such-sale"}},
                "moment": "2027-01-11 12:00:00",
            },
            STORE,
        )
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 3000)
        doc = db.scalar(select(LoyaltyPosDocument).where(LoyaltyPosDocument.kind == "RETURN"))
        self.assertEqual(doc.issue, "Продажа не найдена")

    def test_cancel_grant_uses_wallet_lock(self):
        db = self.db()
        _account, grant = self._client(db, amount=1000, discount=None)
        cancel_grant(db, grant.id, reason="ошибка")
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 0)

    def _paid_cert(self, db, *, amount=5000):
        cert = GiftCertificate(
            id=new_ulid(),
            code="AN-000123",
            public_slug="slug123",
            nominal=amount,
            amount=amount,
            phone="79101112233",
            status="ACTIVE",
            created_at=date(2027, 1, 1),
            indefinite=True,
            kind="paid",
        )
        db.add(cert)
        db.flush()
        tran = GiftCertificateTransaction(
            id=1,
            cert_id=cert.id,
            amount=-amount,
            confirm_code="1234",
            status=GiftTransactionStatus.OPENED.value,
        )
        db.add(tran)
        db.flush()
        cert.actual_tran_id = tran.id
        db.commit()
        return cert, tran

    def test_giftcard_requires_pos_confirm(self):
        db = self.db()
        cert, _tran = self._paid_cert(db)
        lookup = giftcard_lookup(db, "AN-000123")
        self.assertEqual(lookup["status"], "INVALID")
        confirm_certificate_for_pos(db, cert, "1234")
        db.commit()
        lookup = giftcard_lookup(db, "AN-000123")
        self.assertEqual(lookup["status"], "CAN_BE_USED")
        self.assertEqual(lookup["currentBalance"], 500000)
        self.assertEqual(lookup["id"], ulid_to_uuid(cert.id))

    def test_sale_redeems_confirmed_certificate(self):
        db = self.db()
        cert, tran = self._paid_cert(db)
        confirm_certificate_for_pos(db, cert, "1234")
        db.commit()
        apply_sale(
            db,
            _sale_body(
                meta={"id": "sale-cert"},
                bonusProgram={"bonusValueToSpend": 0},
                giftCards=[{"id": ulid_to_uuid(cert.id), "name": cert.code, "paymentSum": 200000}],
            ),
            STORE,
        )
        db.commit()
        db.refresh(cert)
        db.refresh(tran)
        self.assertEqual(cert.amount, 3000)
        self.assertEqual(tran.status, GiftTransactionStatus.DONE.value)
        self.assertEqual(tran.amount, -2000)

    def test_two_partial_returns_restore_all_bonuses(self):
        db = self.db()
        _account, grant = self._client(db, amount=3000)
        sale = _sale_body(
            positions=[
                {
                    "assortment": {"meta": {"id": "prod-1"}},
                    "quantity": 1,
                    "price": 10000,
                    "discountedPrice": 4500,
                },
                {
                    "assortment": {"meta": {"id": "prod-2"}},
                    "quantity": 1,
                    "price": 10000,
                    "discountedPrice": 4500,
                },
            ]
        )
        apply_sale(db, sale, STORE)
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 2000)
        apply_return(
            db,
            {
                "meta": {"id": "return-a"},
                "demand": {"meta": {"id": "sale-1"}},
                "moment": "2027-01-11 12:00:00",
                "positions": [
                    {
                        "assortment": {"meta": {"id": "prod-1"}},
                        "quantity": 1,
                        "discountedPrice": 4500,
                    }
                ],
            },
            STORE,
        )
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 2500)
        apply_return(
            db,
            {
                "meta": {"id": "return-b"},
                "demand": {"meta": {"id": "sale-1"}},
                "moment": "2027-01-12 12:00:00",
                "positions": [
                    {
                        "assortment": {"meta": {"id": "prod-2"}},
                        "quantity": 1,
                        "discountedPrice": 4500,
                    }
                ],
            },
            STORE,
        )
        db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 3000)

    def test_return_of_excluded_item_keeps_bonuses(self):
        db = self.db()
        _account, grant = self._client(db, amount=3000)
        with patch(
            "app.services.moysklad_loyalty.excluded_product_ids",
            return_value={"skip"},
        ):
            apply_sale(
                db,
                _sale_body(
                    positions=[
                        {
                            "assortment": {"meta": {"id": "prod-1"}},
                            "quantity": 1,
                            "price": 10000,
                            "discountedPrice": 9000,
                        },
                        {
                            "assortment": {"meta": {"id": "skip"}},
                            "quantity": 1,
                            "price": 5000,
                            "discountedPrice": 5000,
                        },
                    ]
                ),
                STORE,
            )
            db.commit()
            apply_return(
                db,
                {
                    "meta": {"id": "return-skip"},
                    "demand": {"meta": {"id": "sale-1"}},
                    "moment": "2027-01-11 12:00:00",
                    "positions": [
                        {
                            "assortment": {"meta": {"id": "skip"}},
                            "quantity": 1,
                            "discountedPrice": 5000,
                        }
                    ],
                },
                STORE,
            )
            db.commit()
        db.refresh(grant)
        self.assertEqual(grant.remaining, 2000)

    def test_return_to_expired_grant_keeps_journal(self):
        db = self.db()
        account, grant = issue_grant(
            db,
            phone="+79101112233",
            amount=3000,
            name="Анна",
            issued_on=date(2026, 10, 10),
            months=3,
        )
        db.commit()
        apply_sale(db, _sale_body(moment="2027-01-10 12:00:00"), STORE)
        db.commit()
        apply_return(
            db,
            {
                "meta": {"id": "return-expired"},
                "demand": {"meta": {"id": "sale-1"}},
                "moment": "2027-01-11 12:00:00",
                "positions": [
                    {
                        "assortment": {"meta": {"id": "prod-1"}},
                        "quantity": 1,
                        "discountedPrice": 9000,
                    }
                ],
            },
            STORE,
        )
        db.commit()
        db.refresh(grant)
        self.assertTrue(journal_matches_remaining(db, grant))
        restored = db.scalar(select(BonusGrant).where(BonusGrant.source == "moysklad"))
        self.assertIsNotNone(restored)
        self.assertEqual(restored.remaining, 1000)
        self.assertEqual(account.id, restored.account_id)

    def test_late_certificate_sale_still_charges(self):
        db = self.db()
        cert, tran = self._paid_cert(db)
        confirm_certificate_for_pos(db, cert, "1234")
        tran.time = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()
        lookup = giftcard_lookup(db, "AN-000123")
        self.assertEqual(lookup["status"], "INVALID")
        apply_sale(
            db,
            _sale_body(
                meta={"id": "sale-late-cert"},
                bonusProgram={"bonusValueToSpend": 0},
                giftCards=[{"id": ulid_to_uuid(cert.id), "name": cert.code, "paymentSum": 200000}],
            ),
            STORE,
        )
        db.commit()
        db.refresh(cert)
        self.assertEqual(cert.amount, 3000)

    def test_zero_payment_sum_does_not_charge_certificate(self):
        db = self.db()
        cert, _tran = self._paid_cert(db)
        confirm_certificate_for_pos(db, cert, "1234")
        db.commit()
        apply_sale(
            db,
            _sale_body(
                meta={"id": "sale-zero-cert"},
                bonusProgram={"bonusValueToSpend": 0},
                giftCards=[{"id": ulid_to_uuid(cert.id), "name": cert.code, "paymentSum": 0}],
            ),
            STORE,
        )
        db.commit()
        db.refresh(cert)
        self.assertEqual(cert.amount, 5000)
        doc = db.scalar(select(LoyaltyPosDocument).where(LoyaltyPosDocument.external_id == "sale-zero-cert"))
        self.assertIn("сумма оплаты не указана", doc.issue or "")

    def test_unknown_client_sale_records_issue(self):
        db = self.db()
        apply_sale(
            db,
            _sale_body(agent={"phone": "+79000000000"}, bonusProgram={"bonusValueToSpend": 1000}),
            STORE,
        )
        db.commit()
        doc = db.scalar(select(LoyaltyPosDocument))
        self.assertEqual(doc.bonus_applied, 0)
        self.assertIsNotNone(get_account_by_phone(db, "+79000000000"))
        self.assertIn("Недостаточно бонусов", doc.issue or "")

    def test_verify_does_not_bind_counterparty(self):
        db = self.db()
        account, _grant = self._client(db, amount=1000)
        with patch.object(settings, "mts_sms_enabled", False), patch(
            "app.services.moysklad_loyalty.send_text_sms",
            return_value={"sent": False},
        ):
            payload = verify_spend(
                db,
                {
                    "phone": "+79101112233",
                    "counterpartyId": "unverified-id",
                    "retailStore": {"meta": {"id": STORE}},
                },
            )
        db.commit()
        db.refresh(account)
        self.assertEqual(len(payload["verificationCode"]), 4)
        self.assertNotIn(payload["verificationCode"], payload["messageForCashier"])
        self.assertIsNone(account.ms_counterparty_id)

    def test_marketing_certificate_invalid_on_pos_and_converts(self):
        db = self.db()
        cert = GiftCertificate(
            id=new_ulid(),
            code="AN-000200",
            public_slug="slug200",
            nominal=1500,
            amount=1500,
            phone="+79101112233",
            status="ACTIVE",
            created_at=date(2027, 1, 1),
            indefinite=False,
            period=30,
            kind="marketing",
        )
        db.add(cert)
        db.commit()
        lookup = giftcard_lookup(db, "AN-000200")
        self.assertEqual(lookup["status"], "INVALID")
        convert_certificate_to_bonuses(db, cert, employee="Оля")
        db.commit()
        db.refresh(cert)
        self.assertEqual(cert.amount, 0)
        grant = db.scalar(select(BonusGrant).where(BonusGrant.source == "certificate"))
        self.assertEqual(grant.amount, 1500)
        self.assertEqual(grant.campaign, "CERT:AN-000200")
        self.assertEqual(grant.expires_on, date(2027, 1, 1) + timedelta(days=29))

    def test_fractional_marketing_rejected(self):
        db = self.db()
        cert = GiftCertificate(
            id=new_ulid(),
            code="AN-000201",
            public_slug="slug201",
            nominal=1500.5,
            amount=1500.5,
            phone="+79101112233",
            status="ACTIVE",
            created_at=moscow_today(),
            indefinite=True,
            kind="marketing",
        )
        db.add(cert)
        db.commit()
        with self.assertRaises(LoyaltyApiError):
            convert_certificate_to_bonuses(db, cert)


if __name__ == "__main__":
    unittest.main()
