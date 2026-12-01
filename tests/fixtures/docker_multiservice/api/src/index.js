const express = require("express");
const ordersRouter = require("./routes/orders");
const { requireAuth } = require("./middleware/auth");

const app = express();
app.use(express.json());
app.use(requireAuth);
app.use("/orders", ordersRouter);

app.get("/healthz", (_req, res) => res.send("ok"));

app.listen(3000);
