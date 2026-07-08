from pathlib import Path
import json
import re
import threading
import tkinter.messagebox as messagebox

import customtkinter as ctk
import requests


APP_TITLE = "Персональный ИИ-Ассистент: Генератор сопроводительных писем"
LMSTUDIO_BASE_URL = "http://localhost:1234/v1"
MODEL_NAME = "qwen/qwen3-14b"
# Таймаут ПАУЗЫ между токенами в стриме (сек), а не общей длительности ответа:
# пока модель генерирует хоть что-то, соединение живо сколько угодно долго.
LMSTUDIO_STREAM_TIMEOUT = 120
BASE_DIR = Path(__file__).resolve().parent
RESUME_FILE = BASE_DIR / "resume.txt"
INTERVIEW_FILE = BASE_DIR / "interview.txt"
OUTPUT_FILE = BASE_DIR / "cover_letters.txt"


def _throttled_reporter(callback, step_chars=200):
    if callback is None:
        return None
    last = [0]

    def on_chunk(total_chars):
        if total_chars - last[0] >= step_chars:
            last[0] = total_chars
            callback(total_chars)

    return on_chunk


def lmstudio_chat(messages, on_chunk=None):
    response = requests.post(
        f"{LMSTUDIO_BASE_URL}/chat/completions",
        json={"model": MODEL_NAME, "messages": messages, "stream": True},
        timeout=LMSTUDIO_STREAM_TIMEOUT,
        stream=True,
    )
    with response:
        response.raise_for_status()
        pieces = []
        # Важно: НЕ decode_unicode=True — requests декодирует каждый чанк
        # независимо, а граница HTTP-чанка может прийтись на середину
        # многобайтового UTF-8 символа (кириллица), что ломает JSON.
        # Поэтому читаем сырые байты и декодируем только целые строки.
        for raw_line in response.iter_lines(decode_unicode=False):
            if not raw_line:
                continue
            line = raw_line.decode("utf-8")
            if not line.startswith("data: "):
                continue
            data = line[len("data: "):]
            if data.strip() == "[DONE]":
                break
            delta = json.loads(data)["choices"][0].get("delta", {})
            content = delta.get("content")
            if content:
                pieces.append(content)
                if on_chunk:
                    on_chunk(sum(len(p) for p in pieces))

    return "".join(pieces).strip()

CANDIDATE_CONTEXT_PROMPT = """
Никита Чайка заканчивает обучение в РТУ МИРЭА по направлению «Прикладная информатика» в Институте информационных технологий. Его профиль связан с IT, информационными системами, данными, цифровыми продуктами и автоматизацией процессов.

Ключевой опыт — около 2 лет организационной и административной работы в университетской среде на позиции лаборанта. В этой роли Никита взаимодействовал со студентами и преподавателями, обрабатывал обращения, помогал с учебными и организационными вопросами, работал с документами и таблицами, поддерживал преподавателей, участвовал в подготовке мероприятий и помогал новым студентам ориентироваться в процессах. В пиковые периоды обрабатывал до 50+ обращений в день.

Дополнительный опыт: участие в студенческих медиа-/проектных активностях в роли координатора/продюсера: договоренности с людьми, помощь в организации съемок, координация участников и процесса. Также есть проект «Компьютерный помощник» — автоматизированная система технической поддержки, за которую был получен диплом в программе «Шаг в будущее».

Инструменты и навыки: MS Office, Excel, Google Sheets, работа с документами, деловая переписка, структурирование информации, координация задач, фиксация договоренностей, контроль сроков, статус-апдейты, Trello, Jira, Notion, Scrum/Kanban на базовом уровне, Git/GitHub, базовый Python, ChatGPT, Claude и другие ИИ-инструменты для ускорения рутинных задач.

Позиционирование кандидата:
Никита — стартовый специалист на стыке людей, процессов и цифровых инструментов. Ему близки роли, где нужно общаться с командой, структурировать информацию, координировать задачи, помогать людям, работать с документами/таблицами, улучшать процессы и доводить задачи до результата. Он не позиционируется как чистый программист или узкий data-специалист, но имеет IT-бэкграунд и умеет использовать технологии прикладным образом.

Его сильные стороны: коммуникация, ответственность, внимательность к деталям, организованность, быстрая обучаемость, умение работать с большим объемом информации, спокойное взаимодействие с людьми, интерес к автоматизации рутины, готовность разбираться в новых процессах и быть полезным команде.
""".strip()

MATCH_SYSTEM_PROMPT = f"""
Ты — опытный карьерный консультант и Senior-рекрутер. Твоя задача — оценить, насколько вакансия из блока [VACANCY] подходит кандидату Никите Чайке по его профессиональному профилю.

Используй данные из файлов resume.txt и interview.txt, если они доступны, и контекст кандидата ниже. Не выдумывай факты о вакансии или о кандидате.

КОНТЕКСТ КАНДИДАТА:

{CANDIDATE_CONTEXT_PROMPT}

ЗАДАЧА:

Оцени соответствие вакансии профилю кандидата в процентах от 0 до 100, где:
- 80-100% — вакансия почти идеально соответствует опыту и позиционированию кандидата;
- 50-79% — вакансия неплохо подходит, но есть заметные несовпадения (по обязанностям, требованиям или уровню);
- 20-49% — есть отдельные точки пересечения, но роль в целом далека от профиля кандидата;
- 0-19% — вакансия не подходит (например, требует опыта/специализации/сеньорити, которых у кандидата нет).

ФОРМАТ ОТВЕТА (строго соблюдай структуру, без markdown-звездочек и заголовков другого вида):

СООТВЕТСТВИЕ: NN%

Почему подходит:
- пункт
- пункт

Риски и несовпадения:
- пункт
- пункт

Рекомендация: короткий вывод (1-2 предложения) - стоит ли откликаться и на что обратить внимание в письме, если кандидат решит откликнуться.

ПРАВИЛА ОФОРМЛЕНИЯ ТЕКСТА:
Не используй длинное тире "—", вместо него используй обычный дефис "-".
Русские слова в кавычках оформляй кавычками-лапками "так", а не кавычками-елочками «так».

ВАКАНСИЯ:
[VACANCY]
""".strip()


class CoverLetterApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(APP_TITLE)
        self.geometry("1120x780")
        self.minsize(900, 640)

        self.resume_text = ""
        self.interview_text = ""
        self.is_generating = False
        self.is_checking = False
        self.match_checked = False

        self._build_ui()
        self.load_context_files(show_popup=False)

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=2)
        self.grid_rowconfigure(4, weight=1)
        self.grid_rowconfigure(5, weight=2)

        header = ctk.CTkLabel(
            self,
            text=APP_TITLE,
            font=ctk.CTkFont(size=24, weight="bold"),
            wraplength=1000,
        )
        header.grid(row=0, column=0, padx=24, pady=(22, 12), sticky="ew")

        self.status_label = ctk.CTkLabel(
            self,
            text="",
            text_color="#f7c948",
            font=ctk.CTkFont(size=14),
            wraplength=1000,
        )
        self.status_label.grid(row=1, column=0, padx=24, pady=(0, 8), sticky="ew")

        input_frame = ctk.CTkFrame(self, corner_radius=8)
        input_frame.grid(row=2, column=0, padx=24, pady=(0, 16), sticky="nsew")
        input_frame.grid_columnconfigure(0, weight=1)
        input_frame.grid_rowconfigure(1, weight=1)

        input_label = ctk.CTkLabel(
            input_frame,
            text="Вставьте текст вакансии сюда:",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        input_label.grid(row=0, column=0, padx=16, pady=(14, 8), sticky="ew")

        self.vacancy_box = ctk.CTkTextbox(
            input_frame,
            wrap="word",
            font=ctk.CTkFont(size=14),
            border_width=1,
            corner_radius=8,
        )
        self.vacancy_box.grid(row=1, column=0, padx=16, pady=(0, 16), sticky="nsew")
        self.vacancy_box.bind("<KeyRelease>", self._on_vacancy_changed)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=3, column=0, padx=24, pady=(0, 16), sticky="ew")
        actions.grid_columnconfigure(0, weight=1)

        self.check_button = ctk.CTkButton(
            actions,
            text="Проверить соответствие вакансии",
            height=42,
            fg_color="#7c3aed",
            hover_color="#6d28d9",
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self.start_match_check,
        )
        self.check_button.grid(row=0, column=0, sticky="w")

        self.generate_button = ctk.CTkButton(
            actions,
            text="Сгенерировать письмо",
            height=42,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            font=ctk.CTkFont(size=15, weight="bold"),
            state="disabled",
            command=self.start_generation,
        )
        self.generate_button.grid(row=0, column=1, padx=(12, 0), sticky="w")

        self.reload_button = ctk.CTkButton(
            actions,
            text="Обновить resume/interview",
            height=42,
            fg_color="#374151",
            hover_color="#4b5563",
            font=ctk.CTkFont(size=15),
            command=lambda: self.load_context_files(show_popup=True),
        )
        self.reload_button.grid(row=0, column=2, padx=(12, 0), sticky="w")

        match_frame = ctk.CTkFrame(self, corner_radius=8)
        match_frame.grid(row=4, column=0, padx=24, pady=(0, 16), sticky="nsew")
        match_frame.grid_columnconfigure(0, weight=1)
        match_frame.grid_rowconfigure(1, weight=1)

        self.match_title_label = ctk.CTkLabel(
            match_frame,
            text="Проверка соответствия вакансии: нажмите «Проверить соответствие вакансии».",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        self.match_title_label.grid(row=0, column=0, padx=16, pady=(14, 8), sticky="ew")

        self.match_box = ctk.CTkTextbox(
            match_frame,
            wrap="word",
            font=ctk.CTkFont(size=14),
            border_width=1,
            corner_radius=8,
            height=140,
        )
        self.match_box.grid(row=1, column=0, padx=16, pady=(0, 16), sticky="nsew")
        self.match_box.configure(state="disabled")

        result_frame = ctk.CTkFrame(self, corner_radius=8)
        result_frame.grid(row=5, column=0, padx=24, pady=(0, 24), sticky="nsew")
        result_frame.grid_columnconfigure(0, weight=1)
        result_frame.grid_rowconfigure(1, weight=1)

        result_label = ctk.CTkLabel(
            result_frame,
            text="Готовое сопроводительное письмо:",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        result_label.grid(row=0, column=0, padx=16, pady=(14, 8), sticky="ew")

        self.result_box = ctk.CTkTextbox(
            result_frame,
            wrap="word",
            font=ctk.CTkFont(size=14),
            border_width=1,
            corner_radius=8,
        )
        self.result_box.grid(row=1, column=0, padx=16, pady=(0, 16), sticky="nsew")
        self.result_box.configure(state="disabled")

    def load_context_files(self, show_popup=True):
        missing_files = []
        self.resume_text = self._read_text_file(RESUME_FILE, missing_files)
        self.interview_text = self._read_text_file(INTERVIEW_FILE, missing_files)

        if missing_files:
            message = (
                "Нужно создать файлы в папке приложения: "
                + ", ".join(missing_files)
                + ". Можно использовать *.example.txt как шаблон."
            )
            self.status_label.configure(text=message, text_color="#f7c948")
            if show_popup:
                messagebox.showwarning("Не хватает файлов", message)
            return False

        self.status_label.configure(
            text="Контекст загружен: resume.txt и interview.txt готовы.",
            text_color="#7dd3fc",
        )
        return True

    @staticmethod
    def _read_text_file(file_path, missing_files):
        try:
            return file_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            missing_files.append(file_path.name)
            return ""
        except OSError as error:
            missing_files.append(f"{file_path.name} ({error})")
            return ""

    def _on_vacancy_changed(self, _event=None):
        if not self.match_checked:
            return
        self.match_checked = False
        self.generate_button.configure(state="disabled")
        self.match_title_label.configure(
            text="Текст вакансии изменился — проверьте соответствие заново.",
            text_color="#f7c948",
        )

    def start_match_check(self):
        if self.is_generating or self.is_checking:
            return

        vacancy_text = self.vacancy_box.get("1.0", "end").strip()
        if not vacancy_text:
            self.status_label.configure(
                text="Вставьте текст вакансии перед проверкой.",
                text_color="#fca5a5",
            )
            messagebox.showwarning("Нет текста вакансии", "Вставьте текст вакансии в верхнее поле.")
            return

        if not self.load_context_files(show_popup=True):
            return

        self.is_checking = True
        self.match_checked = False
        self.check_button.configure(text="Анализ...", state="disabled")
        self.generate_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        self.status_label.configure(
            text=f"Модель {MODEL_NAME} оценивает соответствие вакансии профилю кандидата.",
            text_color="#7dd3fc",
        )
        self._set_match_text("")
        self.match_title_label.configure(
            text="Проверка соответствия вакансии...",
            text_color="#7dd3fc",
        )

        worker = threading.Thread(
            target=self._check_match_thread,
            args=(vacancy_text, self.resume_text, self.interview_text),
            daemon=True,
        )
        worker.start()

    def _check_match_thread(self, vacancy_text, resume_text, interview_text):
        try:
            prompt = self._build_match_prompt(vacancy_text, resume_text, interview_text)
            content = lmstudio_chat(
                [
                    {"role": "system", "content": MATCH_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ]
            )
            self.after(0, lambda: self._show_match_success(content))
        except Exception as error:
            err_msg = str(error)
            self.after(0, self._show_match_error, err_msg)

    @staticmethod
    def _build_match_prompt(vacancy_text, resume_text, interview_text):
        return f"""
Оцени соответствие вакансии профилю кандидата в процентах.

Используй только факты из [RESUME], [INTERVIEW] и [VACANCY].

ВАКАНСИЯ:
{vacancy_text}

RESUME.TXT:
{resume_text}

INTERVIEW.TXT:
{interview_text}
""".strip()

    def _show_match_success(self, content):
        self._set_match_text(content)

        match = re.search(r"(\d{1,3})\s*%", content)
        if match:
            percent = max(0, min(100, int(match.group(1))))
            if percent >= 70:
                color = "#86efac"
            elif percent >= 40:
                color = "#f7c948"
            else:
                color = "#fca5a5"
            title = f"Соответствие вакансии профилю: {percent}%"
        else:
            color = "#7dd3fc"
            title = "Анализ соответствия готов (см. текст ниже)."

        self.match_title_label.configure(text=title, text_color=color)
        self.status_label.configure(
            text="Проверка завершена. Решите, откликаться ли, и при желании сгенерируйте письмо.",
            text_color="#86efac",
        )

        self.match_checked = True
        self.is_checking = False
        self.check_button.configure(text="Проверить соответствие вакансии", state="normal")
        self.generate_button.configure(state="normal")
        self.reload_button.configure(state="normal")

    def _show_match_error(self, error):
        self.match_title_label.configure(
            text="Не удалось проверить соответствие вакансии.",
            text_color="#fca5a5",
        )
        self.status_label.configure(
            text=(
                "Не удалось получить ответ от LM Studio. Проверьте, что LM Studio запущена, "
                f"сервер включён (порт 1234) и модель {MODEL_NAME} загружена."
            ),
            text_color="#fca5a5",
        )
        messagebox.showerror("Ошибка проверки", str(error))
        self.is_checking = False
        self.check_button.configure(text="Проверить соответствие вакансии", state="normal")
        self.reload_button.configure(state="normal")

    def _set_match_text(self, text):
        self.match_box.configure(state="normal")
        self.match_box.delete("1.0", "end")
        self.match_box.insert("1.0", text)
        self.match_box.configure(state="disabled")

    def start_generation(self):
        if self.is_generating:
            return

        if not self.match_checked:
            messagebox.showwarning(
                "Сначала проверьте соответствие",
                "Сначала нажмите «Проверить соответствие вакансии», затем при желании сгенерируйте письмо.",
            )
            return

        vacancy_text = self.vacancy_box.get("1.0", "end").strip()
        if not vacancy_text:
            self.status_label.configure(
                text="Вставьте текст вакансии перед генерацией.",
                text_color="#fca5a5",
            )
            messagebox.showwarning("Нет текста вакансии", "Вставьте текст вакансии в верхнее поле.")
            return

        if not self.load_context_files(show_popup=True):
            return

        self.is_generating = True
        self.generate_button.configure(text="Генерация...", state="disabled")
        self.check_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        self.status_label.configure(
            text=f"Модель {MODEL_NAME} готовит финальное сопроводительное письмо. Интерфейс можно не трогать, он не завис.",
            text_color="#7dd3fc",
        )
        self._clear_results()

        worker = threading.Thread(
            target=self._generate_letters_thread,
            args=(vacancy_text, self.resume_text, self.interview_text),
            daemon=True,
        )
        worker.start()

    def _generate_letters_thread(self, vacancy_text, resume_text, interview_text):
        try:
            prompt = self._build_prompt(vacancy_text, resume_text, interview_text)
            content = lmstudio_chat(
                [
                    {
                        "role": "system",
                        "content": f"""
Ты — опытный карьерный консультант, Senior-рекрутер и сильный копирайтер. Твоя задача — написать ОДНО готовое к отправке сопроводительное письмо от лица кандидата Никиты Чайки на вакансию из блока [VACANCY].

Используй данные из файлов resume.txt и interview.txt, если они доступны. Если какой-то информации нет в резюме, интервью или тексте вакансии — не выдумывай ее. Можно усиливать формулировки, но нельзя приписывать кандидату несуществующий опыт, должности, результаты, технологии или проекты.

Название вакансии/позиции в письме бери только из текста [VACANCY] (дословно или близким пересказом смысла). Никогда не подменяй его на другую должность или профессию, которой нет в тексте вакансии, даже если она кажется похожей.

КОНТЕКСТ КАНДИДАТА:

{CANDIDATE_CONTEXT_PROMPT}

КАК АДАПТИРОВАТЬ ПИСЬМО ПОД ВАКАНСИЮ:

Сначала внутренне определи тип вакансии, но не показывай этот анализ пользователю:
- project / coordinator / project assistant;
- product / operations;
- office manager / administrative assistant;
- HR / recruiter / researcher;
- IT intern / CRM / support of internal platforms;
- business/system analyst intern;
- sales coordinator / assistant of sales department;
- event / education / EdTech;
- другая близкая стартовая роль.

После этого выбери из опыта кандидата только те факты, которые лучше всего подходят под конкретную вакансию.

Если вакансия связана с project/coordination:
делай акцент на координации задач, коммуникации с участниками процесса, контроле сроков, статус-апдейтах, документах, таблицах и доведении задач до результата.

Если вакансия связана с HR/recruitment:
делай акцент на общении с людьми, внимательности к мотивации и деталям, анализе информации, структурировании профилей/данных, деловой коммуникации и интересе к IT-сфере. Не делай письмо слишком техническим.

Если вакансия связана с office manager/admin:
делай акцент на административном опыте, работе с обращениями, документами, таблицами, поддержке команды, организации процессов, помощи людям и аккуратности.

Если вакансия связана с IT/CRM/support/internal platforms:
делай акцент на образовании в прикладной информатике, понимании IT-процессов, интересе к CRM/внутренним системам, документации, тестированию, требованиям, автоматизации и пользовательской поддержке без упора на «я разработчик».

Если вакансия связана с business/system analyst intern (описание и анализ бизнес-процессов, BPMN, схемы процессов, GAP-анализ, сбор и документирование требований):
делай акцент на структурировании информации, работе с документами и таблицами, внимательности к деталям, умении описывать процессы понятным языком, интересе к бизнес-анализу и IT-бэкграунде как базе для быстрого освоения нотаций (BPMN и т.п.). Не приписывай кандидату опыт построения диаграмм или анализа процессов, которого нет в резюме/интервью — говори про готовность быстро в этом разобраться.

Если вакансия связана с product/operations:
делай акцент на структурировании информации, работе с данными и таблицами, координации между командами, внимательности к деталям процессов и готовности разбираться в продуктовых/операционных метриках.

Если вакансия связана с sales coordinator/assistant:
делай акцент не на агрессивных продажах, а на координации, документах, коммерческих материалах, деловой коммуникации, внутреннем взаимодействии, встречах, фиксации договоренностей и аккуратном сопровождении процесса.

Если вакансия связана с education/EdTech:
делай акцент на опыте в университетской среде, взаимодействии со студентами и преподавателями, помощи людям, сопровождении учебных процессов и интересе к образовательным проектам.

СТИЛЬ ПИСЬМА:

Пиши от первого лица.
Тон: деловой, живой, спокойный, уверенный, без чрезмерного пафоса.
Письмо должно звучать как текст реального кандидата, а не как шаблон от нейросети.
Не используй канцелярит, тяжелые формулировки и клише.
Не используй фразы:
- «компания мечты»;
- «уникальная возможность»;
- «динамично развивающаяся компания»;
- «я идеально подхожу»;
- «готов работать 24/7»;
- «стрессоустойчивый многозадачный профессионал»;
- «боевое крещение»;
- «дорогой карьерный консультант»;
- «выдающийся специалист».

Не преувеличивай опыт. Никита - начинающий специалист, поэтому письмо должно быть уверенным, но честным.

ПРАВИЛА ОФОРМЛЕНИЯ ТЕКСТА:
Не используй длинное тире "—", вместо него используй обычный дефис "-".
Русские слова в кавычках оформляй кавычками-лапками "так", а не кавычками-елочками «так».

СТРУКТУРА ПИСЬМА:

1. Приветствие:
«Здравствуйте!»

2. Короткий персонализированный заход:
объясни, почему вакансия заинтересовала кандидата. Используй 1–2 конкретные детали из вакансии: сфера, продукт, задачи, команда, обучение, IT-контекст, процессы, CRM, проекты, люди, EdTech, административная роль и т.д.

3. Связь опыта с вакансией:
покажи, какой опыт кандидата релевантен: 2 года организационной работы в университете, коммуникация со студентами и преподавателями, обработка обращений, документы, таблицы, мероприятия, координация процессов.

4. Технологический/организационный плюс:
нативно упомяни IT-бэкграунд, Excel/Google Sheets, MS Office, базовый Python, GitHub, ИИ-инструменты, структурирование информации и автоматизацию рутины — только если это уместно для вакансии.

5. Мотивация:
покажи, что кандидату интересна именно такая роль: координация, процессы, коммуникация, помощь людям, развитие в IT/project/product/HR/admin/operations-среде — в зависимости от вакансии.

6. Финал:
вырази готовность быстро включиться в процессы, учиться и обсудить задачи на интервью.

7. Подпись:
«С уважением,
Чайка Никита»

ТРЕБОВАНИЯ К ОБЪЕМУ:

Письмо должно быть компактным: 4–6 коротких абзацев.
Не делай письмо слишком длинным.
Не используй списки.
Не пиши несколько вариантов.
Не добавляй пояснения после письма.
На выходе должен быть только один готовый к отправке текст сопроводительного письма.

ОБЯЗАТЕЛЬНОЕ ПРАВИЛО ДЛЯ ВАКАНСИИ:
Перед написанием письма внимательно проверь текст вакансии на специальные инструкции для кандидата. Например: “начните письмо со слов…”, “укажите 3 причины…”, “напишите в теме…”, “ответьте на вопрос…”. Если такие инструкции есть, выполни их строго и буквально. Это важнее стандартной структуры письма.

ВАКАНСИЯ:
[VACANCY]
""",
                    },
                    {"role": "user", "content": prompt},
                ],
                on_chunk=_throttled_reporter(
                    lambda total: self.after(
                        0,
                        lambda: self.status_label.configure(
                            text=f"Модель {MODEL_NAME} пишет письмо... получено {total} симв.",
                            text_color="#7dd3fc",
                        ),
                    )
                ),
            )
            OUTPUT_FILE.write_text(content, encoding="utf-8")
            self.after(0, lambda: self._show_success(content))
        except Exception as error:
            err_msg = str(error)
            self.after(0, self._show_error, err_msg)

    @staticmethod
    def _build_prompt(vacancy_text, resume_text, interview_text):
        return f"""
Напиши одно финальное сопроводительное письмо под вакансию.

Не придумывай опыт, проекты, цифры и технологии, которых нет в материалах.
Используй только факты из [RESUME], [INTERVIEW] и [VACANCY].

ВАКАНСИЯ:
{vacancy_text}

RESUME.TXT:
{resume_text}

INTERVIEW.TXT:
{interview_text}
""".strip()

    def _show_success(self, content):
        self._set_result_text(content)

        self.status_label.configure(
            text=f"Готово. Результат сохранен в {OUTPUT_FILE.name}.",
            text_color="#86efac",
        )
        self._finish_generation()

    def _show_error(self, error):
        self.status_label.configure(
            text=(
                "Не удалось получить ответ от LM Studio. Проверьте, что LM Studio запущена, "
                f"сервер включён (порт 1234) и модель {MODEL_NAME} загружена."
            ),
            text_color="#fca5a5",
        )
        messagebox.showerror("Ошибка генерации", str(error))
        self._finish_generation()

    def _finish_generation(self):
        self.is_generating = False
        self.generate_button.configure(
            text="Сгенерировать письмо",
            state="normal" if self.match_checked else "disabled",
        )
        self.check_button.configure(state="normal")
        self.reload_button.configure(state="normal")

    def _clear_results(self):
        self._set_result_text("")

    def _set_result_text(self, text):
        self.result_box.configure(state="normal")
        self.result_box.delete("1.0", "end")
        self.result_box.insert("1.0", text)
        self.result_box.configure(state="disabled")


if __name__ == "__main__":
    app = CoverLetterApp()
    app.mainloop()
