import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      "/api": { target: "http://127.0.0.1:8765", changeOrigin: true },
      "/ws": { target: "http://127.0.0.1:8765", ws: true },
    },
  },
  build: {
    outDir: "../backend/static",
    emptyOutDir: true,
    chunkSizeWarningLimit: 600, // Three.js is 576 kB minified / 147 kB gzip for the required local 3D stage.
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/node_modules/three/")) return "three-engine";
          if (id.includes("/node_modules/@pixiv/three-vrm/")) return "vrm-engine";
          if (/\/node_modules\/(react|react-dom|scheduler|zustand)\//.test(id)) return "ui-vendor";
          if (id.includes("/node_modules/lucide-react/")) return "icons";
        },
      },
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
  },
});
