"""MCP кошелька: регистрация, права, без списания и удаления."""

from __future__ import annotations

import unittest
import uuid
from unittest.mock import MagicMock, patch

from app.mcp_procurement.registry import ToolArgumentError, ToolPermissionError, get_tool, list_tools
from app.mcp_procurement.server import handle_message
from app.services.mcp_keys import McpActor

import app.mcp_procurement.loyalty_tools  # noqa: F401,E402


def _actor(scope: str, role: str = "superuser") -> McpActor:
    return McpActor(
        key_id=uuid.uuid4(),
        owner_role=role,
        user_id=None if role == "superuser" else uuid.uuid4(),
        scope=scope,
    )


class LoyaltyMcpRegistryTests(unittest.TestCase):
    def test_read_key_sees_read_tools_only(self):
        names = [item["name"] for item in list_tools("read")]
        self.assertIn("list_bonus_accounts", names)
        self.assertIn("get_bonus_account", names)
        self.assertIn("calculate_bonus_check", names)
        self.assertNotIn("issue_bonus", names)
        self.assertNotIn("set_client_discount", names)
        self.assertNotIn("set_client_notes", names)
        self.assertNotIn("sync_loyalty_clients", names)
        self.assertNotIn("cancel_bonus_grant", names)
        self.assertNotIn("issue_bonuses_batch", names)
        self.assertIsNone(get_tool("spend_bonus"))
        self.assertFalse(any("delete" in name and "bonus" in name for name in names))

    def test_write_key_sees_write_tools(self):
        names = [item["name"] for item in list_tools("write")]
        for required in (
            "issue_bonus",
            "set_client_discount",
            "set_client_notes",
            "cancel_bonus_grant",
            "sync_loyalty_clients",
            "issue_bonuses_batch",
        ):
            self.assertIn(required, names)
        self.assertIsNone(get_tool("spend_bonuses"))
        self.assertIsNone(get_tool("delete_bonus_grant"))

    def test_instructions_mention_wallet_without_spend(self):
        response = handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            MagicMock(),
            _actor("read"),
        )
        text = response["result"]["instructions"]
        self.assertIn("list_bonus_accounts", text)
        self.assertIn("не списываются", text)
        self.assertIn("issue_bonuses_batch", text)

    def test_read_key_cannot_issue(self):
        response = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "issue_bonus",
                    "arguments": {"phone": "+79101112233", "amount": 1000},
                },
            },
            MagicMock(),
            _actor("read"),
        )
        self.assertTrue(response["result"]["isError"])
        self.assertIn("правом записи", response["result"]["content"][0]["text"])

    def test_batch_requires_superuser(self):
        tool = get_tool("issue_bonuses_batch")
        assert tool is not None
        with self.assertRaises(ToolPermissionError):
            tool.handler(
                MagicMock(),
                _actor("write", role="worker"),
                recipients=[{"phone": "+79101112233"}],
                amount=1000,
                campaign="VIP",
            )

    def test_get_requires_phone_or_id(self):
        tool = get_tool("get_bonus_account")
        assert tool is not None
        with self.assertRaises(ToolArgumentError):
            tool.handler(MagicMock(), _actor("read"))

    def test_calculate_requires_account(self):
        tool = get_tool("calculate_bonus_check")
        assert tool is not None
        with self.assertRaises(ToolArgumentError):
            tool.handler(MagicMock(), _actor("read"), list_amount=1000)

    @patch("app.mcp_procurement.loyalty_tools.issue_batch")
    def test_batch_dry_run_defaults_true(self, mock_batch):
        mock_batch.return_value = {"dry_run": True, "created_count": 0}
        tool = get_tool("issue_bonuses_batch")
        assert tool is not None
        db = MagicMock()
        tool.handler(
            db,
            _actor("write"),
            recipients=[{"phone": "+79101112233"}],
            amount=1000,
            campaign="VIP",
        )
        self.assertTrue(mock_batch.call_args.kwargs["dry_run"])
        db.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
