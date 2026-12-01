const express = require("express");
const db = require("../db");
const { exportQueue } = require("../queue");

const router = express.Router();

router.get("/", async (_req, res) => {
  const { rows } = await db.query("SELECT * FROM orders ORDER BY created_at DESC");
  res.json(rows);
});

router.post("/:id/export", async (req, res) => {
  await exportQueue.add("export-order", { orderId: req.params.id });
  res.status(202).end();
});

module.exports = router;
