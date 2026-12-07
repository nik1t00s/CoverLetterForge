const { test, expect, _electron: electron } = require("@playwright/test");
const fs = require("node:fs"),
  path = require("node:path"),
  os = require("node:os"),
  http = require("node:http");
const { execFileSync } = require("node:child_process");
const root = path.resolve(__dirname, "../..");
let server,
  endpoint,
  calls = [],
  app,
  page,
  profile;
test.beforeAll(async () => {
  server = http.createServer((req, res) => {
    if (req.method === "GET") {
      calls.push("models");
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          data: [{ id: "local-letter" }, { id: "local-match" }],
        }),
      );
      return;
    }
    let body = "";
    req.on("data", (chunk) => (body += chunk));
    req.on("end", () => {
      const data = JSON.parse(body);
      calls.push(data.model);
      const content = data.messages.at(-1).content;
      if (content.includes("FAIL_TEST")) {
        res.writeHead(500);
        res.end("owned failure");
        return;
      }
      res.writeHead(200, {
        "Content-Type": "text/event-stream; charset=utf-8",
      });
      let result =
        data.model === "local-match"
          ? content.includes("LOW_TEST")
            ? "РЕШЕНИЕ: РЕЗЕРВ\nСООТВЕТСТВИЕ: 20%\nИтог: слабое совпадение задач."
            : "РЕШЕНИЕ: ПОДХОДИТ\nСООТВЕТСТВИЕ: 84%\nИтог: задачи связаны с аналитикой и работой в команде."
          : "Здравствуйте!\n\nМеня заинтересовала вакансия аналитика продукта. В учебном проекте я работал с SQL и исследовал поведение пользователей. Хочу применять этот опыт в вашей команде.\n\nБуду рад обсудить задачи и рассказать о проекте.";
      if (data.model === "local-match") {
        if (content.includes("EXPLICIT_REJECT_CASE"))
          result =
            "РЕШЕНИЕ: ОТКАЗ\nСООТВЕТСТВИЕ: 99%\nИтог: обязательные ночные дежурства запрещены профилем.";
        if (content.includes("EXPLICIT_REVIEW_CASE"))
          result =
            "РЕШЕНИЕ: УТОЧНИТЬ\nСООТВЕТСТВИЕ: 99%\nИтог: необходимо уточнить допуск начинающих.";
        if (content.includes("INVALID_ASSESSMENT_CASE"))
          result = "Премия 99%. Вакансия выглядит интересной.";
        if (content.includes("NO_PERCENT_CASE"))
          result = "Задачи близки профилю, процент не указан.";
      }
      if (
        data.model === "local-letter" &&
        content.includes("TEMPLATE_LETTER_CASE")
      )
        result =
          "Здравствуйте! Есть учебный опыт SQL.\nС уважением,\n[Имя Фамилия]";
      const chunks = result.match(/.{1,22}|\n/g) || [];
      let index = 0;
      const timer = setInterval(() => {
        if (index < chunks.length) {
          res.write(
            "data:" +
              JSON.stringify({
                choices: [
                  { delta: { content: chunks[index++] }, finish_reason: null },
                ],
              }) +
              "\n\n",
          );
          if (content.includes("WAIT_TEST") && index === 2) {
            clearInterval(timer);
            return;
          }
        } else {
          clearInterval(timer);
          res.end(
            "data: " +
              JSON.stringify({
                choices: [{ delta: {}, finish_reason: "stop" }],
              }) +
              "\n\ndata: [DONE]\n\n",
          );
        }
      }, 15);
      res.on("close", () => clearInterval(timer));
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  endpoint = `http://127.0.0.1:${server.address().port}/v1`;
});
test.afterAll(async () => {
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
});
async function launch() {
  app = await electron.launch({
    executablePath: process.env.COVERFORGE_EXECUTABLE || require("electron"),
    args: [
      ...(process.env.COVERFORGE_EXECUTABLE ? [] : [root]),
      `--profile-dir=${profile}`,
    ],
    timeout: 30000,
  });
  page = await app.firstWindow();
  await page.getByRole("heading", { name: "Найдите свои слова." }).waitFor();
}
test.beforeEach(async () => {
  calls = [];
  profile = fs.mkdtempSync(path.join(os.tmpdir(), "coverforge-e2e-"));
  fs.writeFileSync(
    path.join(profile, "workspace.json"),
    JSON.stringify({
      preferences: {
        endpoint,
        generation_model: "local-letter",
        match_model: "local-match",
        require_check: false,
        threshold: 40,
        theme: "light",
      },
      context: {
        resume: "Обезличенное резюме. Учебный проект SQL.",
        interview: "Предпочитаю командную аналитику и продуктовые задачи.",
      },
      draft: "",
      items: [],
      imported: false,
    }),
  );
  await launch();
});
test.afterEach(async () => {
  if (app) {
    const process = app.process();
    await app
      .evaluate(({ dialog }) => {
        dialog.showMessageBox = async () => ({ response: 1 });
      })
      .catch(() => {});
    await app.close().catch(() => {});
    await expect
      .poll(() => process.exitCode !== null || process.signalCode !== null, {
        timeout: 10000,
      })
      .toBe(true);
    app = null;
  }
  fs.rmSync(profile, {
    recursive: true,
    force: true,
    maxRetries: 10,
    retryDelay: 100,
  });
});
const state = () => page.evaluate(() => window.coverforge.bootstrap());
async function done() {
  await expect
    .poll(async () => (await state()).busy, { timeout: 15000 })
    .toBe(false);
}
async function generate(
  text = "Аналитик продукта\nЗадачи: SQL, продуктовые исследования и работа с командой.",
) {
  await page
    .getByRole("textbox", { name: "Текст вакансии", exact: true })
    .fill(text);
  await page
    .getByRole("button", {
      name: /^(Оценить и написать письмо|Написать письмо)$/,
      exact: true,
    })
    .click();
  await done();
}
async function historicalAssessment(
  text = "EXPLICIT_REJECT_CASE Вакансия",
  status = "не подходит",
  decision = "REJECT",
) {
  await app.close();
  const file = path.join(profile, "workspace.json");
  const saved = JSON.parse(fs.readFileSync(file, "utf8"));
  const id = "historical-" + saved.items.length;
  saved.items.push({
    id,
    title: text.split("\n")[0],
    vacancy: text,
    url: "",
    status,
    match:
      "РЕШЕНИЕ: " +
      (decision === "REJECT" ? "ОТКАЗ" : "УТОЧНИТЬ") +
      "\nСООТВЕТСТВИЕ: 99%",
    letter: "",
    partial_match: "",
    partial_letter: "",
    percent: 99,
    decision,
    error: "",
    created: new Date().toISOString(),
  });
  fs.writeFileSync(file, JSON.stringify(saved));
  await launch();
  await page.evaluate((id) => window.coverforge.select({ id }), id);
}
async function nav(name) {
  await page
    .getByRole("navigation")
    .getByRole("button", { name, exact: false })
    .click();
}

test("no automatic model requests, isolated renderer and native icon", async () => {
  await page.waitForTimeout(200);
  expect(calls).toEqual([]);
  const isolation = await app.evaluate(
    ({ BrowserWindow, nativeImage }, iconPath) => {
      const p =
        BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
      return {
        sandbox: p.sandbox,
        context: p.contextIsolation,
        node: p.nodeIntegration,
        icon: nativeImage.createFromPath(iconPath).isEmpty(),
      };
    },
    path.join(root, "assets/icon.ico"),
  );
  expect(isolation).toMatchObject({
    sandbox: true,
    context: true,
    node: false,
    icon: false,
  });
  expect(await page.evaluate(() => typeof window.require)).toBe("undefined");
});

test("one letter request, clipboard, export cancellation and no overwrites", async () => {
  await generate();
  let s = await state();
  expect(s.detail.status).toBe("готово");
  expect(s.detail.percent).toBeNull();
  expect(calls).toEqual(["local-letter"]);
  await expect(page.getByTestId("result-text")).toContainText("Здравствуйте!");
  await page.getByRole("button", { name: "Копировать", exact: true }).click();
  expect(await app.evaluate(({ clipboard }) => clipboard.readText())).toContain(
    "Здравствуйте!",
  );
  await app.evaluate(({ dialog }) => {
    dialog.showSaveDialog = async () => ({ canceled: true });
  });
  await page.getByRole("button", { name: "Сохранить .txt" }).click();
  const output = path.join(profile, "owned-result.txt");
  await app.evaluate(({ dialog }, file) => {
    dialog.showSaveDialog = async () => ({ canceled: false, filePath: file });
  }, output);
  await page.getByRole("button", { name: "Сохранить .txt" }).click();
  await expect.poll(() => fs.existsSync(output)).toBe(true);
  expect(fs.readFileSync(output, "utf8")).toContain("Здравствуйте!");
  fs.writeFileSync(output, "do not overwrite");
  await page.getByRole("button", { name: "Сохранить .txt" }).click();
  await expect(page.getByRole("alert")).toContainText("Файл уже существует");
  expect(fs.readFileSync(output, "utf8")).toBe("do not overwrite");
});

test("manual override preserves the explicit rejection", async () => {
  await historicalAssessment();
  expect((await state()).detail.status).toBe("не подходит");
  expect(calls).toEqual([]);
  await page
    .getByRole("button", { name: "Написать письмо по этой вакансии" })
    .click();
  await done();
  expect((await state()).detail.status).toBe("готово");
  expect((await state()).items[0].status).toBe("не подходит");
  expect(calls).toEqual(["local-letter"]);
});

test("queue continues after error and low match, results survive restart", async () => {
  for (const value of [
    "FAIL_TEST Вакансия",
    "LOW_TEST Вакансия",
    "Хорошая вакансия",
  ]) {
    await page
      .getByRole("textbox", { name: "Текст вакансии", exact: true })
      .fill(value);
    await page.getByRole("button", { name: "В очередь", exact: true }).click();
    await expect(
      page.getByRole("textbox", { name: "Текст вакансии", exact: true }),
    ).toHaveValue("");
  }
  await page
    .getByRole("button", { name: "Запустить очередь", exact: true })
    .click();
  await done();
  expect((await state()).items.map((r) => r.status)).toEqual([
    "ошибка",
    "готово",
    "готово",
  ]);
  await app.close();
  await launch();
  await nav("Библиотека");
  await expect(page.locator(".library-row")).toHaveCount(3);
  await page.getByRole("textbox", { name: "Поиск вакансии" }).fill("Хорошая");
  await expect(page.locator(".library-row")).toHaveCount(1);
  await page.locator(".row-title").click();
  await expect(page.getByTestId("result-text")).toContainText("Здравствуйте");
});

test("cancellation keeps unfinished text and leaves remaining queue pending", async () => {
  await page.evaluate(() =>
    window.coverforge.preferences({ require_check: false }),
  );
  for (const text of ["WAIT_TEST Вакансия", "Следующая вакансия"])
    await page.evaluate((text) => window.coverforge.add({ text }), text);
  await page.evaluate(() => window.coverforge.queue());
  await expect
    .poll(async () => (await state()).items[0].status)
    .toBe("генерация");
  await page.waitForTimeout(150);
  await page.getByRole("button", { name: "Остановить", exact: true }).click();
  await done();
  let s = await state();
  expect(s.items.map((r) => r.status)).toEqual(["остановлено", "ожидает"]);
  await page.evaluate(
    (id) => window.coverforge.select({ id }),
    (await state()).items[0].id,
  );
  s = await state();
  expect(s.detail.partial_letter.length).toBeGreaterThan(0);
  expect(s.detail.letter).toBe("");
  await app.close();
  await launch();
  s = await state();
  expect(s.items[0].status).toBe("остановлено");
});

test("models only on explicit request and settings persist", async () => {
  await nav("Настройки");
  await page
    .getByRole("button", { name: "Обновить модели", exact: true })
    .click();
  await expect.poll(() => calls).toEqual(["models"]);
  await expect(
    page.getByRole("checkbox", { name: "Оценка перед письмом" }),
  ).toHaveCount(0);
  await expect(
    page.getByLabel("Модель для оценки", { exact: true }),
  ).toHaveCount(0);
  await page
    .getByLabel("Модель для письма", { exact: true })
    .fill("local-letter-updated");
  await page.getByLabel("Модель для письма", { exact: true }).press("Tab");
  await expect(
    page.getByLabel("Модель для письма", { exact: true }),
  ).toHaveValue("local-letter-updated");
  await page
    .getByRole("button", { name: "Сохранить настройки", exact: true })
    .click();
  await expect
    .poll(async () => (await state()).preferences.generation_model)
    .toBe("local-letter-updated");
  expect((await state()).preferences.threshold).toBe(0);
  await page
    .getByRole("textbox", { name: "Адрес сервера" })
    .fill("https://example.com/v1");
  await page
    .getByRole("button", { name: "Сохранить настройки", exact: true })
    .click();
  await expect(page.getByRole("alert")).toContainText("локальный");
  expect((await state()).preferences.endpoint).toBe(endpoint);
});

test("context and draft persist, existing letters stay intact", async () => {
  await generate();
  const old = (await state()).detail.letter;
  await nav("Контекст");
  await page
    .getByRole("textbox", { name: "Резюме", exact: true })
    .fill("Новый обезличенный опыт SQL и Python.");
  await page
    .getByRole("button", { name: "Сохранить контекст", exact: true })
    .click();
  await nav("Мастерская");
  await page
    .getByRole("textbox", { name: "Текст вакансии", exact: true })
    .fill("Сохранённый черновик");
  await page.getByRole("button", { name: "Сохранить черновик" }).click();
  await expect
    .poll(async () => (await state()).draft)
    .toBe("Сохранённый черновик");
  await app.close();
  await launch();
  await expect(
    page.getByRole("textbox", { name: "Текст вакансии", exact: true }),
  ).toHaveValue("Сохранённый черновик");
  expect((await state()).context.resume).toContain("Новый");
  expect((await state()).items[0].status).toBe("готово");
  await page.evaluate(
    (id) => window.coverforge.select({ id }),
    (await state()).items[0].id,
  );
  expect((await state()).detail.letter).toBe(old);
});

test("close dirty editor prompts; cancel keeps window", async () => {
  await page
    .getByRole("textbox", { name: "Текст вакансии", exact: true })
    .fill("Несохранённый редактор");
  await page.waitForTimeout(100);
  await app.evaluate(({ dialog, BrowserWindow }) => {
    dialog.showMessageBox = async (owner, options) => {
      globalThis.closePrompt = options;
      return { response: 0 };
    };
    BrowserWindow.getAllWindows()[0].close();
  });
  await expect
    .poll(() => app.evaluate(() => globalThis.closePrompt?.title))
    .toBe("Есть несохранённые изменения");
  await expect(
    page.getByRole("textbox", { name: "Текст вакансии", exact: true }),
  ).toHaveValue("Несохранённый редактор");
});

test("layouts, light and dark, zoom 150 percent and keyboard focus", async () => {
  await generate();
  fs.mkdirSync(path.join(root, "docs/screenshots"), { recursive: true });
  for (const [width, height] of [
    [1380, 920],
    [1100, 760],
    [900, 650],
  ]) {
    await app.evaluate(
      ({ BrowserWindow }, { width, height }) =>
        BrowserWindow.getAllWindows()[0].setSize(width, height),
      { width, height },
    );
    await page.waitForTimeout(250);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    const overlap = await page.evaluate(() => {
      const [a, b] = [...document.querySelectorAll(".studio-grid>.card")].map(
        (x) => x.getBoundingClientRect(),
      );
      return a.right > b.left && a.top < b.bottom && b.top < a.bottom;
    });
    expect(overlap).toBe(false);
  }
  await app.evaluate(({ BrowserWindow }) =>
    BrowserWindow.getAllWindows()[0].setSize(1380, 920),
  );
  await page.waitForTimeout(250);
  await page.screenshot({
    path: path.join(root, "docs/screenshots/studio-light.png"),
  });
  await page.getByRole("button", { name: "Тёмная тема", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.waitForTimeout(250);
  await page.screenshot({
    path: path.join(root, "docs/screenshots/studio-dark.png"),
  });
  await page.keyboard.press("Tab");
  expect(
    await page.evaluate(() => document.activeElement?.tagName !== "BODY"),
  ).toBe(true);
  await app.evaluate(({ BrowserWindow }) => {
    BrowserWindow.getAllWindows()[0].setSize(900, 650);
    BrowserWindow.getAllWindows()[0].webContents.setZoomFactor(1.5);
  });
  await page.waitForTimeout(300);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await app.evaluate(({ BrowserWindow }) => {
    BrowserWindow.getAllWindows()[0].webContents.setZoomFactor(1);
    BrowserWindow.getAllWindows()[0].setSize(1380, 920);
  });
  await nav("Настройки");
  await page.screenshot({
    path: path.join(root, "docs/screenshots/settings-dark.png"),
  });
});

test("remove confirmation and retry keep expected records", async () => {
  await historicalAssessment();
  await nav("Библиотека");
  await page
    .getByRole("button", { name: "Повторить EXPLICIT_REJECT_CASE Вакансия" })
    .click();
  await expect
    .poll(async () => (await state()).items[0].status)
    .toBe("ожидает");
  await page
    .getByRole("button", { name: "Удалить EXPLICIT_REJECT_CASE Вакансия" })
    .click();
  await page.getByRole("button", { name: "Отмена", exact: true }).click();
  expect((await state()).items.length).toBe(1);
  await page
    .getByRole("button", { name: "Удалить EXPLICIT_REJECT_CASE Вакансия" })
    .click();
  await page
    .getByRole("button", { name: "Удалить запись", exact: true })
    .click();
  await expect.poll(async () => (await state()).items.length).toBe(0);
});

test("close active operation can continue, then cancel and shutdown backend", async () => {
  await page.evaluate(() =>
    window.coverforge.start({ text: "WAIT_TEST Вакансия", mode: "generate" }),
  );
  await expect.poll(async () => (await state()).busy).toBe(true);
  await app.evaluate(({ dialog, BrowserWindow }) => {
    dialog.showMessageBox = async (owner, options) => {
      globalThis.activePrompt = options;
      return { response: 0 };
    };
    BrowserWindow.getAllWindows()[0].close();
  });
  await expect
    .poll(() => app.evaluate(() => globalThis.activePrompt?.title))
    .toBe("Идёт обработка");
  expect((await state()).busy).toBe(true);
  const ownerPid = await app.evaluate(() => process.pid);
  const script = `Get-CimInstance Win32_Process -Filter "ParentProcessId=${ownerPid}" | Where-Object { $_.CommandLine -match 'worker.py|coverforge-backend.exe' } | Select-Object -ExpandProperty ProcessId`;
  const pid = Number(
    execFileSync("powershell.exe", ["-NoProfile", "-Command", script], {
      encoding: "utf8",
      windowsHide: true,
    }).trim(),
  );
  expect(pid).toBeGreaterThan(0);
  await app.evaluate(({ dialog, BrowserWindow }) => {
    dialog.showMessageBox = async () => ({ response: 1 });
    BrowserWindow.getAllWindows()[0].close();
  });
  await expect
    .poll(() => {
      try {
        process.kill(pid, 0);
        return true;
      } catch {
        return false;
      }
    })
    .toBe(false);
});

test("second launch reuses workspace instead of creating competing writers", async () => {
  await page.evaluate(() =>
    window.coverforge.add({ text: "Сохранённая запись" }),
  );
  const executable = process.env.COVERFORGE_EXECUTABLE || require("electron");
  execFileSync(
    executable,
    [
      ...(process.env.COVERFORGE_EXECUTABLE ? [] : [root]),
      `--profile-dir=${profile}`,
    ],
    { timeout: 10000, windowsHide: true, stdio: "ignore" },
  );
  expect((await state()).items).toHaveLength(1);
  expect(
    await app.evaluate(
      ({ BrowserWindow }) => BrowserWindow.getAllWindows().length,
    ),
  ).toBe(1);
  expect(
    JSON.parse(fs.readFileSync(path.join(profile, "workspace.json"), "utf8"))
      .items,
  ).toHaveLength(1);
});

test("library reads in place, keeps tabs, filters and selection after deletion", async () => {
  await generate("Первая вакансия\nSQL и аналитика");
  await generate("Вторая вакансия\nИсследования продукта");
  await nav("Библиотека");
  await expect(
    page.getByRole("heading", { name: "Ваши отклики." }),
  ).toBeVisible();
  await expect(page.locator('.row-title[aria-current="true"]')).toContainText(
    "Вторая",
  );
  await page.getByRole("tab", { name: "Письмо", exact: true }).click();
  await page.getByRole("button", { name: "Следующая", exact: true }).click();
  await expect(page.locator('.row-title[aria-current="true"]')).toContainText(
    "Первая",
  );
  await expect(
    page.getByRole("tab", { name: "Письмо", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("result-text")).toContainText("Здравствуйте");
  await page.locator('.row-title[aria-current="true"]').focus();
  await page.keyboard.press("ArrowUp");
  await expect(page.locator('.row-title[aria-current="true"]')).toContainText(
    "Вторая",
  );
  await page.getByRole("tab", { name: "Исходник" }).click();
  await expect(page.getByTestId("result-text")).toContainText(
    "Исследования продукта",
  );
  await page.getByRole("button", { name: "Следующая", exact: true }).click();
  await expect(page.getByTestId("result-text")).toContainText(
    "SQL и аналитика",
  );
  await page.getByRole("textbox", { name: "Поиск вакансии" }).fill("Вторая");
  await expect(page.locator(".library-row")).toHaveCount(1);
  await expect(page.getByTestId("result-text")).toContainText(
    "Исследования продукта",
  );
  await expect(
    page.getByRole("button", { name: "Следующая", exact: true }),
  ).toBeDisabled();
  await page
    .getByRole("textbox", { name: "Поиск вакансии" })
    .fill("Нет такой вакансии");
  await expect(
    page.getByText("Нет подходящих записей", { exact: true }),
  ).toBeVisible();
  await expect(page.getByTestId("result-text")).toHaveCount(0);
  await page.getByRole("textbox", { name: "Поиск вакансии" }).fill("");
  await page.getByRole("button", { name: "Удалить Вторая вакансия" }).click();
  await page
    .getByRole("button", { name: "Удалить запись", exact: true })
    .click();
  await expect(page.locator('.row-title[aria-current="true"]')).toContainText(
    "Первая",
  );
  await expect(page.getByTestId("result-text")).toContainText(
    "SQL и аналитика",
  );
  expect(calls).toEqual(["local-letter", "local-letter"]);
});

test("library opens only saved HH URLs and copies letters without leaving", async () => {
  await generate();
  await app.close();
  const file = path.join(profile, "workspace.json");
  const data = JSON.parse(fs.readFileSync(file, "utf8"));
  data.items[0].url = "https://hh.ru/vacancy/12345678";
  fs.writeFileSync(file, JSON.stringify(data));
  await launch();
  await app.evaluate(({ shell }) => {
    shell.openExternal = async (url) => {
      globalThis.openedVacancy = url;
    };
  });
  await nav("Библиотека");
  await page.getByRole("button", { name: "Открыть HH", exact: true }).click();
  expect(await app.evaluate(() => globalThis.openedVacancy)).toBe(
    "https://hh.ru/vacancy/12345678",
  );
  await page.getByRole("button", { name: "Копировать", exact: true }).click();
  expect(await app.evaluate(({ clipboard }) => clipboard.readText())).toContain(
    "Здравствуйте!",
  );
  await expect(
    page.getByRole("heading", { name: "Ваши отклики." }),
  ).toBeVisible();
  await app.close();
  data.items[0].url = "https://hh.ru.evil.example/vacancy/12345678";
  fs.writeFileSync(file, JSON.stringify(data));
  await launch();
  await app.evaluate(({ shell }) => {
    shell.openExternal = async () => {
      throw new Error("must not open");
    };
  });
  const message = await page.evaluate(async (id) => {
    try {
      await window.coverforge.openVacancy(id);
      return "unexpected";
    } catch (error) {
      return String(error);
    }
  }, data.items[0].id);
  expect(message).toContain("Недопустимая ссылка HH");
});

test("library panes scroll separately in both themes and compact windows", async () => {
  for (let i = 0; i < 30; i++) {
    await page.evaluate(
      (i) =>
        window.coverforge.add({
          text: `Вакансия ${i}\n` + "Задачи и условия вакансии. ".repeat(500),
        }),
      i,
    );
  }
  await nav("Библиотека");
  await page.getByRole("tab", { name: "Исходник" }).click();
  for (const theme of ["light", "dark"]) {
    await page.evaluate(
      (theme) => window.coverforge.preferences({ theme }),
      theme,
    );
    for (const [width, height, zoom] of [
      [1280, 800, 1],
      [1024, 720, 1],
      [900, 650, 1.5],
    ]) {
      await app.evaluate(
        ({ BrowserWindow }, { width, height, zoom }) => {
          const win = BrowserWindow.getAllWindows()[0];
          win.setSize(width, height);
          win.webContents.setZoomFactor(zoom);
        },
        { width, height, zoom },
      );
      await page.waitForTimeout(150);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      if (zoom === 1) {
        const geometry = await page.evaluate(() => {
          const list = document.querySelector(".library-list");
          const text = document.querySelector('[data-testid="result-text"]');
          const a = list.getBoundingClientRect(),
            b = text.getBoundingClientRect();
          list.scrollTop = 100;
          text.scrollTop = 100;
          return {
            separated: a.right <= b.left,
            listScroll: list.scrollTop,
            textScroll: text.scrollTop,
            visibleBottom:
              document.querySelector(".result-actions").getBoundingClientRect()
                .bottom <= innerHeight,
          };
        });
        expect(geometry.separated).toBe(true);
        expect(geometry.listScroll).toBeGreaterThan(0);
        expect(geometry.textScroll).toBeGreaterThan(0);
        expect(geometry.visibleBottom).toBe(true);
      }
      if (width === 1280)
        await page.screenshot({
          path: path.join(root, `docs/screenshots/library-${theme}.png`),
        });
    }
  }
});

test("clear library confirms once, clears hidden records and persists other data", async () => {
  await generate("Готовая вакансия");
  await page.evaluate(() =>
    window.coverforge.add({ text: "Ожидающая вакансия" }),
  );
  await page
    .getByRole("textbox", { name: "Текст вакансии", exact: true })
    .fill("Сохранённый черновик");
  await page
    .getByRole("button", { name: "Сохранить черновик", exact: true })
    .click();
  await expect
    .poll(async () => (await state()).draft)
    .toBe("Сохранённый черновик");
  const before = await state();
  const exported = path.join(profile, "exported-letter.txt");
  fs.writeFileSync(exported, "Экспортированное письмо");
  await nav("Библиотека");
  await page.getByRole("textbox", { name: "Поиск вакансии" }).fill("Готовая");
  await expect(page.locator(".library-row")).toHaveCount(1);
  await page
    .getByRole("button", { name: "Очистить библиотеку", exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "Очистить всю библиотеку?" });
  await expect(dialog).toContainText("все записи: 2");
  await expect(
    dialog.getByRole("button", { name: "Отмена", exact: true }),
  ).toBeFocused();
  await dialog.getByRole("button", { name: "Отмена", exact: true }).click();
  expect((await state()).items.length).toBe(2);
  await page
    .getByRole("button", { name: "Очистить библиотеку", exact: true })
    .click();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await page
    .getByRole("button", { name: "Очистить библиотеку", exact: true })
    .click();
  await dialog
    .getByRole("button", { name: "Удалить все записи", exact: true })
    .click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator(".library-row")).toHaveCount(0);
  await expect(page.getByTestId("result-text")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Очистить библиотеку", exact: true }),
  ).toBeDisabled();
  const after = await state();
  expect(after.items).toEqual([]);
  expect(after.detail).toBeNull();
  expect(after.context).toEqual(before.context);
  expect(after.preferences).toEqual(before.preferences);
  expect(after.draft).toBe(before.draft);
  expect(fs.readFileSync(exported, "utf8")).toBe("Экспортированное письмо");
  await app.close();
  await launch();
  expect((await state()).items).toEqual([]);
  await expect(
    page.getByRole("textbox", { name: "Текст вакансии", exact: true }),
  ).toHaveValue("Сохранённый черновик");
});

test("clear library is disabled and rejected during processing", async () => {
  await page.evaluate(() =>
    window.coverforge.start({ text: "WAIT_TEST Вакансия", mode: "generate" }),
  );
  await expect.poll(async () => (await state()).busy).toBe(true);
  await nav("Библиотека");
  await expect(
    page.getByRole("button", { name: "Очистить библиотеку", exact: true }),
  ).toBeDisabled();
  const message = await page.evaluate(async () => {
    try {
      await window.coverforge.clear_library({ confirmed: true });
      return "unexpected";
    } catch (error) {
      return String(error);
    }
  });
  expect(message).toContain("Дождитесь завершения");
  expect((await state()).items.length).toBe(1);
  await page.getByRole("button", { name: "Остановить", exact: true }).click();
  await done();
  await expect(
    page.getByRole("button", { name: "Очистить библиотеку", exact: true }),
  ).toBeEnabled();
});

for (const [marker, status, decision] of [
  ["EXPLICIT_REJECT_CASE", "не подходит", "REJECT"],
  ["EXPLICIT_REVIEW_CASE", "нужно уточнить", "REVIEW"],
]) {
  test(`legacy: ${decision} remains readable without model requests`, async () => {
    await historicalAssessment(marker + " Вакансия", status, decision);
    const current = await state();
    expect(current.detail.status).toBe(status);
    expect(current.detail.decision).toBe(decision);
    expect(current.detail.percent).toBe(99);
    expect(current.detail.letter).toBe("");
    expect(calls).toEqual([]);
    await expect(page.locator(".assessment-decision")).toContainText(
      decision === "REJECT" ? "Отказ" : "Нужно уточнить",
    );
    await page.getByRole("tab", { name: /оценка/i }).click();
    await expect(page.getByTestId("result-text")).toContainText("РЕШЕНИЕ:");
    await nav("Библиотека");
    await page
      .getByRole("combobox", { name: "Статус вакансии" })
      .selectOption(status);
    await expect(page.locator(".library-row")).toHaveCount(1);
  });
}

test("disabled assessment does not require its model", async () => {
  await page.evaluate(() =>
    window.coverforge.preferences({ require_check: false, match_model: "" }),
  );
  await generate("INVALID_ASSESSMENT_CASE Вакансия");
  const current = await state();
  expect(current.detail.status).toBe("готово");
  expect(current.detail.match).toBe("");
  expect(calls).toEqual(["local-letter"]);
});

test("quality: finished letter is available without a review request", async () => {
  await generate("Вакансия для проверки завершения");
  const current = await state();
  expect(current.detail.status).toBe("готово");
  expect(current.detail.letter).toContain("Здравствуйте");
  expect(current.detail.partial_letter).toBe("");
  expect(calls).toEqual(["local-letter"]);
  await page.getByRole("button", { name: "Копировать", exact: true }).click();
  expect(await app.evaluate(({ clipboard }) => clipboard.readText())).toBe(
    current.detail.letter,
  );
});

test("letter generation does not request a score or decision", async () => {
  await generate("LOW_TEST Вакансия");
  const current = await state();
  expect(current.detail.status).toBe("готово");
  expect(current.detail.decision).toBeNull();
  expect(current.detail.percent).toBeNull();
  expect(calls).toEqual(["local-letter"]);
});

test("quality: template letter is copied and exported as a warned draft", async () => {
  await generate("TEMPLATE_LETTER_CASE Вакансия");
  const current = await state();
  expect(current.detail.status).toBe("готово");
  expect(current.detail.letter_warning).toContain("Проверьте подпись");
  expect(calls).toEqual(["local-letter"]);
  await expect(page.getByTestId("letter-warning")).toBeVisible();
  await page
    .getByRole("button", { name: "Копировать черновик", exact: true })
    .click();
  expect(await app.evaluate(({ clipboard }) => clipboard.readText())).toBe(
    current.detail.letter,
  );
  const output = path.join(profile, "own-draft.txt");
  await app.evaluate(({ dialog }, file) => {
    dialog.showSaveDialog = async () => ({ canceled: false, filePath: file });
  }, output);
  await page
    .getByRole("button", { name: "Сохранить черновик .txt", exact: true })
    .click();
  await expect.poll(() => fs.existsSync(output)).toBe(true);
  expect(fs.readFileSync(output, "utf8")).toBe(current.detail.letter);
  await page.getByRole("tab", { name: "Исходник" }).click();
  await expect(page.getByTestId("letter-warning")).toHaveCount(0);
  await app.close();
  await launch();
  await nav("Библиотека");
  await expect(page.getByTestId("letter-warning")).toBeVisible();
});

test("editor: transfer confirms replacement and cancellation keeps text", async () => {
  await generate("Исходная вакансия\nЗадачи SQL");
  const editor = page.getByRole("textbox", {
    name: "Текст вакансии",
    exact: true,
  });
  await editor.fill("Другой несохранённый текст");
  await nav("Библиотека");
  await page.getByRole("button", { name: "В редактор", exact: true }).click();
  const confirmation = page.getByRole("dialog", {
    name: "Заменить текст в редакторе?",
  });
  await confirmation
    .getByRole("button", { name: "Отмена", exact: true })
    .click();
  await nav("Мастерская");
  await expect(editor).toHaveValue("Другой несохранённый текст");
  await page.getByRole("button", { name: "В редактор", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(confirmation).toHaveCount(0);
  await expect(editor).toHaveValue("Другой несохранённый текст");
  await page.getByRole("button", { name: "В редактор", exact: true }).click();
  await confirmation
    .getByRole("button", { name: "Заменить текст", exact: true })
    .click();
  await expect(editor).toHaveValue("Исходная вакансия\nЗадачи SQL");
});

for (const rejected of [false, true]) {
  test(`editor: manual generation preserves editor and saved draft (rejected=${rejected})`, async () => {
    await historicalAssessment();
    const editor = page.getByRole("textbox", {
      name: "Текст вакансии",
      exact: true,
    });
    await editor.fill("Отдельный сохранённый черновик");
    await page
      .getByRole("button", { name: "Сохранить черновик", exact: true })
      .click();
    await editor.fill("Отдельный несохранённый текст");
    if (rejected)
      await page.evaluate(() =>
        window.coverforge.preferences({ generation_model: "" }),
      );
    const before = await state();
    await page
      .getByRole("button", {
        name: "Написать письмо по этой вакансии",
        exact: true,
      })
      .click();
    if (rejected) {
      await expect(page.getByRole("alert")).toContainText(
        "Укажите модель письма",
      );
      expect((await state()).items.length).toBe(before.items.length);
    } else {
      await done();
      expect((await state()).detail.status).toBe("готово");
    }
    await expect(editor).toHaveValue("Отдельный несохранённый текст");
    expect((await state()).draft).toBe("Отдельный сохранённый черновик");
  });
}

test("editor: busy and dirty exit uses one explicit combined confirmation", async () => {
  const editor = page.getByRole("textbox", {
    name: "Текст вакансии",
    exact: true,
  });
  await editor.fill("Несохранённый текст во время очереди");
  await page.evaluate(() =>
    window.coverforge.add({ text: "WAIT_TEST Вакансия" }),
  );
  await page.evaluate(() => window.coverforge.queue());
  await expect.poll(async () => (await state()).busy).toBe(true);
  await expect
    .poll(() =>
      app.evaluate(
        () =>
          new Promise((resolve) => {
            // Let the renderer's editor:dirty IPC arrive before requesting close.
            setTimeout(() => resolve(true), 50);
          }),
      ),
    )
    .toBe(true);
  await app.evaluate(({ dialog, BrowserWindow }) => {
    globalThis.editorClosePrompts = [];
    dialog.showMessageBox = async (owner, options) => {
      globalThis.editorClosePrompts.push(options);
      return { response: 0 };
    };
    BrowserWindow.getAllWindows()[0].close();
  });
  await expect
    .poll(() => app.evaluate(() => globalThis.editorClosePrompts.length))
    .toBe(1);
  const confirmation = await app.evaluate(
    () => globalThis.editorClosePrompts[0],
  );
  expect(confirmation.title).toBe(
    "Идёт обработка и есть несохранённые изменения",
  );
  expect(confirmation.detail).toContain("будут потеряны");
  expect(confirmation.buttons[1]).toContain("без сохранения");
  expect((await state()).busy).toBe(true);
  await expect(editor).toHaveValue("Несохранённый текст во время очереди");
  await app.evaluate(({ dialog }) => {
    dialog.showMessageBox = async () => ({ response: 1 });
  });
  const ownedProcess = app.process();
  await app.close();
  app = null;
  await expect
    .poll(
      () => ownedProcess.exitCode !== null || ownedProcess.signalCode !== null,
    )
    .toBe(true);
  const stored = JSON.parse(
    fs.readFileSync(path.join(profile, "workspace.json"), "utf8"),
  );
  expect(stored.items[0].status).toBe("остановлено");
  expect(stored.draft).toBe("");
});

test("library: failed automatic selection does not retry itself", async () => {
  await page.evaluate(() =>
    window.coverforge.add({ text: "Запись для выбора" }),
  );
  await app.close();
  await launch();
  await app.evaluate(({ ipcMain }) => {
    globalThis.selectionAttempts = 0;
    ipcMain.removeHandler("api:select");
    ipcMain.handle("api:select", () => {
      globalThis.selectionAttempts++;
      throw new Error("test selection failure");
    });
  });
  await nav("Библиотека");
  await expect(page.getByRole("alert")).toContainText("test selection failure");
  await page.evaluate(() => window.coverforge.preferences({ theme: "dark" }));
  await page.waitForTimeout(200);
  expect(await app.evaluate(() => globalThis.selectionAttempts)).toBe(1);
  await page.locator(".row-title").click();
  await expect
    .poll(() => app.evaluate(() => globalThis.selectionAttempts))
    .toBe(2);
  await page.waitForTimeout(200);
  expect(await app.evaluate(() => globalThis.selectionAttempts)).toBe(2);
});

test("library: active result opens from settings and preserves a visible tab", async () => {
  await page.evaluate(() =>
    window.coverforge.start({
      text: "WAIT_TEST Активная вакансия",
      mode: "generate",
    }),
  );
  await expect.poll(async () => (await state()).busy).toBe(true);
  await nav("Настройки");
  await page
    .getByRole("button", { name: "К результату", exact: false })
    .click();
  await expect(
    page.getByRole("heading", { name: "Ваши отклики." }),
  ).toBeVisible();
  await expect(page.locator('.row-title[aria-current="true"]')).toContainText(
    "WAIT_TEST",
  );
  await page.getByRole("tab", { name: "Исходник" }).click();
  await page
    .getByRole("textbox", { name: "Поиск вакансии" })
    .fill("Исключить активную запись");
  await page
    .getByRole("button", { name: "К результату", exact: false })
    .click();
  await expect(page.getByRole("tab", { name: "Исходник" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.locator('.row-title[aria-current="true"]')).toContainText(
    "WAIT_TEST",
  );
  await page.getByRole("button", { name: "Остановить", exact: true }).click();
  await done();
});

test("library: long diagnostics scroll without hiding the draft and actions", async () => {
  await page.evaluate(() =>
    window.coverforge.add({ text: "Тестовая вакансия с ошибкой" }),
  );
  await app.close();
  const file = path.join(profile, "workspace.json");
  const stored = JSON.parse(fs.readFileSync(file, "utf8"));
  stored.items[0].status = "ошибка";
  stored.items[0].error = "Подробная ошибка ".repeat(2000);
  stored.items[0].partial_letter = "Сохранённый незавершённый текст";
  fs.writeFileSync(file, JSON.stringify(stored));
  await launch();
  await app.evaluate(({ BrowserWindow }) =>
    BrowserWindow.getAllWindows()[0].setSize(1024, 720),
  );
  await nav("Библиотека");
  const diagnostics = page.getByLabel("Диагностика результата", {
    exact: true,
  });
  await expect(diagnostics).toBeVisible();
  await expect(page.getByTestId("result-text")).toContainText(
    "Сохранённый незавершённый текст",
  );
  const geometry = await page.evaluate(() => {
    const error = document.querySelector(".reader > .inline-error");
    const text = document.querySelector('[data-testid="result-text"]');
    const actions = document.querySelector(".result-actions");
    const before = error.scrollTop;
    error.scrollTop = 100;
    return {
      scrolls: error.scrollTop > before,
      errorBottom: error.getBoundingClientRect().bottom,
      textTop: text.getBoundingClientRect().top,
      textHeight: text.getBoundingClientRect().height,
      actionsBottom: actions.getBoundingClientRect().bottom,
      windowHeight: innerHeight,
      readerBottom: actions.closest(".reader").getBoundingClientRect().bottom,
    };
  });
  expect(geometry.scrolls).toBe(true);
  expect(geometry.errorBottom).toBeLessThanOrEqual(geometry.textTop);
  expect(geometry.textHeight).toBeGreaterThan(0);
  expect(geometry.actionsBottom).toBeLessThanOrEqual(geometry.windowHeight);
  expect(geometry.actionsBottom).toBeLessThanOrEqual(geometry.readerBottom);
  await expect(
    page.getByRole("button", { name: "Копировать", exact: true }),
  ).toBeDisabled();
});

test("saved assessment settings cannot add requests or block a letter", async () => {
  await page.evaluate(() => window.coverforge.preferences({require_check:true,threshold:100,match_model:"local-match"}));
  await app.close(); await launch();
  expect((await state()).preferences.require_check).toBe(false);
  await generate("LOW_TEST Вакансия");
  expect((await state()).detail.status).toBe("готово");
  expect((await state()).detail.percent).toBeNull();
  expect(calls).toEqual(["local-letter"]);
  await expect(page.getByRole("button",{name:"Только оценить",exact:true})).toHaveCount(0);
  await expect(page.getByRole("tab",{name:"Оценка",exact:true})).toHaveCount(0);
});

test("regenerate selected letter queues the same record and uses the new model", async () => {
  await generate("Вакансия для новой модели");
  const before = await state();
  const old = before.detail;
  const oldCalls = calls.slice();
  await nav("Библиотека");
  await page
    .getByRole("button", { name: "Перегенерировать письмо", exact: true })
    .click();
  await expect.poll(async () => (await state()).detail.status).toBe("ожидает");
  expect(calls).toEqual(oldCalls);
  expect((await state()).detail.letter).toBe(old.letter);
  await expect(
    page.getByRole("combobox", { name: "Статус вакансии" }),
  ).toHaveValue("ожидает");
  await app.close();
  await launch();
  expect((await state()).items).toHaveLength(1);
  expect((await state()).items[0].id).toBe(old.id);
  expect((await state()).items[0].status).toBe("ожидает");
  await page.evaluate(() =>
    window.coverforge.preferences({ generation_model: "local-letter-new" }),
  );
  await nav("Библиотека");
  await page.getByRole("button", { name: /Обработать очередь/ }).click();
  await done();
  const after = await state();
  expect(after.items).toHaveLength(1);
  expect(after.items[0].id).toBe(old.id);
  expect(after.items[0].status).toBe("готово");
  expect(calls).toEqual(["local-letter", "local-letter-new"]);
});

test("regenerate all includes hidden ready letters and preserves other records", async () => {
  await generate("Первая готовая");
  await generate("Вторая готовая");
  await page.evaluate(() => window.coverforge.add({ text: "Уже ожидающая" }));
  await nav("Библиотека");
  await page.getByRole("textbox", { name: "Поиск вакансии" }).fill("Первая");
  await page
    .getByRole("combobox", { name: "Статус вакансии" })
    .selectOption("готово");
  await expect(page.locator(".library-row")).toHaveCount(1);
  const before = await state();
  const letters = before.items.map((r) => r.id);
  await page
    .getByRole("button", { name: /Перегенерировать все готовые/ })
    .click();
  await expect
    .poll(async () =>
      (await state()).items.every((r) => r.status === "ожидает"),
    )
    .toBe(true);
  expect((await state()).items.map((r) => r.id)).toEqual(letters);
  expect(calls).toEqual(["local-letter", "local-letter"]);
  await expect(page.locator(".library-row")).toHaveCount(3);
  await expect(
    page.getByRole("button", { name: /Перегенерировать все готовые/ }),
  ).toBeDisabled();
  await app.close();
  await launch();
  expect((await state()).items.every((r) => r.status === "ожидает")).toBe(true);
  await nav("Библиотека");
  await page.locator(".row-title").filter({ hasText: "Первая" }).click();
  await expect(page.getByTestId("result-text")).toContainText("Здравствуйте");
});

test("regeneration controls and API are blocked while processing", async () => {
  await generate("Готовая вакансия");
  const id = (await state()).detail.id;
  await page.evaluate(() =>
    window.coverforge.start({ text: "WAIT_TEST Вакансия" }),
  );
  await expect.poll(async () => (await state()).busy).toBe(true);
  await nav("Библиотека");
  await page
    .locator(".row-title")
    .filter({ hasText: "Готовая вакансия" })
    .click();
  await expect(
    page.getByRole("button", { name: "Перегенерировать письмо", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByRole("button", { name: /Перегенерировать все готовые/ }),
  ).toBeDisabled();
  const errors = await page.evaluate(async (id) => {
    const result = [];
    for (const params of [{ id }, { all_ready: true }])
      try {
        await window.coverforge.retry(params);
        result.push("");
      } catch (e) {
        result.push(String(e));
      }
    return result;
  }, id);
  expect(errors.every((e) => e.includes("Дождитесь"))).toBe(true);
  expect((await state()).items[0].status).toBe("готово");
  await page.evaluate(() => window.coverforge.cancel());
  await done();
});
