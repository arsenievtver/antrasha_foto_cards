"""Vendor API решения МойСклад: JWT, установка и окно настройки. SQLite в памяти."""

from __future__ import annotations

import time
import unittest
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from jose import jwt
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import get_db
from app.models.moysklad_vendor import MoyskladVendorInstall, MoyskladVendorJwt
from app.routers import moysklad_vendor
from tests.asgi_client import asgi_request

APP_ID = "5f3c5489-6a17-48b7-9fe5-b2000eb807fe"
ACCOUNT_ID = "f088b0a7-9490-4a57-b804-393163e7680f"
SECRET = "vendor-secret"
APP_UID = "antrasha-loyalty.antrasha"


def _token(secret: str = SECRET, jti: str | None = None) -> str:
    now = int(time.time())
    return jwt.encode(
        {"iat": now, "exp": now + 120, "jti": jti or uuid.uuid4().hex},
        secret,
        algorithm="HS256",
    )


class MoySkladVendorTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _record):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        MoyskladVendorInstall.__table__.create(engine)
        MoyskladVendorJwt.__table__.create(engine)
        self.Session = sessionmaker(bind=engine, autoflush=False)
        self.engine = engine
        self.addCleanup(engine.dispose)

        app = FastAPI()
        app.include_router(moysklad_vendor.router)

        def _db():
            session = self.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = _db
        self.app = app
        self.settings_patch = patch.multiple(
            settings,
            moysklad_vendor_app_id=APP_ID,
            moysklad_vendor_app_uid=APP_UID,
            moysklad_vendor_secret_key=SECRET,
            moysklad_loyalty_token="loyalty-secret",
            moysklad_loyalty_retail_store_ids="store-1",
        )
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)

    def _headers(self, token: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {token or _token()}"}

    def test_disabled_without_secret(self):
        with patch.multiple(settings, moysklad_vendor_secret_key=""):
            status, _body = asgi_request(
                self.app,
                "PUT",
                f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
                json_body={"cause": "Install"},
            )
        self.assertEqual(status, 404)

    def test_bad_jwt_401(self):
        status, _body = asgi_request(
            self.app,
            "PUT",
            f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
            headers=self._headers(_token("wrong")),
            json_body={"cause": "Install"},
        )
        self.assertEqual(status, 401)

    def test_install_requires_settings_and_replay_rejected(self):
        token = _token(jti="same-jti")
        status, body = asgi_request(
            self.app,
            "PUT",
            f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
            headers=self._headers(token),
            json_body={
                "cause": "Install",
                "appUid": APP_UID,
                "accountName": "antrasha",
                "access": [{"access_token": "remap-token"}],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "SettingsRequired")
        replay, _ = asgi_request(
            self.app,
            "PUT",
            f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
            headers=self._headers(token),
            json_body={"cause": "Install"},
        )
        self.assertEqual(replay, 401)
        db = self.Session()
        row = db.query(MoyskladVendorInstall).one()
        self.assertEqual(row.access_token, "remap-token")
        db.close()

    def test_uninstall_then_status_404(self):
        asgi_request(
            self.app,
            "PUT",
            f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
            headers=self._headers(),
            json_body={"cause": "Install"},
        )
        status, _ = asgi_request(
            self.app,
            "DELETE",
            f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
            headers=self._headers(),
            json_body={"cause": "Uninstall"},
        )
        self.assertEqual(status, 200)
        gone, _ = asgi_request(
            self.app,
            "GET",
            f"/moysklad/vendor/1.0/apps/{APP_ID}/{ACCOUNT_ID}",
            headers=self._headers(),
        )
        self.assertEqual(gone, 404)

    def test_iframe_page_opens(self):
        status, body = asgi_request(self.app, "GET", "/moysklad/vendor/iframe")
        self.assertEqual(status, 200)
        self.assertIn("ANTRASHA", body if isinstance(body, str) else "")


if __name__ == "__main__":
    unittest.main()
