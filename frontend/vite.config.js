import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 本地联调：浏览器同源访问 /api，由 Vite 代理到后端（容器内仍由 nginx 代理）。
const apiTarget = process.env.VITE_API_TARGET || "http://127.0.0.1:12900";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      "/api": { target: apiTarget, changeOrigin: true },
    },
  },
  preview: {
    host: true,
    port: 4173,
    proxy: {
      "/api": { target: apiTarget, changeOrigin: true },
    },
  },
});
