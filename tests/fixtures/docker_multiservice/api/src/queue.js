const { Queue } = require("bullmq");
const IORedis = require("ioredis");

const connection = new IORedis(process.env.REDIS_URL);
const exportQueue = new Queue("order-exports", { connection });

module.exports = { exportQueue };
