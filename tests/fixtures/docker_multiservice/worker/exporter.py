def build_csv(conn, order_id):
    with conn.cursor() as cur:
        cur.execute("SELECT id, total FROM orders WHERE id = %s", (order_id,))
        return "\n".join(",".join(map(str, row)) for row in cur.fetchall())
