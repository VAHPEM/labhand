// Electron test window: the same page as in Chromium.
const { app, BrowserWindow } = require("electron");
const path = require("node:path");

app.whenReady().then(() => {
  const win = new BrowserWindow({ width: 520, height: 420, title: "Lab Electron" });
  win.on("page-title-updated", (event) => event.preventDefault());
  win.loadFile(path.join(__dirname, "..", "page.html"));
});
app.on("window-all-closed", () => app.quit());
