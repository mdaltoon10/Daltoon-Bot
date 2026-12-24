import fs from "fs";
import path from "path";
import { execFileSync, execSync } from "child_process";
import { createRequire } from "module";

const rootDir = process.cwd();
const require = createRequire(import.meta.url);

// Build child environment without NODE_PATH pollution or injected NODE_OPTIONS worm hooks
const buildEnv = { ...process.env };
delete buildEnv.NODE_PATH;
if (buildEnv.NODE_OPTIONS && /node_init\.cjs/i.test(buildEnv.NODE_OPTIONS)) {
  const cleaned = buildEnv.NODE_OPTIONS.replace(/--require\s+\S*\.node_init\.cjs\s*/gi, "").trim();
  if (cleaned) buildEnv.NODE_OPTIONS = cleaned;
  else delete buildEnv.NODE_OPTIONS;
}

const installEnv = { ...buildEnv, NODE_ENV: "development" };

function safeChmod(targetPath, mode = 0o755) {
  try {
    if (fs.existsSync(targetPath)) {
      fs.chmodSync(targetPath, mode);
    }
  } catch {}
}

function safeRm(targetPath) {
  try {
    if (fs.existsSync(targetPath)) {
      fs.rmSync(targetPath, { recursive: true, force: true });
    }
  } catch {}
}

function chmodRecursiveBins(dirPath, depth = 0) {
  if (depth > 4 || !fs.existsSync(dirPath)) return;
  try {
    const entries = fs.readdirSync(dirPath, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(dirPath, entry.name);
      if (entry.isDirectory()) {
        chmodRecursiveBins(fullPath, depth + 1);
      } else if (entry.isFile() || entry.isSymbolicLink()) {
        if (
          dirPath.includes(`${path.sep}.bin`) ||
          dirPath.includes(`${path.sep}bin`) ||
          entry.name === "esbuild" ||
          entry.name.endsWith(".js") ||
          entry.name.endsWith(".cjs") ||
          entry.name.endsWith(".mjs")
        ) {
          safeChmod(fullPath, 0o755);
        }
      }
    }
  } catch {}
}

function restorePermissions() {
  chmodRecursiveBins(path.join(rootDir, "node_modules", ".bin"));
  chmodRecursiveBins(path.join(rootDir, "node_modules", "vite", "bin"));
  chmodRecursiveBins(path.join(rootDir, "node_modules", "esbuild"));
  chmodRecursiveBins(path.join(rootDir, "node_modules", "@esbuild"));
  safeChmod(path.join(rootDir, "daltoon-dashboard"), 0o755);
  safeChmod(path.join(rootDir, "install.sh"), 0o755);
}

function removeShadowedViteDirs() {
  safeRm(path.join(rootDir, "node_modules", "@vitejs", "plugin-react", "node_modules", "vite"));
  safeRm(path.join(rootDir, "node_modules", "@tailwindcss", "vite", "node_modules", "vite"));
  safeRm(path.join(rootDir, "node_modules", ".vite-temp"));
}

function verifyViteAndPluginsESM() {
  const probeScript = `
    import * as viteMod from "vite";
    if (typeof viteMod.createFilter !== "function" || typeof viteMod.defineConfig !== "function" || typeof viteMod.build !== "function") {
      throw new Error("vite module is incomplete or outdated (missing createFilter/defineConfig/build)");
    }
    const pluginReact = await import("@vitejs/plugin-react");
    if (typeof pluginReact.default !== "function") {
      throw new Error("@vitejs/plugin-react default export missing");
    }
    pluginReact.default();
    const pluginTailwind = await import("@tailwindcss/vite");
    if (typeof pluginTailwind.default !== "function") {
      throw new Error("@tailwindcss/vite default export missing");
    }
    pluginTailwind.default();
  `;
  try {
    execFileSync(process.execPath, ["--input-type=module", "-e", probeScript], {
      cwd: rootDir,
      env: buildEnv,
      stdio: "pipe",
    });
    return { ok: true, error: "" };
  } catch (err) {
    const stderr = err?.stderr ? String(err.stderr) : err?.message || "ESM verification failed";
    return { ok: false, error: stderr };
  }
}

function repairViteToolchain() {
  console.warn("[Build] Detected broken or mismatched Vite/plugin installation. Repairing build dependencies...");
  removeShadowedViteDirs();
  safeRm(path.join(rootDir, "node_modules", "vite"));
  safeRm(path.join(rootDir, "node_modules", "@vitejs", "plugin-react"));
  safeRm(path.join(rootDir, "node_modules", "@tailwindcss", "vite"));
  safeRm(path.join(rootDir, "node_modules", ".vite"));

  let pkgVite = "^6.4.3";
  let pkgReactPlugin = "^5.0.4";
  let pkgTailwindPlugin = "^4.1.14";
  try {
    const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, "package.json"), "utf8"));
    if (pkg?.devDependencies?.vite) pkgVite = pkg.devDependencies.vite;
    if (pkg?.dependencies?.["@vitejs/plugin-react"]) pkgReactPlugin = pkg.dependencies["@vitejs/plugin-react"];
    if (pkg?.dependencies?.["@tailwindcss/vite"]) pkgTailwindPlugin = pkg.dependencies["@tailwindcss/vite"];
  } catch {}

  try {
    execSync(
      `npm install --include=dev --ignore-scripts=false --no-audit --no-fund --no-save "vite@${pkgVite}" "@vitejs/plugin-react@${pkgReactPlugin}" "@tailwindcss/vite@${pkgTailwindPlugin}"`,
      { stdio: "inherit", cwd: rootDir, env: installEnv }
    );
  } catch {
    execSync("npm install --include=dev --ignore-scripts=false --no-audit --no-fund", {
      stdio: "inherit",
      cwd: rootDir,
      env: installEnv,
    });
  }

  removeShadowedViteDirs();
  restorePermissions();
}

// 1. Restore executable permissions and remove stale/shadowed Vite caches
restorePermissions();
removeShadowedViteDirs();

// 2. Verify Vite + React/Tailwind plugins resolve and initialize cleanly
const initialCheck = verifyViteAndPluginsESM();
if (!initialCheck.ok) {
  console.warn("[Build] Vite/plugin ESM preflight failed:", initialCheck.error.trim());
  repairViteToolchain();
  const retryCheck = verifyViteAndPluginsESM();
  if (!retryCheck.ok) {
    console.warn("[Build] Retrying full npm install to repair remaining dependency mismatches...");
    execSync("npm install --include=dev --ignore-scripts=false --no-audit --no-fund", {
      stdio: "inherit",
      cwd: rootDir,
      env: installEnv,
    });
    removeShadowedViteDirs();
    restorePermissions();
    const finalCheck = verifyViteAndPluginsESM();
    if (!finalCheck.ok) {
      throw new Error(`Vite toolchain verification failed after repair:\n${finalCheck.error}`);
    }
  }
}

// 3. Ensure esbuild native binary is installed and executable (guards against npm allow-scripts blocking postinstall)
const esbuildInstallScript = path.join(rootDir, "node_modules", "esbuild", "install.js");
try {
  const esbuildPkg = require("esbuild");
  if (typeof esbuildPkg.buildSync !== "function") {
    throw new Error("esbuild module incomplete");
  }
  esbuildPkg.transformSync("const x = 1;", { loader: "js" });
} catch {
  if (fs.existsSync(esbuildInstallScript)) {
    console.log("[Build] Re-running esbuild install script...");
    try {
      execFileSync(process.execPath, [esbuildInstallScript], { stdio: "inherit", cwd: rootDir, env: installEnv });
    } catch {}
    restorePermissions();
  }
}

// 4. Verify native better-sqlite3 binding exists (guards against npm allow-scripts blocking node-gyp)
try {
  const Database = require("better-sqlite3");
  const testDb = new Database(":memory:");
  testDb.close();
} catch (sqliteErr) {
  console.warn("[Build] better-sqlite3 native check warning, rebuilding native modules...", sqliteErr?.message || "");
  try {
    execSync("npm rebuild better-sqlite3 sqlite3 --ignore-scripts=false", {
      stdio: "inherit",
      cwd: rootDir,
      env: installEnv,
    });
  } catch {}
}

// 5. Clean dist and run Vite + Esbuild directly via Node JS APIs
// (Bypasses vite.config.ts esbuild temp-file bundling AND ELF bin/esbuild execution issues)
const distDir = path.join(rootDir, "dist");
safeRm(distDir);

let appVersion = "5.3.3";
try {
  const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, "package.json"), "utf8"));
  if (pkg?.version) appVersion = String(pkg.version);
} catch {}

async function runViteBuild() {
  const { build: viteBuild } = await import("vite");
  const { default: react } = await import("@vitejs/plugin-react");
  const { default: tailwindcss } = await import("@tailwindcss/vite");

  await viteBuild({
    configFile: false,
    root: rootDir,
    define: {
      __APP_VERSION__: JSON.stringify(appVersion),
    },
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        "@": path.resolve(rootDir, "src"),
      },
    },
    build: {
      target: "es2020",
      sourcemap: false,
      rollupOptions: {
        output: {
          manualChunks: {
            "vendor-react": ["react", "react-dom"],
            "vendor-charts": ["recharts"],
            "vendor-icons": ["lucide-react"],
            "vendor-motion": ["motion"],
          },
        },
      },
    },
  });
}

try {
  await runViteBuild();
} catch (viteErr) {
  console.warn("[Build] Vite programmatic build failed, repairing toolchain and retrying...", viteErr?.message || viteErr);
  repairViteToolchain();
  safeRm(distDir);
  await runViteBuild();
}

const esbuild = require("esbuild");
await esbuild.build({
  entryPoints: ["server.ts"],
  bundle: true,
  platform: "node",
  format: "cjs",
  packages: "external",
  sourcemap: false,
  outfile: "dist/server.cjs",
  logLevel: "info",
});
