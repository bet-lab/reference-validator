/** Write only the three assets served by the installed Python package. */
import { readFileSync } from "node:fs";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

// Keep the bundled runtime notices in the single JavaScript file shipped with the wheel.
const notices = [
  "svelte/LICENSE.md",
  "@lucide/svelte/LICENSE",
  "valibot/LICENSE.md",
  "esm-env/LICENSE",
]
  .map((file) => readFileSync(`node_modules/${file}`, "utf8").trim())
  .join("\n\n");

export default defineConfig({
  plugins: [
    svelte({ configFile: false }),
    {
      name: "bundled-runtime-notices",
      /** Preserve runtime licenses after minification. */
      generateBundle(_, bundle) {
        const script = bundle["review.js"];
        if (script?.type !== "chunk") throw new Error("Missing review.js");
        script.code = `/*!\n${notices}\n*/\n${script.code}`;
      },
    },
  ],
  publicDir: false,
  build: {
    outDir: "../reference_validator",
    emptyOutDir: false,
    modulePreload: false,
    rolldownOptions: {
      input: "review.html",
      output: {
        entryFileNames: "review.js",
        assetFileNames: "review.[ext]",
      },
    },
  },
});
