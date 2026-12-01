import json
import os

import boto3
import psycopg2
import redis

from exporter import build_csv


def main() -> None:
    queue = redis.Redis.from_url(os.environ["REDIS_URL"])
    s3 = boto3.client("s3", endpoint_url=os.environ.get("AWS_ENDPOINT_URL"))
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    while True:
        _, raw = queue.blpop("bull:order-exports:wait")
        job = json.loads(raw)
        csv_body = build_csv(conn, job["orderId"])
        s3.put_object(Bucket="order-exports", Key=f"{job['orderId']}.csv", Body=csv_body)


if __name__ == "__main__":
    main()
