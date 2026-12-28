import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["verifier/*.test.mts"],
    // setup 在 harness.mts（默认导出 setup，exit 钩子回收桩+服务）——
    // verifier 文件数契约 = 7（TASK §7）
    globalSetup: ["verifier/harness.mts"],
    testTimeout: 120000,
    hookTimeout: 300000,
    teardownTimeout: 60000,
    fileParallelism: false,
    sequence: { concurrent: false },
    environment: "node",
  },
});