import base64
import json
import os
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import ydb

MENU = json.loads(Path(__file__).with_name("menu.json").read_text())
PRICES = {row["id"]: Decimal(row["price"]) for row in MENU}
STATES = {"CREATED", "COOKING", "DELIVERING", "COMPLETED", "CANCELLED"}


@lru_cache(maxsize=1)
def pool():
    driver = ydb.Driver(connection_string=os.environ["YDB_URL"],
                        credentials=ydb.iam.MetadataUrlCredentials())
    driver.wait(timeout=8)
    return ydb.QuerySessionPool(driver, size=2)


def query(sql, **params):
    return pool().execute_with_retries(sql, {"$" + k: (v, ydb.PrimitiveType.Utf8)
                                            for k, v in params.items()})


def schema(event, context):
    query("""CREATE TABLE IF NOT EXISTS eats_orders (
        id Utf8 NOT NULL, created_at Utf8 NOT NULL, status Utf8 NOT NULL,
        items Utf8 NOT NULL, total_price Utf8 NOT NULL, PRIMARY KEY (id)
    )""")
    return "schema-ready"


def decode(row):
    return dict(row, items=json.loads(row["items"]))


def create_order(data):
    lines = data.get("items")
    if not isinstance(lines, list) or not 1 <= len(lines) <= len(MENU):
        raise ValueError
    items = {}
    total = Decimal(0)
    for line in lines:
        if not isinstance(line, dict):
            raise ValueError
        key, qty = line.get("menu_item_id"), line.get("quantity")
        if (type(key) is not int or key not in PRICES or key in items
                or type(qty) is not int or not 1 <= qty <= 99):
            raise ValueError
        total += PRICES[key] * qty
        items[key] = dict(id=key, menu_item_id=key, quantity=qty, price_at_order=str(PRICES[key]))
    row = dict(id=secrets.token_hex(8), created_at=datetime.now(timezone.utc).isoformat(),
               items=json.dumps(list(items.values())), total_price=str(total), status="CREATED")
    query("""DECLARE $id AS Utf8; DECLARE $created_at AS Utf8; DECLARE $items AS Utf8;
        DECLARE $total_price AS Utf8; DECLARE $status AS Utf8;
        INSERT INTO eats_orders (id, created_at, items, total_price, status)
        VALUES ($id, $created_at, $items, $total_price, $status)""", **row)
    return decode(row)


def route(event):
    path = event["path"]
    method = event["httpMethod"]
    args = event.get("queryStringParameters") or {}
    if method == "GET" and path == "/api/v1/menu":
        return 200, [m for m in MENU if not args.get("category") or m["category"] == args["category"]]
    if method == "GET" and path == "/api/v1/orders":
        status = args.get("status", "").upper()
        rows = query("""DECLARE $status AS Utf8;
            SELECT * FROM eats_orders WHERE $status = '' OR status = $status
            ORDER BY created_at DESC LIMIT 50""", status=status)[0].rows
        return 200, [decode(r) for r in rows]
    body = event.get("body") or "{}"
    if len(body) > 16384:
        raise ValueError
    data = json.loads(base64.b64decode(body) if event.get("isBase64Encoded") else body)
    if not isinstance(data, dict):
        raise ValueError
    if method == "POST" and path == "/api/v1/orders":
        return 201, create_order(data)
    match = re.fullmatch(r"/api/v1/orders/([0-9a-f]{16})/status", path)
    if method == "PATCH" and match:
        status = str(data.get("status")).upper()
        if status not in STATES:
            raise ValueError
        params = dict(id=match[1])
        query("""DECLARE $id AS Utf8; DECLARE $status AS Utf8;
            UPDATE eats_orders SET status = $status WHERE id = $id""", status=status, **params)
        rows = query("DECLARE $id AS Utf8; SELECT * FROM eats_orders WHERE id = $id", **params)[0].rows
        if rows:
            return 200, decode(rows[0])
    return 404, {"detail": "Не найдено"}


def handler(event, context):
    try:
        code, result = route(event)
    except ValueError:
        code, result = 400, {"detail": "Проверьте состав заказа и количество (1–99)"}
    return {"statusCode": code, "headers": {"Content-Type": "application/json",
            "X-Backend-Version": os.environ["VERSION"], "Cache-Control": "no-store"},
            "body": json.dumps(result, ensure_ascii=False)}
