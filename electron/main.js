const { app, BrowserWindow, ipcMain, shell } = require("electron");
const path = require("path");
const fs = require("fs");
const { spawn, exec } = require("child_process");

const isDev = !app.isPackaged;
let mainWindow = null;
let pythonProcess = null;

function getPythonExecutable() {
  const candidates =
    process.platform === "win32"
      ? [
          path.join(__dirname, "..", ".venv", "Scripts", "python.exe"),
          path.join(__dirname, "..", "venv", "Scripts", "python.exe"),
        ]
      : [
          path.join(__dirname, "..", ".venv", "bin", "python"),
          path.join(__dirname, "..", "venv", "bin", "python"),
        ];

  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return process.platform === "win32" ? "python" : "python3";
}

function startPythonBackend() {
  const userDataDir = path.join(app.getPath("userData"), "data");
  const env = { ...process.env, APP_DATA_DIR: userDataDir };

  if (app.isPackaged) {
    const sidecarExe = path.join(
      process.resourcesPath,
      "engine",
      process.platform === "win32" ? "talktocontent.exe" : "talktocontent"
    );
    pythonProcess = spawn(sidecarExe, [], { env, windowsHide: true });
  } else {
    const pythonExe = getPythonExecutable();
    const backendDir = path.join(__dirname, "..", "backend");
    pythonProcess = spawn(
      pythonExe,
      ["-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", "8765", "--reload"],
      { cwd: backendDir, windowsHide: true }
    );
  }

  pythonProcess.on("error", (err) => console.error("[PY SPAWN ERR]", err));
  pythonProcess.stdout.on("data", (d) => console.log(`[PY] ${d.toString().trim()}`));
  pythonProcess.stderr.on("data", (d) => console.error(`[PY LOG] ${d.toString().trim()}`));
}

function stopPythonBackend() {
  if (!pythonProcess) return;
  if (process.platform === "win32") {
    exec(`taskkill /pid ${pythonProcess.pid} /f /t`);
  } else {
    pythonProcess.kill("SIGTERM");
  }
  pythonProcess = null;
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1240,
    height: 780,
    minWidth: 920,
    minHeight: 600,
    frame: false,
    backgroundColor: "#131314",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadFile(path.join(__dirname, "..", "renderer", "index.html"));

  if (isDev) {
    let reloadTimer;
    fs.watch(path.join(__dirname, "..", "renderer"), { recursive: true }, () => {
      clearTimeout(reloadTimer);
      reloadTimer = setTimeout(() => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.reloadIgnoringCache();
        }
      }, 150);
    });
  }
}

ipcMain.on("window:minimize", () => mainWindow?.minimize());
ipcMain.on("window:maximize", () => {
  if (!mainWindow) return;
  mainWindow.isMaximized() ? mainWindow.unmaximize() : mainWindow.maximize();
});
ipcMain.on("window:close", () => mainWindow?.close());
ipcMain.on("shell:openExternal", (_event, url) => {
  if (typeof url === "string" && /^https?:\/\//i.test(url)) {
    shell.openExternal(url);
  }
});

app.whenReady().then(() => {
  startPythonBackend();
  createWindow();
});

app.on("before-quit", stopPythonBackend);
app.on("window-all-closed", () => {
  stopPythonBackend();
  if (process.platform !== "darwin") app.quit();
});