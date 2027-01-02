import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The bundle goes into static/build/, which FastAPI serves at /static/build/.
// Fixed file names, so results.html can load them without a manifest.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../static/build",
    emptyOutDir: true,
    rollupOptions: {
      input: "src/route-map.jsx",
      output: {
        entryFileNames: "route-map.js",
        chunkFileNames: "[name].js",
        assetFileNames: "[name][extname]",
      },
    },
  },
});
