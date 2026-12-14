import unittest
from unittest.mock import Mock, patch

from api.support import _run_account_watcher_once


class AccountWatcherTests(unittest.TestCase):
    def test_cooling_expiring_account_only_refreshes_oauth_token(self):
        pool = Mock()
        pool.list_limited_tokens.return_value = ["cooling", "due"]
        pool.list_limited_tokens_due.return_value = ["due"]
        pool.list_normal_tokens.return_value = ["normal"]
        pool.list_expiring_access_tokens.return_value = ["cooling", "normal", "expiring-only"]
        pool.list_refresh_token_keepalive_tokens.return_value = ["cooling", "keepalive"]
        pool.keepalive_refresh_tokens.return_value = {"errors": []}

        with patch("api.support.account_service", pool):
            _run_account_watcher_once()

        pool.refresh_accounts.assert_called_once_with(["due", "normal"])
        pool.refresh_expiring_access_tokens.assert_called_once_with(["cooling", "expiring-only"])
        pool.keepalive_refresh_tokens.assert_called_once_with(["keepalive"])


if __name__ == "__main__":
    unittest.main()
