const {
  app,
  BrowserWindow,
  ipcMain,
  dialog,
  clipboard,
  shell,
} = require("electron");
const path = require("node:path"),
  fs = require("node:fs");
const { pathToFileURL } = require("node:url");
const { BackendBridge } = require("./backend-bridge.cjs");
app.commandLine.appendSwitch("lang", "ru-RU");
const isolated = process.argv.find((arg) => arg.startsWith("--profile-dir="));
if (isolated) app.setPath("userData", path.resolve(isolated.slice(14)));
const root = path.resolve(__dirname, ".."),
  renderer = path.join(root, "renderer/index.html");
let window,
  bridge,
  closing = false,
  prompt = false,
  dirty = false;
function backend() {
  if (!bridge)
    bridge = new BackendBridge({
      packaged: app.isPackaged,
      root,
      resources: process.resourcesPath,
      profile: app.getPath("userData"),
      legacy: isolated
        ? null
        : app.isPackaged
          ? path.resolve(path.dirname(app.getPath("exe")), "../..")
          : root,
      onJob: (state) => {
        if (!window.isDestroyed())
          window.webContents.send("state:changed", state);
      },
      onError: (error) => {
        if (!window.isDestroyed())
          window.webContents.send("backend:error", error);
      },
    });
  return bridge;
}
function register(channel, handler) {
  ipcMain.handle(channel, (event, ...args) => {
    if (
      event.sender !== window.webContents ||
      event.senderFrame?.url !== pathToFileURL(renderer).href
    )
      throw new Error("Недопустимый источник команды.");
    return handler(...args);
  });
}
function resultText(state, id, kind) {
  if (!["letter", "match"].includes(kind))
    throw new Error("Недопустимый вид результата.");
  if (state.detail?.id !== id) throw new Error("Сначала откройте результат.");
  const text = state.detail[kind];
  if (typeof text !== "string" || !text.trim())
    throw new Error("Готовый результат отсутствует.");
  return text;
}
function createWindow() {
  window = new BrowserWindow({
    width: 1380,
    height: 920,
    minWidth: 900,
    minHeight: 650,
    title: "CoverLetterForge",
    icon: path.join(root, "assets/icon.ico"),
    backgroundColor: "#f7f6f3",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  window.setMenuBarVisibility(false);
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event) => event.preventDefault());
  register("editor:dirty", (value) => {
    dirty = value === true;
    return true;
  });
  const methods = [
    "bootstrap",
    "select",
    "preferences",
    "draft",
    "context",
    "add",
    "remove",
    "clear_library",
    "retry",
    "models",
    "start",
    "queue",
    "legacy",
    "links",
    "chrome",
    "cancel",
    "recover",
  ];
  for (const method of methods)
    register("api:" + method, (params) => backend().request(method, params));
  register("result:open-vacancy", async (id) => {
    const state = await backend().request("bootstrap");
    const row = state.items.find((item) => item.id === id);
    if (!row?.url) throw new Error("Ссылка вакансии отсутствует.");
    const url = new URL(row.url);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      !/^(?:[a-z0-9-]+\.)*hh\.(?:ru|kz|uz|by|kg|az)$/i.test(url.hostname) ||
      !/^\/vacancy\/\d+\/?$/.test(url.pathname)
    )
      throw new Error("Недопустимая ссылка HH.");
    await shell.openExternal(url.href);
    return true;
  });
  register("result:copy", async (id, kind) => {
    clipboard.writeText(
      resultText(await backend().request("bootstrap"), id, kind),
    );
    return true;
  });
  register("result:export", async (id, kind) => {
    const text = resultText(await backend().request("bootstrap"), id, kind);
    const picked = await dialog.showSaveDialog(window, {
      title: "Сохранить результат",
      defaultPath:
        kind === "letter"
          ? "Сопроводительное письмо.txt"
          : "Оценка вакансии.txt",
      filters: [{ name: "Текстовый файл", extensions: ["txt"] }],
      properties: ["showOverwriteConfirmation"],
    });
    if (picked.canceled || !picked.filePath) return null;
    if (path.extname(picked.filePath).toLowerCase() !== ".txt")
      throw new Error("Выберите текстовый файл .txt.");
    // Занятые имена не перезаписываются даже после выбора в диалоге.
    try {
      await fs.promises.writeFile(picked.filePath, text, {
        encoding: "utf8",
        flag: "wx",
      });
    } catch (error) {
      if (error.code === "EEXIST")
        throw new Error("Файл уже существует. Выберите другое имя.");
      throw error;
    }
    return picked.filePath;
  });
  window.on("close", async (event) => {
    if (closing) return;
    event.preventDefault();
    if (prompt) return;
    prompt = true;
    try {
      const busy = !!bridge?.snapshot?.busy;
      if (dirty || busy) {
        const answer = await dialog.showMessageBox(window, {
          type: "question",
          buttons: busy
            ? [
                "Продолжить работу",
                dirty
                  ? "Остановить и выйти без сохранения"
                  : "Остановить и выйти",
              ]
            : ["Вернуться и сохранить", "Выйти без сохранения"],
          defaultId: 0,
          cancelId: 0,
          title: busy
            ? dirty
              ? "Идёт обработка и есть несохранённые изменения"
              : "Идёт обработка"
            : "Есть несохранённые изменения",
          message: busy
            ? dirty
              ? "Остановить обработку и закрыть без сохранения изменений?"
              : "Остановить текущий запрос и закрыть приложение?"
            : "Закрыть без сохранения редактора?",
          detail:
            (dirty
              ? "Несохранённые изменения редактора, контекста или настроек будут потеряны. "
              : "") +
            "Сохранённые вакансии и результаты останутся в библиотеке." +
            (busy
              ? " Частичный ответ сохранится. Активная модель LM Studio не выгружается."
              : ""),
        });
        if (answer.response !== 1) return;
      }
      if (bridge && !(await bridge.dispose())) {
        dialog.showErrorBox(
          "Не удалось завершить обработку",
          "Дождитесь остановки и повторите закрытие.",
        );
        return;
      }
      closing = true;
      window.close();
    } finally {
      prompt = false;
    }
  });
  window.loadFile(renderer);
}
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (window && !window.isDestroyed()) {
      if (window.isMinimized()) window.restore();
      window.show();
      window.focus();
    }
  });
  app.whenReady().then(createWindow);
  app.on("window-all-closed", () => app.quit());
}
