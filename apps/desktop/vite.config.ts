import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    watch: {
      // Cargo writes and locks .exe files here during Tauri development.
      // They are build artifacts, never React source files.
      ignored: ["**/src-tauri/target/**"]
    }
  }
});
