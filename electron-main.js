import path from 'path';
import { fileURLToPath } from 'url';
import { spawn, exec } from 'child_process';
import fs from 'fs';
import http from 'http';
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const { app, BrowserWindow, screen } = require('electron');

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

let mainWindow;
let pythonProcess;
let viteProcess;
let isAppLoaded = false;
let backendManaged = false;
let frontendManaged = false;

const FRONTEND_PORT = 5173;
const BACKEND_PORT = 8000;
const POLLING_INTERVAL = 500;
const MAX_RETRIES = 40;
const BACKEND_MAX_RETRIES = 60;
const dataDir = path.join(__dirname, 'data');
const logDir = path.join(dataDir, 'logs');
const logFile = path.join(logDir, 'electron_session.log');

fs.mkdirSync(logDir, { recursive: true });

function readAppVersion() {
  try {
    const raw = fs.readFileSync(path.join(__dirname, 'package.json'), 'utf-8');
    const pkg = JSON.parse(raw);
    return String(pkg.version || '0.0.0');
  } catch {
    return '0.0.0';
  }
}

const APP_VERSION = readAppVersion();

function log(msg) {
  const timestamp = new Date().toISOString();
  const logMsg = `[${timestamp}] [ELECTRON] ${msg}\n`;
  console.log(logMsg.trim());
  fs.appendFileSync(logFile, logMsg);
}

function childEnv(extra = {}) {
  const env = { ...process.env, ...extra };
  delete env.ELECTRON_RUN_AS_NODE;
  env.TMP = path.join(dataDir, 'tmp');
  env.TEMP = path.join(dataDir, 'tmp');
  return env;
}

function getWindowIcon() {
  const iconPath = path.join(__dirname, 'resources', 'icon.png');
  return fs.existsSync(iconPath) ? iconPath : undefined;
}

function getPythonExec() {
  const venvPath = process.platform === 'win32'
    ? path.join(__dirname, 'venv', 'Scripts', 'python.exe')
    : path.join(__dirname, 'venv', 'bin', 'python');

  if (fs.existsSync(venvPath)) return venvPath;
  return process.platform === 'win32' ? 'python' : 'python3';
}

function probePort(port, timeoutMs = 1000) {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${port}`, (res) => {
      res.resume();
      resolve(res.statusCode === 200 || res.statusCode === 307 || res.statusCode === 404);
    });
    req.setTimeout(timeoutMs, () => {
      req.destroy();
      resolve(false);
    });
    req.on('error', () => resolve(false));
    req.end();
  });
}

function renderBootstrapPage(status, detail, tone = 'info', suggestions = []) {
  if (!mainWindow || mainWindow.isDestroyed() || isAppLoaded) return;

  const toneColor =
    tone === 'error'
      ? '#fca5a5'
      : tone === 'warning'
        ? '#fcd34d'
        : '#60a5fa';
  const toneBorder =
    tone === 'error'
      ? '#7f1d1d'
      : tone === 'warning'
        ? '#78350f'
        : '#1e3a8a';
  const showLoader = tone !== 'error';
  const suggestionsHtml = suggestions.length > 0
    ? `<ul>${suggestions.map((item) => `<li>${item}</li>`).join('')}</ul>`
    : '';

  const html = `
    <!DOCTYPE html>
    <html style="background:#0f172a; color:#fff; font-family:'Segoe UI', sans-serif; height:100%; overflow:hidden;">
    <head>
      <meta charset="utf-8" />
      <style>
        body { display:flex; align-items:center; justify-content:center; margin:0; min-height:100vh; background:#0f172a; color:#e2e8f0; }
        .shell { width:min(720px, calc(100vw - 48px)); border:1px solid ${toneBorder}; border-radius:20px; background:rgba(15,23,42,0.92); box-shadow:0 24px 80px rgba(2,6,23,0.55); padding:28px; }
        .eyebrow { font-size:11px; letter-spacing:.24em; text-transform:uppercase; color:#64748b; }
        .title { margin-top:14px; font-size:22px; font-weight:700; color:${toneColor}; }
        .detail { margin-top:10px; font-size:14px; line-height:1.7; color:#cbd5e1; }
        .meta { margin-top:18px; font-size:12px; color:#94a3b8; }
        .loader { width:42px; height:42px; border:4px solid #1e293b; border-bottom-color:${toneColor}; border-radius:50%; display:${showLoader ? 'inline-block' : 'none'}; box-sizing:border-box; animation:rotation 1s linear infinite; }
        ul { margin:16px 0 0; padding-left:18px; color:#cbd5e1; font-size:13px; line-height:1.6; }
        code { background:#020617; border:1px solid #1e293b; border-radius:6px; padding:2px 6px; color:#bfdbfe; }
        @keyframes rotation { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
      </style>
    </head>
    <body>
      <div class="shell">
        <div class="eyebrow">SynapseS1 v${APP_VERSION}</div>
        <div style="margin-top:18px;"><span class="loader"></span></div>
        <div class="title">${status}</div>
        <div class="detail">${detail}</div>
        ${suggestionsHtml}
        <div class="meta">Logs: <code>data/logs/electron_session.log</code> · Backend: <code>data/logs/backend.log</code></div>
      </div>
    </body>
    </html>
  `;

  mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
}

async function startBackend() {
  if (await probePort(BACKEND_PORT)) {
    log(`Backend already listening on ${BACKEND_PORT}; reusing existing process.`);
    backendManaged = false;
    return;
  }

  const pythonExec = getPythonExec();
  const scriptPath = path.join(__dirname, 'forge_backend.py');

  log('Starting backend engine...');
  pythonProcess = spawn(pythonExec, [scriptPath], {
    cwd: __dirname,
    stdio: 'inherit',
    shell: false,
    env: childEnv(),
  });
  backendManaged = true;

  pythonProcess.on('error', (err) => log(`Backend process error: ${err.message}`));
  pythonProcess.on('exit', (code) => {
    if (code !== 0 && code !== null) log(`Backend exited with code ${code}`);
  });
}

async function startFrontend() {
  if (app.isPackaged) {
    log('Packaged mode detected; skipping Vite bootstrap and preferring bundled dist assets.');
    frontendManaged = false;
    return;
  }

  if (await probePort(FRONTEND_PORT)) {
    log(`Frontend already listening on ${FRONTEND_PORT}; reusing existing process.`);
    frontendManaged = false;
    return;
  }

  log('Starting Vite server...');
  const viteBin = path.join(__dirname, 'node_modules', 'vite', 'bin', 'vite.js');
  if (!fs.existsSync(viteBin)) {
    log('Frontend start failed: Vite binary not found.');
    return;
  }

  viteProcess = spawn('node', [viteBin], {
    cwd: __dirname,
    shell: false,
    stdio: 'inherit',
    env: childEnv({ FORCE_COLOR: '1' }),
  });
  frontendManaged = true;
}

function waitForPort(port, maxRetries, label, onReady, onTimeout, onProgress) {
  let attempts = 0;

  function attempt() {
    const req = http.get(`http://127.0.0.1:${port}`, (res) => {
      res.resume();
      if (res.statusCode === 200 || res.statusCode === 307 || res.statusCode === 404) {
        log(`${label} ready after ${attempts + 1} attempt(s).`);
        onReady();
      } else {
        retry();
      }
    });
    req.on('error', retry);
    req.end();
  }

  function retry() {
    attempts += 1;
    onProgress?.(attempts, maxRetries);
    if (attempts >= maxRetries) {
      log(`${label} did not become ready after ${maxRetries} retries.`);
      onTimeout();
      return;
    }
    if (attempts % 10 === 0) log(`${label} still starting... (${attempts}/${maxRetries})`);
    setTimeout(attempt, POLLING_INTERVAL);
  }

  attempt();
}

function loadBundledFrontend() {
  const distIndex = path.join(__dirname, 'dist', 'index.html');
  if (!fs.existsSync(distIndex)) {
    return false;
  }
  log('Falling back to bundled dist/index.html.');
  mainWindow.loadFile(distIndex);
  isAppLoaded = true;
  return true;
}

function loadFrontend() {
  if (isAppLoaded) return;

  if (app.isPackaged) {
    if (loadBundledFrontend()) {
      return;
    }
    renderBootstrapPage(
      'Bundled frontend missing',
      'Packaged mode expected a built UI under <code>dist/index.html</code>, but it was not found.',
      'error',
      [
        'Run <code>npm run build</code> before packaging the desktop app.',
        'Inspect <code>data/logs/electron_session.log</code> for startup details.',
      ],
    );
    return;
  }

  renderBootstrapPage(
    'Loading frontend',
    'The desktop shell is ready. Waiting for the React UI to answer on <code>http://127.0.0.1:5173</code>.',
  );

  waitForPort(
    FRONTEND_PORT,
    MAX_RETRIES,
    'Frontend',
    () => {
      mainWindow.loadURL(`http://127.0.0.1:${FRONTEND_PORT}`);
      isAppLoaded = true;
    },
    () => {
      if (loadBundledFrontend()) {
        return;
      }
      renderBootstrapPage(
        'Frontend did not start',
        'The Vite dev server did not respond in time, so the app stayed on the bootstrap screen instead of hanging forever.',
        'error',
        [
          'Run <code>npm install</code> if dependencies are missing.',
          'Run <code>npm run build</code> to refresh the bundled UI.',
          'Inspect <code>data/logs/electron_session.log</code> for startup details.',
        ],
      );
    },
    (attempts, total) => {
      if (attempts === 1 || attempts % 10 === 0) {
        renderBootstrapPage(
          'Loading frontend',
          `The UI is still starting (${attempts}/${total}). If this keeps happening, check the logs or run <code>npm run build</code>.`,
          'warning',
        );
      }
    },
  );
}

function waitForBackendThenLoad() {
  renderBootstrapPage(
    'Initializing core systems',
    'Waiting for the local AI backend to answer on <code>http://127.0.0.1:8000</code> before the UI unlocks generation features.',
  );

  waitForPort(
    BACKEND_PORT,
    BACKEND_MAX_RETRIES,
    'Backend',
    () => {
      log('Backend ready. Loading frontend...');
      loadFrontend();
    },
    () => {
      log('Backend timeout. Opening the UI in degraded mode.');
      renderBootstrapPage(
        'Backend is taking longer than expected',
        'The app will continue opening, but generation features may stay offline until the Python backend and TRELLIS sidecar become reachable.',
        'warning',
        [
          'Confirm the Python environment is installed correctly.',
          'Ensure the TRELLIS Docker sidecar is running if generation stays offline.',
          'Inspect <code>data/logs/backend.log</code> for backend startup errors.',
        ],
      );
      loadFrontend();
    },
    (attempts, total) => {
      if (attempts === 1 || attempts % 10 === 0) {
        renderBootstrapPage(
          'Starting backend',
          `The Python backend is still booting (${attempts}/${total}). This can take longer on the first run.`,
          'warning',
        );
      }
    },
  );
}

function createWindow() {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;

  mainWindow = new BrowserWindow({
    width: Math.floor(width * 0.9),
    height: Math.floor(height * 0.9),
    backgroundColor: '#0f172a',
    title: `SynapseS1 AI Suite v${APP_VERSION}`,
    icon: getWindowIcon(),
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      webSecurity: true,
      preload: path.join(__dirname, 'preload.cjs'),
    },
    autoHideMenuBar: true,
    show: false,
  });

  renderBootstrapPage(
    'Preparing desktop shell',
    'Bootstrapping the Electron host and checking local services.',
  );

  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
    waitForBackendThenLoad();
  });
}

app.whenReady().then(async () => {
  delete process.env.ELECTRON_RUN_AS_NODE;
  log(`App ready. Initializing subsystems for v${APP_VERSION}...`);
  await startBackend();
  await startFrontend();
  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

function shutdownBackend() {
  return new Promise((resolve) => {
    if (!backendManaged || !pythonProcess) {
      resolve();
      return;
    }

    const req = http.request(
      `http://127.0.0.1:${BACKEND_PORT}/shutdown`,
      { method: 'POST', timeout: 2000 },
      (res) => { res.resume(); },
    );
    req.on('error', () => {});
    req.end();

    const forceKillTimeout = setTimeout(() => {
      log('Backend did not shut down gracefully; force killing.');
      if (process.platform === 'win32') exec(`taskkill /pid ${pythonProcess.pid} /T /F`);
      else pythonProcess.kill('SIGKILL');
      resolve();
    }, 3000);

    pythonProcess.on('exit', () => {
      clearTimeout(forceKillTimeout);
      log('Backend shut down gracefully.');
      resolve();
    });
  });
}

app.on('window-all-closed', async () => {
  log('Closing...');

  await shutdownBackend();

  if (frontendManaged && viteProcess) {
    if (process.platform === 'win32') exec(`taskkill /pid ${viteProcess.pid} /T /F`);
    else viteProcess.kill();
  }

  if (process.platform !== 'darwin') app.quit();
});
