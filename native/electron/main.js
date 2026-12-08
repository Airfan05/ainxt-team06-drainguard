const { app, BrowserWindow, Menu, screen, shell } = require("electron");

// The dashboard is served by the Next.js app; this shell only wraps it.
// Point it elsewhere with DRAINGUARD_APP_URL, for example a phone on the LAN.
const APP_URL = process.env.DRAINGUARD_APP_URL || "http://localhost:3001";

function createWindow() {
  // Size to the screen the app opens on, so the dashboard is not a small card
  // floating in a large window.
  const area = screen.getPrimaryDisplay().workAreaSize;
  const win = new BrowserWindow({
    width: Math.min(1600, Math.max(1024, area.width - 80)),
    height: Math.min(1000, Math.max(700, area.height - 80)),
    minWidth: 380,
    minHeight: 560,
    backgroundColor: "#0B0E14",
    title: "DrainGuard",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });

  // Fill the screen: the layout is fluid, so a maximised window uses the space.
  win.maximize();

  win.loadURL(APP_URL).catch(() => {
    win.loadURL(
      "data:text/html;charset=utf-8," +
        encodeURIComponent(
          `<body style="margin:0;display:grid;place-items:center;height:100vh;background:#0B0E14;color:#F1F5F9;font:15px/1.6 system-ui">
             <div style="max-width:520px;padding:28px;border:1px solid #263041;border-radius:12px;background:#151A23">
               <h1 style="margin:0 0 8px;font-size:18px;color:#FF7900">Dashboard not reachable</h1>
               <p style="margin:0 0 12px;color:#94A3B8">Tried <code style="color:#F1F5F9">${APP_URL}</code>.</p>
               <p style="margin:0;color:#94A3B8">Start it with <code style="color:#F1F5F9">npm run dev</code> in
               <code style="color:#F1F5F9">frontend/</code>, then reopen this window.</p>
             </div>
           </body>`,
        ),
    );
  });
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
