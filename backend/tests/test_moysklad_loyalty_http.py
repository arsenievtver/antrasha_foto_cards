"""HTTP LoyaltyAPI: выключение, токен, касса и формат ошибок."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import FastAPI
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import get_db
from app.models.gift_certificate import GiftCertificate, GiftCertificateTransaction
from app.models.loyalty import BonusGrant, BonusOperation, LoyaltyAccount
from app.models.loyalty_pos import LoyaltyPosDocument
from app.routers import moysklad_loyalty
from tests.asgi_client import asgi_request

TOKEN = "loyalty-secret"
STORE = "store-1"
PREFIX = "/moysklad/loyalty/1.0"


class LoyaltyHttpTests(unittest.TestCase):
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

        app = FastAPI()
        app.include_router(moysklad_loyalty.router)

        def _db():
            session = self.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = _db
        self.app = app

    def _on(self):
        return patch.multiple(
            settings,
            moysklad_loyalty_token=TOKEN,
            moysklad_loyalty_retail_store_ids=STORE,
        )

    def test_disabled_returns_404(self):
        with patch.multiple(
            settings,
            moysklad_loyalty_token="",
            moysklad_loyalty_retail_store_ids="",
        ):
            status, _body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/retaildemand/recalc",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={},
            )
        self.assertEqual(status, 404)

    def test_wrong_token_401(self):
        with self._on():
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty/detail",
                headers={"Lognex-Discount-API-Auth-Token": "nope"},
                json_body={"retailStore": {"meta": {"id": STORE}}},
            )
        self.assertEqual(status, 401)
        self.assertEqual(body["errors"][0]["code"], 1001)

    def test_unknown_store_403(self):
        with self._on():
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty/detail",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={"retailStore": {"meta": {"id": "other"}}},
            )
        self.assertEqual(status, 403)
        self.assertEqual(body["errors"][0]["code"], 1002)

    def test_search_and_register_verify_are_404(self):
        with self._on():
            status, _body = asgi_request(
                self.app,
                "GET",
                f"{PREFIX}/counterparty",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                query={"retailStoreId": STORE, "search": "910"},
            )
            self.assertEqual(status, 404)
            status, _body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty/verify",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={},
            )
            self.assertEqual(status, 404)

    def test_create_counterparty_and_balance(self):
        with self._on():
            status, _body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={
                    "retailStore": {"meta": {"id": STORE}},
                    "phone": "8 910 111-22-33",
                    "legalFirstName": "Анна",
                    "meta": {"id": "cp-1", "href": "/counterparty/cp-1"},
                },
            )
            self.assertEqual(status, 201)
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty/detail",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={
                    "retailStore": {"meta": {"id": STORE}},
                    "phone": "+79101112233",
                    "meta": {"id": "cp-1"},
                },
            )
        self.assertEqual(status, 200)
        self.assertEqual(body["bonusProgram"]["agentBonusBalance"], 0)

    def test_negative_spend_412(self):
        with self._on():
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/retaildemand/recalc",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={
                    "retailStore": {"meta": {"id": STORE}},
                    "agent": {"phone": "+79101112233"},
                    "positions": [],
                    "bonusProgram": {
                        "transactionType": "SPENDING",
                        "preferredBonusToSpend": -5,
                    },
                },
            )
        self.assertEqual(status, 412)
        self.assertEqual(body["errors"][0]["code"], 1004)

    def test_sale_returns_201(self):
        with self._on():
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/retaildemand",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={
                    "retailStore": {"meta": {"id": STORE}},
                    "name": "1",
                    "moment": "2027-01-10 12:00:00",
                    "meta": {"id": "sale-http"},
                    "positions": [],
                    "bonusProgram": {"bonusValueToSpend": 0},
                },
            )
        self.assertEqual(status, 201)
        self.assertIsNone(body)

    def test_non_ascii_token_401(self):
        with self._on():
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty/detail",
                headers={"Lognex-Discount-API-Auth-Token": "секрет"},
                json_body={"retailStore": {"meta": {"id": STORE}}},
            )
        self.assertEqual(status, 401)
        self.assertEqual(body["errors"][0]["code"], 1001)

    def test_verify_returns_code_without_cashier_leak(self):
        with self._on():
            status, _body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/counterparty",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={
                    "retailStore": {"meta": {"id": STORE}},
                    "phone": "+79101112233",
                    "legalFirstName": "Анна",
                },
            )
            self.assertEqual(status, 201)
            with patch.object(settings, "mts_sms_enabled", False), patch(
                "app.services.moysklad_loyalty.send_text_sms",
                return_value={"sent": False},
            ):
                status, body = asgi_request(
                    self.app,
                    "POST",
                    f"{PREFIX}/retaildemand/verify",
                    headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                    json_body={
                        "retailStore": {"meta": {"id": STORE}},
                        "phone": "+79101112233",
                        "counterpartyId": "cp-1",
                    },
                )
        self.assertEqual(status, 200)
        self.assertEqual(len(body["verificationCode"]), 4)
        self.assertNotIn(body["verificationCode"], body["messageForCashier"])

    def test_verify_unknown_client_412(self):
        with self._on():
            status, body = asgi_request(
                self.app,
                "POST",
                f"{PREFIX}/retaildemand/verify",
                headers={"Lognex-Discount-API-Auth-Token": TOKEN},
                json_body={
                    "retailStore": {"meta": {"id": STORE}},
                    "phone": "+79000000000",
                    "counterpartyId": "missing",
                },
            )
        self.assertEqual(status, 412)
        self.assertEqual(body["errors"][0]["code"], 1004)


if __name__ == "__main__":
    unittest.main()
