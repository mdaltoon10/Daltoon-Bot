import fs from "fs";
import path from "path";
import { execFileSync, execSync } from "child_process";
import { createRequire } from "module";

const rootDir = process.cwd();
const require = createRequire(import.meta.url);

function safeChmod(targetPath, mode = 0o755) {
  try {
    if (fs.existsSync(targetPath)) {
      fs.chmodSync(targetPath, mode);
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

// 1. Restore executable permissions on build binaries and CLI scripts
chmodRecursiveBins(path.join(rootDir, "node_modules", ".bin"));
chmodRecursiveBins(path.join(rootDir, "node_modules", "vite", "bin"));
chmodRecursiveBins(path.join(rootDir, "node_modules", "esbuild"));
chmodRecursiveBins(path.join(rootDir, "node_modules", "@esbuild"));
safeChmod(path.join(rootDir, "daltoon-dashboard"), 0o755);
safeChmod(path.join(rootDir, "install.sh"), 0o755);

// 2. Ensure esbuild native binary is installed and executable (guards against npm allow-scripts blocking postinstall)
const esbuildInstallScript = path.join(rootDir, "node_modules", "esbuild", "install.js");
try {
  const esbuildPkg = require("esbuild");
  if (typeof esbuildPkg.buildSync !== "function") {
    throw new Error("esbuild module incomplete");
  }
  // Quick smoke transform to verify native binary is executable
  esbuildPkg.transformSync("const x = 1;", { loader: "js" });
} catch {
  if (fs.existsSync(esbuildInstallScript)) {
    console.log("[Build] Re-running esbuild install script...");
    try {
      execFileSync(process.execPath, [esbuildInstallScript], { stdio: "inherit", cwd: rootDir });
    } catch {}
    chmodRecursiveBins(path.join(rootDir, "node_modules", "esbuild"));
    chmodRecursiveBins(path.join(rootDir, "node_modules", "@esbuild"));
  }
}

// 3. Verify native better-sqlite3 binding exists (guards against npm allow-scripts blocking node-gyp)
try {
  const Database = require("better-sqlite3");
  const testDb = new Database(":memory:");
  testDb.close();
} catch (sqliteErr) {
  console.warn("[Build] better-sqlite3 native check warning, rebuilding native modules...", sqliteErr?.message || "");
  try {
    execSync("npm rebuild better-sqlite3 sqlite3 --ignore-scripts=false", { stdio: "inherit", cwd: rootDir });
  } catch {}
}

// 4. Clean dist only after tool verification, and build via Node directly (never relies on .bin shell permissions)
const distDir = path.join(rootDir, "dist");
try {
  fs.rmSync(distDir, { recursive: true, force: true });
} catch {}

const viteBin = path.join(rootDir, "node_modules", "vite", "bin", "vite.js");
const esbuildBin = path.join(rootDir, "node_modules", "esbuild", "bin", "esbuild");

if (!fs.existsSync(viteBin)) {
  throw new Error(`Vite CLI not found at ${viteBin}. Run npm install first.`);
}
if (!fs.existsSync(esbuildBin)) {
  throw new Error(`Esbuild CLI not found at ${esbuildBin}. Run npm install first.`);
}

execFileSync(process.execPath, [viteBin, "build"], { stdio: "inherit", cwd: rootDir });
execFileSync(
  process.execPath,
  [
    esbuildBin,
    "server.ts",
    "--bundle",
    "--platform=node",
    "--format=cjs",
    "--packages=external",
    "--sourcemap",
    "--outfile=dist/server.cjs",
  ],
  { stdio: "inherit", cwd: rootDir }
);
