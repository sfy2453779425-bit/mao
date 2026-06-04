import unittest

from stable_enter import proxy_config_from_values


class ProxyConfigTests(unittest.TestCase):
    def test_empty_proxy_values_disable_proxy(self):
        self.assertIsNone(proxy_config_from_values("", "", ""))

    def test_server_only_proxy(self):
        self.assertEqual(
            proxy_config_from_values("socks5://127.0.0.1:1080", "", ""),
            {"server": "socks5://127.0.0.1:1080"},
        )

    def test_proxy_credentials_are_optional(self):
        self.assertEqual(
            proxy_config_from_values("http://hk.example:8080", "user", "pass"),
            {"server": "http://hk.example:8080", "username": "user", "password": "pass"},
        )


if __name__ == "__main__":
    unittest.main()
