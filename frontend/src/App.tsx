import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronRight,
  ChevronLeft,
  Copy,
  Download,
  FileText,
  FolderInput,
  Layers,
  Link,
  LoaderCircle,
  Moon,
  PenLine,
  Play,
  Plus,
  RefreshCw,
  Search,
  Settings,
  ShieldCheck,
  Square,
  Sun,
  Trash2,
  UserRound,
  X,
} from "lucide-react";
import type { State, Preferences, Row } from "./types";
const api = window.coverforge;
type Page = "studio" | "library" | "context" | "settings";
const pages = [
  ["studio", "Мастерская", PenLine],
  ["library", "Библиотека", Layers],
  ["context", "Контекст", UserRound],
  ["settings", "Настройки", Settings],
] as const;
const names: Record<Page, string> = {
  studio: "Мастерская",
  library: "Библиотека",
  context: "Контекст",
  settings: "Настройки",
};
function Badge({ status }: { status: string }) {
  return (
    <span
      className={
        "badge " +
        (status === "готово"
          ? "good"
          : ["ошибка", "не подходит"].includes(status)
            ? "bad"
            : ["проверка", "генерация", "проверка письма"].includes(status)
              ? "working"
              : "")
      }
    >
      {status}
    </span>
  );
}
function Empty({ title, body }: { title: string; body: string }) {
  return (
    <div className="empty">
      <div className="empty-art">
        <FileText size={36} />
        <span>
          <PenLine size={17} />
        </span>
      </div>
      <h3>{title}</h3>
      <p>{body}</p>
    </div>
  );
}
export default function App() {
  const [state, setState] = useState<State | null>(null),
    [page, setPage] = useState<Page>("studio"),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [pending, setPending] = useState(false),
    [vacancy, setVacancy] = useState(""),
    [links, setLinks] = useState(""),
    [showLinks, setShowLinks] = useState(false),
    [tab, setTab] = useState<"letter" | "match" | "source">("letter"),
    [query, setQuery] = useState(""),
    [filter, setFilter] = useState("all"),
    [confirmRemove, setConfirmRemove] = useState<string | null>(null),
    [confirmClear, setConfirmClear] = useState(false),
    [confirmReplace, setConfirmReplace] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<Preferences | null>(null),
    [resume, setResume] = useState(""),
    [interview, setInterview] = useState(""),
    [contextDirty, setContextDirty] = useState(false),
    [prefsDirty, setPrefsDirty] = useState(false);
  function apply(value: State) {
    setState((previous) =>
      !previous || value.revision >= previous.revision ? value : previous,
    );
  }
  useEffect(() => {
    let alive = true;
    api
      .bootstrap()
      .then((value) => {
        if (!alive) return;
        apply(value);
        setVacancy(value.draft);
        setPrefs(value.preferences);
        setResume(value.context.resume);
        setInterview(value.context.interview);
      })
      .catch((e) => setError(String(e)));
    const off = api.onState(apply),
      offError = api.onError(setError);
    return () => {
      alive = false;
      off();
      offError();
    };
  }, []);
  useEffect(() => {
    if (state) document.documentElement.dataset.theme = state.preferences.theme;
  }, [state?.preferences.theme]);
  useEffect(() => {
    if (state && !prefsDirty) setPrefs(state.preferences);
  }, [state?.preferences, prefsDirty]);
  useEffect(() => {
    if (state)
      api
        .dirty(contextDirty || prefsDirty || vacancy !== state.draft)
        .catch(() => {});
  }, [contextDirty, prefsDirty, vacancy, state?.draft]);
  async function run(fn: () => Promise<State | unknown>, success = "") {
    setPending(true);
    setError("");
    setNotice("");
    try {
      const value = await fn();
      if (value && typeof value === "object" && "revision" in value)
        apply(value as State);
      if (success) setNotice(success);
      return value;
    } catch (e) {
      setError(String(e).replace(/^Error: /, ""));
    } finally {
      setPending(false);
    }
  }
  const autoSelectAttempt = useRef<string | null>(null);
  const libraryList = useRef<HTMLDivElement>(null);
  const readerText = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (page !== "library") {
      autoSelectAttempt.current = null;
      return;
    }
    if (!state || pending) return;
    const rows = state.items
      .filter(
        (row) =>
          (filter === "all" || row.status === filter) &&
          row.title.toLocaleLowerCase().includes(query.toLocaleLowerCase()),
      )
      .slice()
      .reverse();
    if (rows.length && !rows.some((row) => row.id === state.detail?.id)) {
      const attempt = JSON.stringify([filter, query, rows[0].id]);
      if (autoSelectAttempt.current === attempt) return;
      autoSelectAttempt.current = attempt;
      void run(() => api.select({ id: rows[0].id }));
    } else {
      autoSelectAttempt.current = null;
    }
  }, [page, state?.items, state?.detail?.id, query, filter, pending]);
  useEffect(() => {
    if (page !== "library") return;
    readerText.current?.scrollTo(0, 0);
    libraryList.current
      ?.querySelector('[aria-current="true"]')
      ?.scrollIntoView({ block: "nearest" });
  }, [page, state?.detail?.id, tab]);
  if (!state || !prefs)
    return (
      <div className="boot">
        <div className="brand-icon">
          <PenLine />
        </div>
        <h1>CoverLetterForge</h1>
        <p>{error || "Открываем мастерскую…"}</p>
      </div>
    );
  const locked = state.busy || pending || state.blocked;
  const ready = state.items.filter((row) => row.status === "готово").length,
    waiting = state.items.filter((row) => row.status === "ожидает").length;
  const detail = state.detail;
  const filtered = state.items
    .filter(
      (row) =>
        (filter === "all" || row.status === filter) &&
        row.title.toLocaleLowerCase().includes(query.toLocaleLowerCase()),
    )
    .slice()
    .reverse();
  const nav = (id: Page) => {
    setPage(id);
    setError("");
    setNotice("");
  };
  async function saveDraft() {
    await run(() => api.draft({ text: vacancy }), "Черновик сохранён");
  }
  async function start() {
    const result = await run(() => api.start({ text: vacancy }));
    if (result) {
      setVacancy("");
      setTab("letter");
    }
  }
  async function requeueReady(all = false) {
    const value = await run(
      () => api.retry(all ? { all_ready: true } : { id: detail!.id }),
      "Добавлено в очередь. Выберите модель в настройках и запустите обработку.",
    );
    if (value) {
      setQuery("");
      setFilter("ожидает");
      setPage("library");
    }
  }
  async function select(row: Row) {
    await run(() => api.select({ id: row.id }));
    if (page !== "library") {
      setTab(
        [
          "оценено",
          "низкое соответствие",
          "не подходит",
          "нужно уточнить",
        ].includes(row.status)
          ? "match"
          : "letter",
      );
      setPage("studio");
    }
  }

  function prefsChange(patch: Partial<Preferences>) {
    setPrefs({ ...prefs!, ...patch });
    setPrefsDirty(true);
  }
  const result = detail
    ? tab === "source"
      ? detail.vacancy
      : detail[tab] ||
        detail[("partial_" + tab) as "partial_letter" | "partial_match"]
    : "";
  const partial =
    !!detail &&
    tab !== "source" &&
    !detail[tab] &&
    !!detail[("partial_" + tab) as "partial_letter" | "partial_match"];
  function replaceEditor(text: string) {
    if (vacancy.trim() && vacancy !== text) {
      setConfirmReplace(text);
      return;
    }
    acceptEditorText(text);
  }
  function acceptEditorText(text: string) {
    setVacancy(text);
    setPage("studio");
    setNotice("Текст перенесён в редактор. Можно написать новое письмо.");
  }
  const reader = (
    <section className="card reader" aria-label="Просмотр результата">
      <div className="section-title">
        <h2>
          <span className="step">02</span>Результат
        </h2>
        {detail && <Badge status={detail.status} />}
      </div>
      <div className="tabs" role="tablist" aria-label="Результат">
        {(
          [
            ["letter", "Письмо"],
            ...(detail?.match || detail?.partial_match
              ? [
                  [
                    "match",
                    "Старая оценка",
                  ] as const,
                ]
              : []),
            ["source", "Исходник"],
          ] as const
        ).map(([key, title]) => (
          <button
            key={key}
            role="tab"
            aria-label={title}
            aria-selected={tab === key}
            className={tab === key ? "selected" : ""}
            onClick={() => setTab(key)}
          >
            {title}
            {key === "match" && detail?.percent != null && (
              <small>{detail.percent}%</small>
            )}
          </button>
        ))}
      </div>
      {detail && (
        <div className="result-heading">
          <h3>{detail.title}</h3>
          <span>
            {new Date(detail.created).toLocaleDateString("ru-RU")}
            {detail.settings &&
              ` · ${tab === "match" ? detail.settings.match_model : detail.settings.generation_model}`}
          </span>
        </div>
      )}
      {detail?.decision && (
        <div className="assessment-decision">
          Решение:{" "}
          {
            {
              MATCH: "Подходит",
              RESERVE: "Близкий резерв",
              REVIEW: "Нужно уточнить",
              REJECT: "Отказ",
            }[detail.decision]
          }
          {detail.percent != null && ` · условный балл ${detail.percent}/100`}
        </div>
      )}
      {detail?.match && (
        <div className="partial-note">
          Сохранённая оценка из прежней версии. Новые письма создаются без оценки.
        </div>
      )}
      {detail?.letter_review && detail.status === "готово" && (
        <div className="partial-note">
          Сохранён отзыв прежней версии. Новая генерация не выполняет отдельную
          проверку; проверьте факты перед отправкой.
        </div>
      )}
      {tab === "letter" && detail?.letter && detail.letter_warning && (
        <div
          className="partial-note"
          role="status"
          data-testid="letter-warning"
        >
          {detail.letter_warning}
        </div>
      )}
      {detail?.error && (
        <div
          className="inline-error"
          tabIndex={0}
          aria-label="Диагностика результата"
        >
          {detail.error}
        </div>
      )}
      {partial && (
        <div className="partial-note">
          {state.busy
            ? "Ответ появляется по мере генерации"
            : "Незавершённый ответ — проверьте перед использованием"}
        </div>
      )}
      {result ? (
        <div
          className={"prose " + (partial ? "partial" : "")}
          ref={readerText}
          tabIndex={0}
          data-testid="result-text"
        >
          {result}
        </div>
      ) : (
        <Empty
          title={
            tab === "letter"
              ? "Здесь будет ваше письмо"
              : tab === "match"
                ? "Сохранённая оценка"
                : "Сохранённая вакансия"
          }
          body={
            tab === "letter"
              ? "Без выдуманного опыта. С опорой на ваши материалы и конкретную вакансию."
              : "Откройте запись из библиотеки или начните обработку вакансии."
          }
        />
      )}
      {detail && (
        <div className="result-actions">
          <button
            className="secondary"
            disabled={tab === "source" || !detail[tab] || pending}
            onClick={() =>
              run(
                () => api.copy(detail.id, tab),
                tab === "letter" && detail.letter_warning
                  ? "Скопирован черновик: проверьте заполнители перед отправкой"
                  : "Скопировано",
              )
            }
          >
            <Copy size={15} />
            {tab === "letter" && detail.letter_warning
              ? "Копировать черновик"
              : "Копировать"}
          </button>
          <button
            className="secondary"
            disabled={tab === "source" || !detail[tab] || pending}
            onClick={async () => {
              const saved = await run(() => api.export(detail.id, tab));
              if (saved) setNotice("Файл сохранён");
            }}
          >
            <Download size={15} />
            {tab === "letter" && detail.letter_warning
              ? "Сохранить черновик .txt"
              : "Сохранить .txt"}
          </button>
          {detail.status === "готово" && (
            <button
              className="secondary"
              disabled={locked}
              onClick={() => requeueReady()}
            >
              <RefreshCw size={15} />
              Перегенерировать письмо
            </button>
          )}
          {detail.url && (
            <button
              className="secondary"
              disabled={pending}
              onClick={() => run(() => api.openVacancy(detail.id))}
            >
              <ArrowUpRight size={15} />
              Открыть HH
            </button>
          )}
          <button
            className="text-button"
            disabled={locked}
            onClick={() => replaceEditor(detail.vacancy)}
          >
            В редактор
          </button>
        </div>
      )}
      {detail &&
        ["низкое соответствие", "не подходит", "нужно уточнить"].includes(
          detail.status,
        ) && (
          <div className="threshold-note">
            <p>
              Автоматическое письмо не создавалось. Проверьте решение, условия и
              вопросы во вкладке «Оценка».
            </p>
            <button
              className="secondary"
              disabled={locked || contextDirty || prefsDirty}
              onClick={() => {
                run(() =>
                  api.start({
                    text: detail.vacancy,
                    mode: "generate",
                    override: true,
                    preserve_draft: true,
                  }),
                ).then((value) => {
                  if (value) {
                    setTab("letter");
                  }
                });
              }}
            >
              Написать письмо по этой вакансии
            </button>
          </div>
        )}
    </section>
  );
  const selectedIndex = filtered.findIndex((row) => row.id === detail?.id);
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon">
            <PenLine size={22} />
          </div>
          <div>
            <strong>
              CoverLetter<span>Forge</span>
            </strong>
            <small>Слова на вашей стороне</small>
          </div>
        </div>
        <div className="nav-label">РАБОЧЕЕ ПРОСТРАНСТВО</div>
        <nav>
          {pages.map(([id, label, Icon]) => (
            <button
              key={id}
              className={page === id ? "active" : ""}
              onClick={() => nav(id)}
            >
              <Icon size={19} />
              {label}
              {id === "library" && <em>{state.items.length}</em>}
            </button>
          ))}
        </nav>
        <div className="sidebar-note">
          <ShieldCheck size={20} />
          <strong>Ваш голос. Ваш опыт.</strong>
          <p>
            Локальная модель помогает с формой. Решение об отклике остаётся за
            вами.
          </p>
        </div>
        <button
          className="theme"
          disabled={locked || prefsDirty}
          onClick={() =>
            run(() =>
              api.preferences({
                theme: state.preferences.theme === "dark" ? "light" : "dark",
              }),
            )
          }
        >
          {state.preferences.theme === "dark" ? (
            <Sun size={17} />
          ) : (
            <Moon size={17} />
          )}{" "}
          {state.preferences.theme === "dark" ? "Светлая тема" : "Тёмная тема"}
        </button>
      </aside>
      <div className="body">
        <header className="topbar">
          <span>
            CoverLetterForge <ChevronRight size={14} /> <b>{names[page]}</b>
          </span>
          <span className="local">
            <span />
            Локально · LM Studio
          </span>
        </header>
        {(error || notice || state.warning) && (
          <div
            className={"banner " + (error || state.warning ? "error" : "")}
            role={error ? "alert" : "status"}
          >
            <span>{error || state.warning || notice}</span>
            <button
              aria-label="Скрыть сообщение"
              onClick={() => {
                setError("");
                setNotice("");
              }}
            >
              <X size={16} />
            </button>
          </div>
        )}
        {state.busy && (
          <div className="activity" role="status">
            <LoaderCircle size={17} className="spin" />
            <span>{state.message}</span>
            <button onClick={() => run(() => api.cancel())} disabled={pending}>
              <Square size={13} />
              Остановить
            </button>
            {state.active && (
              <button
                disabled={pending}
                onClick={async () => {
                  setQuery("");
                  setFilter("all");
                  const selected = await run(() =>
                    api.select({ id: state.active }),
                  );
                  if (
                    selected &&
                    typeof selected === "object" &&
                    "revision" in selected
                  ) {
                    if (page !== "studio" && page !== "library") {
                      setTab(
                        (selected as State).detail?.status === "проверка"
                          ? "match"
                          : "letter",
                      );
                      setPage("library");
                    }
                  }
                }}
              >
                К результату <ArrowUpRight size={14} />
              </button>
            )}
          </div>
        )}
        <main className={page === "library" ? "library-main" : undefined}>
          {page === "studio" && (
            <>
              <div className="page-heading">
                <div>
                  <span className="eyebrow">ОДИН ОТКЛИК — ОДНА ИСТОРИЯ</span>
                  <h1>Найдите свои слова.</h1>
                  <p>От текста вакансии к письму, в котором узнаёте себя.</p>
                </div>
                <button
                  className="secondary"
                  disabled={locked}
                  onClick={() => setShowLinks(!showLinks)}
                >
                  <Link size={16} />
                  По ссылкам HH
                </button>
              </div>
              {(!state.context.resume.trim() ||
                !state.context.interview.trim() ||
                !state.preferences.generation_model) && (
                <div className="setup-note">
                  <BookOpen size={21} />
                  <div>
                    <strong>Подготовим основу для хорошего письма</strong>
                    <p>
                      Добавьте резюме и профиль, затем выберите модель письма.
                      Всё сохранится для следующих откликов.
                    </p>
                  </div>
                  <button
                    onClick={() =>
                      nav(
                        !state.context.resume.trim() ||
                          !state.context.interview.trim()
                          ? "context"
                          : "settings",
                      )
                    }
                  >
                    Настроить <ArrowUpRight size={16} />
                  </button>
                </div>
              )}
              {showLinks && (
                <section className="card link-panel">
                  <div className="section-title">
                    <h2>
                      <Link size={19} />
                      Импорт вакансий HH
                    </h2>
                    <button
                      onClick={() => setShowLinks(false)}
                      aria-label="Закрыть импорт"
                    >
                      <X size={18} />
                    </button>
                  </div>
                  <p>
                    Отдельный Chrome сохраняет вашу обычную сессию. При проверке
                    доступа вкладка останется открытой для вас.
                  </p>
                  <textarea
                    aria-label="Ссылки HH"
                    value={links}
                    onChange={(e) => setLinks(e.target.value)}
                    placeholder={
                      "https://hh.ru/vacancy/12345678\nПо одной ссылке на строку"
                    }
                    disabled={locked}
                  />
                  <div className="button-row">
                    <button
                      className="secondary"
                      disabled={locked}
                      onClick={() => run(() => api.chrome())}
                    >
                      Открыть Chrome для HH
                    </button>
                    <button
                      className="primary"
                      disabled={locked || !links.trim()}
                      onClick={() => run(() => api.links({ text: links }))}
                    >
                      <FolderInput size={16} />
                      Импортировать
                    </button>
                  </div>
                </section>
              )}
              <div className="studio-grid">
                <section className="card composer">
                  <div className="section-title">
                    <h2>
                      <span className="step">01</span>Вакансия
                    </h2>
                    <span className="subtle">
                      {vacancy.length.toLocaleString("ru-RU")} зн.
                    </span>
                  </div>
                  <p className="card-caption">
                    Вставьте описание целиком: задачи, требования и условия.
                  </p>
                  <textarea
                    className="vacancy"
                    aria-label="Текст вакансии"
                    placeholder={
                      "Например, аналитик продукта\n\nЧем предстоит заниматься…\nЧто важно для команды…"
                    }
                    value={vacancy}
                    onChange={(e) => setVacancy(e.target.value)}
                    maxLength={200000}
                    disabled={locked}
                  />
                  <div className="composer-meta">
                    <span>
                      <ShieldCheck size={14} />
                      Одно письмо по резюме и профилю
                    </span>
                    <button disabled={locked} onClick={saveDraft}>
                      Сохранить черновик
                    </button>
                  </div>
                  <button
                    className="primary full"
                    disabled={
                      locked || !vacancy.trim() || contextDirty || prefsDirty
                    }
                    onClick={() => start()}
                  >
                    <PenLine size={17} />
                    Написать письмо
                    <ArrowUpRight size={16} />
                  </button>
                  <div className="button-row split">
                    <button
                      className="secondary"
                      disabled={locked || !vacancy.trim()}
                      onClick={async () => {
                        const value = await run(() =>
                          api.add({ text: vacancy }),
                        );
                        if (value) setVacancy("");
                      }}
                    >
                      <Plus size={16} />В очередь
                    </button>
                  </div>
                </section>
                {reader}
              </div>
              <section className="queue-bar">
                <div>
                  <span className="queue-icon">
                    <Layers size={20} />
                  </span>
                  <div>
                    <strong>
                      {waiting
                        ? `${waiting} в ожидании`
                        : "Несколько вакансий? Соберите очередь."}
                    </strong>
                    <p>
                      {ready} готовых писем · {state.items.length} записей в
                      библиотеке
                    </p>
                  </div>
                </div>
                <div className="button-row">
                  <button
                    className="text-button"
                    onClick={() => nav("library")}
                  >
                    Открыть библиотеку <ChevronRight size={15} />
                  </button>
                  <button
                    className="secondary"
                    disabled={locked || !waiting || contextDirty || prefsDirty}
                    onClick={() => run(() => api.queue())}
                  >
                    <Play size={15} />
                    Запустить очередь
                  </button>
                </div>
              </section>
            </>
          )}
          {page === "library" && (
            <>
              <div className="page-heading">
                <div>
                  <span className="eyebrow">НИЧЕГО НЕ ТЕРЯЕТСЯ</span>
                  <h1>Ваши отклики.</h1>
                  <p>Вакансии и письма — в одном месте.</p>
                </div>
                <div className="button-row library-heading-actions">
                  <button
                    className="secondary"
                    disabled={locked || !state.items.length}
                    onClick={() => setConfirmClear(true)}
                  >
                    <Trash2 size={16} />
                    Очистить библиотеку
                  </button>
                  <button
                    className="primary"
                    disabled={locked || !waiting || contextDirty || prefsDirty}
                    onClick={() => run(() => api.queue())}
                  >
                    <Play size={16} />
                    Обработать очередь · {waiting}
                  </button>
                </div>
              </div>
              <div className="library-summary">
                <span>
                  {state.items.length} вакансий · {ready} готовых писем ·{" "}
                  {waiting} ожидают
                </span>
                <button
                  className="text-button"
                  disabled={locked || !ready}
                  onClick={() => requeueReady(true)}
                >
                  <RefreshCw size={13} />
                  Перегенерировать все готовые · {ready}
                </button>
              </div>
              <div className="library-tools">
                <label className="search">
                  <Search size={17} />
                  <input
                    aria-label="Поиск вакансии"
                    placeholder="Найти вакансию…"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                  />
                </label>
                <select
                  aria-label="Статус вакансии"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                >
                  <option value="all">Все статусы</option>
                  {[
                    "ожидает",
                    "готово",
                    "оценено",
                    "низкое соответствие",
                    "не подходит",
                    "нужно уточнить",
                    "ошибка",
                    "остановлено",
                    "прервано",
                  ].map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </div>
              <div
                className="library-workspace"
                onKeyDown={(event) => {
                  if (
                    event.altKey ||
                    event.ctrlKey ||
                    event.metaKey ||
                    (event.target as HTMLElement).closest(
                      "input, textarea, select, [role=tablist], .prose",
                    )
                  )
                    return;
                  const offset =
                    event.key === "ArrowDown"
                      ? 1
                      : event.key === "ArrowUp"
                        ? -1
                        : 0;
                  if (!offset) return;
                  event.preventDefault();
                  if (!pending && filtered[selectedIndex + offset])
                    void select(filtered[selectedIndex + offset]);
                }}
              >
                <div
                  className="library-list"
                  ref={libraryList}
                  aria-label="Список вакансий"
                >
                  {filtered.length ? (
                    filtered.map((row) => (
                      <article className="library-row" key={row.id}>
                        <div className="file-icon">
                          <FileText size={21} />
                        </div>
                        <button
                          className="row-title"
                          aria-current={
                            row.id === detail?.id ? "true" : undefined
                          }
                          disabled={pending}
                          onClick={() => select(row)}
                        >
                          <strong>{row.title}</strong>
                          <span>
                            {new Date(row.created).toLocaleDateString("ru-RU")}
                            {row.percent != null
                              ? ` · балл ${row.percent}/100`
                              : ""}
                          </span>
                        </button>
                        <Badge status={row.status} />
                        <div className="row-actions">
                          <button
                            className="secondary"
                            disabled={pending}
                            onClick={() => select(row)}
                          >
                            Открыть
                          </button>
                          {[
                            "ошибка",
                            "низкое соответствие",
                            "не подходит",
                            "нужно уточнить",
                            "остановлено",
                            "прервано",
                          ].includes(row.status) && (
                            <button
                              aria-label={"Повторить " + row.title}
                              disabled={locked}
                              onClick={() =>
                                run(() => api.retry({ id: row.id }))
                              }
                            >
                              <RefreshCw size={16} />
                            </button>
                          )}
                          <button
                            aria-label={"Удалить " + row.title}
                            disabled={locked}
                            onClick={() => setConfirmRemove(row.id)}
                          >
                            <Trash2 size={16} />
                          </button>
                        </div>
                      </article>
                    ))
                  ) : (
                    <Empty
                      title="Место для ваших возможностей"
                      body="Добавьте вакансию в мастерской. Здесь останутся её исходник и результаты обработки."
                    />
                  )}
                </div>
                <div className="library-preview">
                  <div className="library-pager">
                    <span>
                      {filtered.length
                        ? `${Math.max(0, selectedIndex + 1)} из ${filtered.length}`
                        : "Нет записей"}
                    </span>
                    <button
                      className="secondary"
                      disabled={pending || selectedIndex <= 0}
                      onClick={() => select(filtered[selectedIndex - 1])}
                    >
                      <ChevronLeft size={15} />
                      Предыдущая
                    </button>
                    <button
                      className="secondary"
                      disabled={
                        pending ||
                        selectedIndex < 0 ||
                        selectedIndex >= filtered.length - 1
                      }
                      onClick={() => select(filtered[selectedIndex + 1])}
                    >
                      Следующая
                      <ChevronRight size={15} />
                    </button>
                  </div>
                  {selectedIndex >= 0 ? (
                    reader
                  ) : (
                    <Empty
                      title={
                        filtered.length
                          ? "Открываем результат…"
                          : "Нет подходящих записей"
                      }
                      body={
                        filtered.length
                          ? "Загружаем сохранённый текст."
                          : "Измените поиск или фильтр, чтобы увидеть результаты."
                      }
                    />
                  )}
                </div>
              </div>
            </>
          )}
          {page === "context" && (
            <>
              <div className="page-heading">
                <div>
                  <span className="eyebrow">ОПОРА НА ФАКТЫ</span>
                  <h1>Ваш опыт — основа.</h1>
                  <p>
                    Эти материалы попадут в локальный запрос вместе с вакансией.
                  </p>
                </div>
                <button
                  className="primary"
                  disabled={locked || !contextDirty}
                  onClick={async () => {
                    const value = await run(
                      () => api.context({ resume, interview }),
                      "Контекст сохранён",
                    );
                    if (value) setContextDirty(false);
                  }}
                >
                  <Check size={16} />
                  Сохранить контекст
                </button>
              </div>
              {state.legacy_available && !state.imported && (
                <section className="import-note">
                  <FolderInput size={24} />
                  <div>
                    <strong>Найдены файлы прежней версии</strong>
                    <p>
                      Скопируем резюме, интервью и очередь. Заполненные поля
                      контекста сохранятся, исходные файлы останутся на месте.
                    </p>
                  </div>
                  <button
                    className="secondary"
                    disabled={locked || contextDirty}
                    onClick={async () => {
                      const value = (await run(() => api.legacy())) as
                        State | undefined;
                      if (value) {
                        setResume(value.context.resume);
                        setInterview(value.context.interview);
                      }
                    }}
                  >
                    Импортировать данные
                  </button>
                </section>
              )}
              <div className="context-grid">
                <section className="card context-card">
                  <div className="section-title">
                    <h2>
                      <FileText size={19} />
                      Резюме
                    </h2>
                    <span className="subtle">
                      {resume.length.toLocaleString("ru-RU")} зн.
                    </span>
                  </div>
                  <p>Опыт, навыки, образование, проекты и достижения.</p>
                  <textarea
                    aria-label="Резюме"
                    placeholder="Добавьте текст резюме…"
                    value={resume}
                    maxLength={2000000}
                    disabled={locked}
                    onChange={(e) => {
                      setResume(e.target.value);
                      setContextDirty(true);
                    }}
                  />
                </section>
                <section className="card context-card">
                  <div className="section-title">
                    <h2>
                      <UserRound size={19} />
                      Интервью с собой
                    </h2>
                    <span className="subtle">
                      {interview.length.toLocaleString("ru-RU")} зн.
                    </span>
                  </div>
                  <p>
                    Как вам комфортно работать, чего ищете и чего избегаете.
                  </p>
                  <textarea
                    aria-label="Интервью"
                    placeholder="Расскажите о предпочтениях и карьерных целях…"
                    value={interview}
                    maxLength={2000000}
                    disabled={locked}
                    onChange={(e) => {
                      setInterview(e.target.value);
                      setContextDirty(true);
                    }}
                  />
                </section>
              </div>
              <p className="footnote">
                <ShieldCheck size={15} />
                Материалы хранятся в профиле приложения. Старые resume.txt и
                interview.txt не переписываются.
              </p>
            </>
          )}
          {page === "settings" && (
            <>
              <div className="page-heading">
                <div>
                  <span className="eyebrow">ПОД ВАШ РИТМ</span>
                  <h1>Настройте мастерскую.</h1>
                  <p>Модель письма и оформление.</p>
                </div>
                <button
                  className="primary"
                  disabled={locked || !prefsDirty}
                  onClick={async () => {
                    const value = (await run(
                      () => api.preferences({ ...prefs }),
                      "Настройки сохранены",
                    )) as State | undefined;
                    if (value) {
                      setPrefs(value.preferences);
                      setPrefsDirty(false);
                    }
                  }}
                >
                  <Check size={16} />
                  Сохранить настройки
                </button>
              </div>
              <div className="settings-grid">
                <section className="card settings-card">
                  <h2>
                    <span className="setting-icon">
                      <Layers size={20} />
                    </span>
                    Локальные модели
                  </h2>
                  <p>
                    Приложение отправляет запросы в LM Studio. Загрузите нужную
                    модель в самом LM Studio.
                  </p>
                  <label>
                    Адрес сервера
                    <input
                      aria-label="Адрес сервера"
                      value={prefs.endpoint}
                      disabled={locked}
                      onChange={(e) =>
                        prefsChange({ endpoint: e.target.value })
                      }
                    />
                  </label>
                  <div className="model-refresh">
                    <button
                      className="secondary"
                      disabled={locked || prefsDirty}
                      onClick={async () => {
                        const value = (await run(() => api.models())) as
                          State | undefined;
                        if (value) setPrefs(value.preferences);
                      }}
                    >
                      <RefreshCw size={15} />
                      Обновить модели
                    </button>
                    <span>
                      {state.models.length
                        ? `${state.models.length} доступно`
                        : "Список ещё не запрашивался"}
                    </span>
                  </div>
                  <datalist id="models">
                    {state.models.map((id) => (
                      <option value={id} key={id} />
                    ))}
                  </datalist>
                  <label>
                    Модель для письма
                    <input
                      aria-label="Модель для письма"
                      list="models"
                      placeholder="ID модели из LM Studio"
                      value={prefs.generation_model}
                      disabled={locked}
                      onChange={(e) =>
                        prefsChange({ generation_model: e.target.value })
                      }
                    />
                  </label>
                  <div className="quiet-note">
                    Список запрашивается по кнопке. Автоматической выгрузки или
                    переключения моделей нет.
                  </div>
                </section>
                <div>
                  <section className="card settings-card appearance">
                    <h2>Оформление</h2>
                    <div className="theme-options">
                      {(["light", "dark"] as const).map((theme) => (
                        <button
                          key={theme}
                          className={prefs.theme === theme ? "chosen" : ""}
                          disabled={locked}
                          onClick={() => prefsChange({ theme })}
                        >
                          <span className={"theme-preview " + theme}>
                            <i />
                            <b />
                          </span>
                          {theme === "light" ? "Светлая" : "Тёмная"}
                          {prefs.theme === theme && <Check size={15} />}
                        </button>
                      ))}
                    </div>
                  </section>
                </div>
              </div>
              {state.blocked && (
                <section className="card settings-card">
                  <h2>Восстановление состояния</h2>
                  <p>
                    Сохраним повреждённый файл отдельно и создадим пустое
                    рабочее пространство.
                  </p>
                  <button
                    className="secondary"
                    disabled={state.busy || pending}
                    onClick={() => run(() => api.recover())}
                  >
                    Сохранить копию и восстановить
                  </button>
                </section>
              )}
            </>
          )}
        </main>
        <footer>
          <span>
            <ShieldCheck size={13} />
            Ваши материалы · локальное хранение
          </span>
          <span>{state.busy ? "Обработка…" : state.message}</span>
        </footer>
      </div>
      {confirmReplace !== null && (
        <div className="modal-backdrop">
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="replace-editor-title"
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.preventDefault();
                setConfirmReplace(null);
              }
            }}
          >
            <h2 id="replace-editor-title">Заменить текст в редакторе?</h2>
            <p>
              В редакторе уже есть другой текст. Замена уберёт его из поля
              ввода. Сохранённый на диске черновик не изменится до явного
              сохранения.
            </p>
            <div className="button-row">
              <button
                className="secondary"
                autoFocus
                onClick={() => setConfirmReplace(null)}
              >
                Отмена
              </button>
              <button
                className="primary"
                disabled={locked}
                onClick={() => {
                  acceptEditorText(confirmReplace);
                  setConfirmReplace(null);
                }}
              >
                Заменить текст
              </button>
            </div>
          </section>
        </div>
      )}
      {confirmClear && (
        <div className="modal-backdrop">
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="clear-library-title"
            aria-describedby="clear-library-description"
            onKeyDown={(event) => {
              if (event.key === "Escape" && !pending) {
                event.preventDefault();
                setConfirmClear(false);
              }
            }}
          >
            <h2 id="clear-library-title">Очистить всю библиотеку?</h2>
            <p id="clear-library-description">
              Будут удалены все записи: {state.items.length}, включая ожидающие
              обработки и скрытые поиском или фильтром. Исходники вакансий,
              оценки и письма удалятся без возможности отмены. Контекст,
              настройки, черновик и экспортированные файлы сохранятся.
            </p>
            {error && <p className="inline-error">{error}</p>}
            <div className="button-row">
              <button
                className="secondary"
                autoFocus
                disabled={pending}
                onClick={() => setConfirmClear(false)}
              >
                Отмена
              </button>
              <button
                className="danger"
                disabled={locked || !state.items.length}
                onClick={async () => {
                  const cleared = await run(
                    () => api.clear_library({ confirmed: true }),
                    "Библиотека очищена",
                  );
                  if (cleared) {
                    setConfirmClear(false);
                    setQuery("");
                    setFilter("all");
                  }
                }}
              >
                Удалить все записи
              </button>
            </div>
          </section>
        </div>
      )}
      {confirmRemove && (
        <div className="modal-backdrop">
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-label="Удалить запись"
          >
            <h2>Удалить запись из библиотеки?</h2>
            <p>
              Исходник и результаты этой записи будут удалены из рабочего
              пространства. Экспортированные файлы сохранятся.
            </p>
            <div className="button-row">
              <button
                className="secondary"
                autoFocus
                onClick={() => setConfirmRemove(null)}
              >
                Отмена
              </button>
              <button
                className="danger"
                onClick={async () => {
                  await run(() => api.remove({ id: confirmRemove }));
                  setConfirmRemove(null);
                }}
              >
                Удалить запись
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
