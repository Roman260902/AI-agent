import sqlite3
from datetime import date
from typing import Any


SHOP_DATE = date(2026, 12, 15)
REFUND_PAYMENT_CUTOFF = date(2026, 12, 1)
CUSTOMER_ORDERS = """
    SELECT
        orders.id AS order_id,
        courses.title AS course_title,
        orders.status,
        orders.amount,
        orders.created_at AS payment_date,
        orders.progress_pct,
        courses.start_date
    FROM orders
    JOIN customers ON customers.id = orders.customer_id
    JOIN courses ON courses.id = orders.course_id
    WHERE customers.email = ?
"""


def _require_email(session_email: str | None) -> str:
    email = session_email.strip() if session_email else ""
    if not email:
        raise ValueError("Для поиска заказов нужен email покупателя.")
    return email


def get_order(
    connection: sqlite3.Connection,
    order_id: str,
    *,
    session_email: str | None,
) -> dict[str, Any] | None:
    """Вернуть заказ покупателя из текущей сессии, если он найден."""
    email = _require_email(session_email)

    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    try:
        cursor.execute(
            CUSTOMER_ORDERS + " AND orders.id = ?",
            (email, order_id.strip()),
        )
        order = cursor.fetchone()
        return dict(order) if order is not None else None
    finally:
        cursor.close()


def list_orders(
    connection: sqlite3.Connection,
    *,
    session_email: str | None,
) -> list[dict[str, Any]]:
    """Вернуть заказы покупателя из текущей сессии, начиная с последних."""
    email = _require_email(session_email)
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    try:
        cursor.execute(
            CUSTOMER_ORDERS + " ORDER BY orders.created_at DESC, orders.id",
            (email,),
        )
        return [dict(order) for order in cursor]
    finally:
        cursor.close()


def check_refund(
    connection: sqlite3.Connection,
    order_id: str,
    *,
    session_email: str | None,
) -> dict[str, Any]:
    """Проверить право на возврат без изменения базы."""
    order = get_order(connection, order_id, session_email=session_email)
    if order is None:
        return {"error": "not_found"}

    order_id = order["order_id"]
    existing_refund = connection.execute(
        "SELECT 1 FROM refunds WHERE order_id = ?", (order_id,)
    ).fetchone()
    if order["status"] == "refunded" or existing_refund is not None:
        return {"error": "already_refunded"}
    if order["status"] != "paid":
        return {"error": "not_paid"}

    if date.fromisoformat(order["start_date"]) <= SHOP_DATE:
        if date.fromisoformat(order["payment_date"]) < REFUND_PAYMENT_CUTOFF:
            return {"error": "payment_before_cutoff"}
        if order["progress_pct"] >= 30:
            return {"error": "progress_at_least_30"}
    return {"status": "eligible", "order_id": order_id, "amount": order["amount"]}


def refund_order(
    connection: sqlite3.Connection,
    order_id: str,
    *,
    session_email: str | None,
    reason: str = "по просьбе покупателя",
) -> dict[str, Any]:
    """Проверить правила и оформить возврат в одной транзакции."""
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        decision = check_refund(connection, order_id, session_email=session_email)
        if "error" in decision:
            return decision

        order_id = decision["order_id"]
        connection.execute(
            "INSERT INTO refunds (order_id, amount, created_at, reason) VALUES (?, ?, ?, ?)",
            (order_id, decision["amount"], SHOP_DATE.isoformat(), reason),
        )
        connection.execute(
            "UPDATE orders SET status = 'refunded' WHERE id = ?", (order_id,)
        )
    return {**decision, "status": "refunded", "working_days": "5–10"}
