import tailwindcss from "@tailwindcss/vite";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.VITE_API_PROXY ?? "http://localhost:8000";
  const proxy = {
    "/api/v1": { target, changeOrigin: true, ws: true },
  };

  return {
    plugins: [tailwindcss()],
    server: { proxy },
    preview: { proxy },
  };
});
