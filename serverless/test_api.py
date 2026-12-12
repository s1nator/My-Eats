"""Offline API contract tests using a temporary package and mocked database."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

root = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run([sys.executable, root / "build.py", tmp, "api"], check=True)
    spec = importlib.util.spec_from_file_location("api", root / "api/index.py")
    api = importlib.util.module_from_spec(spec)
    api.__file__ = str(Path(tmp) / "index.py")
    spec.loader.exec_module(api)


class Contract(unittest.TestCase):
    def setUp(self):
        os.environ["VERSION"] = "v1-a"
        api.query = Mock()

    def call(self, method, path, body=None, code=200):
        response = api.handler(dict(path="/api/v1/" + path, httpMethod=method,
                                    body=json.dumps(body)), None)
        self.assertEqual(response["statusCode"], code)
        self.assertEqual(response["headers"]["X-Backend-Version"], "v1-a")
        return json.loads(response["body"])

    def test_orders(self):
        item = self.call("GET", "menu")[0]
        order = self.call("POST", "orders", {"customer_phone": "ignored", "items": [
            {"menu_item_id": item["id"], "quantity": 2, "price": 0}]}, 201)
        row = api.query.call_args.kwargs
        self.assertNotIn("customer_phone", row)
        self.assertEqual(float(order["total_price"]), 2 * float(item["price"]))
        api.query.return_value = [SimpleNamespace(rows=[row])]
        self.assertEqual(self.call("GET", "orders"), [order])
        row["status"] = "CANCELLED"
        result = self.call("PATCH", f"orders/{order['id']}/status", {"status": "cancelled"})
        self.assertEqual(result["status"], "CANCELLED")

    def test_invalid(self):
        for quantity in (0, 100, -1, True, 1.5):
            self.call("POST", "orders", {"items": [{"menu_item_id": 1, "quantity": quantity}]}, 400)
        self.call("POST", "schema", {}, 404)
        api.query.assert_not_called()


if __name__ == "__main__":
    unittest.main()
