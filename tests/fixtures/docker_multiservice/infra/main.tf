provider "aws" {
  region = "eu-west-1"
}

resource "aws_db_instance" "orders" {
  engine         = "postgres"
  instance_class = "db.t4g.micro"
}

resource "aws_s3_bucket" "exports" {
  bucket = "order-exports"
}

resource "aws_ecs_cluster" "main" {
  name = "orders"
}

resource "aws_ecs_service" "api" {
  name    = "orders-api"
  cluster = aws_ecs_cluster.main.id
}

resource "aws_ecs_service" "worker" {
  name    = "orders-worker"
  cluster = aws_ecs_cluster.main.id
  depends_on = [aws_s3_bucket.exports]
}
