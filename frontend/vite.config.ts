import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

const API = process.env.VITE_API_TARGET ?? "http://127.0.0.1:8091";

// Dashboard on :5173; /api, /media and /ws/live are proxied to the FastAPI server on :8091,
// so the session cookie stays first-party.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  server: {
    port: 5173,
    host: true,
    proxy: {
      "/api": { target: API, changeOrigin: false },
      "/media": { target: API, changeOrigin: false },
      "/ws": { target: API.replace(/^http/, "ws"), ws: true },
    },
  },
  preview: {
    port: 4173,
    proxy: {
      "/api": { target: API, changeOrigin: false },
      "/media": { target: API, changeOrigin: false },
      "/ws": { target: API.replace(/^http/, "ws"), ws: true },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          react: ["react", "react-dom", "react-router-dom", "@tanstack/react-query"],
          charts: ["recharts"],
          radix: ["@radix-ui/react-dialog", "@radix-ui/react-alert-dialog", "@radix-ui/react-tabs", "@radix-ui/react-switch"],
        },
      },
    },
  },
});
