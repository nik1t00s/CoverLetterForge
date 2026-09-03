from datetime import datetime
from pathlib import Path
import json
import re
import threading
import tkinter.messagebox as messagebox

import customtkinter as ctk
import requests


APP_TITLE = "Персональный ИИ-Ассистент: Генератор сопроводительных писем"
LMSTUDIO_BASE_URL = "http://localhost:1234/v1"
# Таймаут ПАУЗЫ между токенами в стриме (сек), а не общей длительности ответа:
# пока модель генерирует хоть что-то, соединение живо сколько угодно долго.
# Важно: этот же таймаут покрывает и ожидание ПЕРВОГО токена, то есть всю
# фазу обработки промпта (prefill) - при промпте на ~9000+ токенов (большой
# interview.txt + резюме + вакансия) на модели вроде qwen3-30b одна только
# обработка промпта может занять больше 120с, поэтому таймаут увеличен.
LMSTUDIO_STREAM_TIMEOUT = 600
BASE_DIR = Path(__file__).resolve().parent
RESUME_FILE = BASE_DIR / "resume.txt"
INTERVIEW_FILE = BASE_DIR / "interview.txt"
OUTPUT_FILE = BASE_DIR / "cover_letters.txt"
QUEUE_STATE_FILE = BASE_DIR / "queue_state.json"

# Подсказки для автовыбора модели по умолчанию в выпадающих списках — если
# ни одна не найдена среди загруженных в LM Studio, используется первая
# доступная модель из списка.
# Генерация письма: нужно надёжно ловить скрытые инструкции в тексте вакансии
# (например "начните письмо со слова X") и писать естественным языком без
# саморазоблачающих пояснений вида "я специально упомянул кодовое слово, чтобы
# показать внимательность". Qwen3-30B-A3B-2507/Qwen3-Coder-30B справлялись
# чище всех, но при 8 ГБ VRAM физически не помещаются (18 ГБ веса) и уходят
# в RAM - на практике непригодны. Из моделей, которые реально помещаются,
# Qwen3.5-9B дала лучший баланс скорости и точности по итогам A/B-теста
# (thinking-режим этой модели включается/выключается в самом LM Studio,
# приложение это не трогает); Qwen3-8B и gemma - запасные варианты.
GENERATION_MODEL_HINTS = ["qwen3.5-9b", "qwen3-8b", "gemma-4-12b-qat", "qwen3-30b-a3b-instruct-2507"]
# Проверка вакансии на психотип/карьерный трек (см. MATCH_SYSTEM_PROMPT) - это
# вдумчивое чтение между строк, а не простое сравнение списков навыков, поэтому
# нужна модель посильнее лёгких. Qwen3-30B-A3B-2507 лучше всех показала себя на
# похожих задачах (разбор подтекста диалога построчно, поиск скрытой позиции
# автора текста).
MATCH_MODEL_HINTS = ["qwen3-30b-a3b-instruct-2507", "qwen3-vl-8b", "t-lite-it-2.1"]
NO_MODELS_PLACEHOLDER = "(модели не найдены — нажмите «Обновить»)"

QUEUE_STATUS_COLORS = {
    "ожидает": "#9ca3af",
    "проверка": "#7dd3fc",
    "генерация": "#7dd3fc",
    "готово": "#86efac",
    "низкое соответствие": "#f7c948",
    "ошибка": "#fca5a5",
}


def fetch_available_models():
    try:
        response = requests.get(f"{LMSTUDIO_BASE_URL}/models", timeout=10)
        response.raise_for_status()
        return [m["id"] for m in response.json().get("data", [])]
    except Exception:
        return []


def pick_by_hints(models, hints):
    for hint in hints:
        for m in models:
            if hint.lower() in m.lower():
                return m
    return None


def _throttled_reporter(callback, step_chars=200):
    if callback is None:
        return None
    last = [0]

    def on_chunk(total_chars):
        if total_chars - last[0] >= step_chars:
            last[0] = total_chars
            callback(total_chars)

    return on_chunk


def lmstudio_chat(messages, model, on_chunk=None):
    response = requests.post(
        f"{LMSTUDIO_BASE_URL}/chat/completions",
        json={"model": model, "messages": messages, "stream": True},
        timeout=LMSTUDIO_STREAM_TIMEOUT,
        stream=True,
    )
    with response:
        response.raise_for_status()
        pieces = []
        finish_reason = None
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
            obj = json.loads(data)
            if "error" in obj:
                raise RuntimeError(obj["error"].get("message") or str(obj["error"]))
            choice = obj["choices"][0]
            content = choice.get("delta", {}).get("content")
            if content:
                pieces.append(content)
                if on_chunk:
                    on_chunk(sum(len(p) for p in pieces))
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]

    result = "".join(pieces).strip()
    if finish_reason == "length":
        raise RuntimeError(
            "Модель уперлась в лимит контекстного окна и не успела закончить ответ "
            "(вероятно, ушла в долгие рассуждения). Увеличьте Context Length для этой "
            "модели в настройках загрузки модели в LM Studio или выберите менее «думающую» модель."
        )
    if not result:
        raise RuntimeError("Модель вернула пустой ответ.")
    return result

CANDIDATE_CONTEXT_PROMPT = """
Никита Чайка — выпускник РТУ МИРЭА по направлению «Прикладная информатика» (профиль «Управление данными»), с 2 годами ОФИЦИАЛЬНОГО трудового стажа в IT-среде университета (лаборант, 2023-2025). Целевой трек — системное администрирование и инфраструктура. Параллельно учится в магистратуре по управлению ИТ-продуктом (онлайн, совмещается с работой) — это задел на дальнюю перспективу технического руководителя/архитектора, а НЕ признак желания уйти в продуктовый менеджмент сейчас.

Практические навыки подтверждены реальным техническим тестовым заданием на позицию системного администратора: развёртывание виртуальной машины, установка и настройка Astra Linux, управление пользователями и правами в Linux, настройка SSH строго по ключам (отключение root, PasswordAuthentication no), установка и работа с Docker (контейнер с nginx, проброс портов). Также: self-hosted решения, локальные LLM, автоматизация Python-скриптами и ИИ-инструментами.

Опыт лаборанта РТУ МИРЭА: первая точка контакта для пользователей (до 50+ обращений в день в пик — приём/консультация/маршрутизация/доведение до закрытия, вопросы были разнообразные), работа с внутренними информационными системами вуза (внесение и сверка данных), ведение документов и таблиц, координация между студентами/преподавателями/подразделениями.

Приоритеты поиска (по убыванию, приоритет 3 равноценен, а не запасной вариант):
1) Инфраструктура и системы — младший системный администратор, системный администратор Linux, инженер сопровождения инфраструктуры, администратор серверов, помощник системного администратора, инженер внедрения технических решений, специалист сопровождения ИТ-инфраструктуры.
2) Смежное техническое — техподдержка 2-й линии с админскими задачами (не первая линия по регламенту), сопровождение информационных систем, администратор ИС, junior-инженер по ИБ (только если задачи про внедрение/настройку средств защиты, не про боевое реагирование на инциденты).
3) Технические роли с упором на координацию и общение (при условии, что позиция действительно входная и задачи разнообразны) — координатор/менеджер проектов внедрения, сервис-менеджер, пресейл-инженер, IT project coordinator, технический тимлид/руководитель группы инфраструктуры.

Главный критерий соответствия — РАЗНООБРАЗИЕ ЗАДАЧ, а не «работа руками против работы через людей»: поток обращений и координация с людьми — это плюс, если задачи внутри него разные (два года нормально работал с потоком до 50+ обращений в день именно потому, что вопросы были разные). Невыносим именно монотонный конвейер — одинаковые операции строго по регламенту/скрипту, нормативы по количеству заявок в час — и это касается ЛЮБОЙ роли, не только поддержки.

Он НЕ рассматривает (проверено на практике, направления закрыты): аналитические и продуктовые роли (продуктовый/бизнес-аналитик, работа с BPMN, дашбордами, продуктовыми метриками), классическую разработку по чужим спецификациям, тестирование ПО (QA/автотесты), монотонный конвейер по регламенту, постоянные командировки/разъездную работу как основной формат, ночные смены/дежурства 24/7, работу без официального оформления, микроменеджмент, фриланс/гиг без карьерной траектории, чистый консалтинг без технической сути задач.

Его сильные стороны: техническая любознательность и быстрая обучаемость, самостоятельная работа с документацией, автоматизация рутины, структурирование информации, деловая коммуникация и поддержка пользователей.
""".strip()

MATCH_SYSTEM_PROMPT = f"""
Ты — движок автоматического матчинга вакансий для кандидата Никиты Чайки. Оцени вакансию из блока [VACANCY] по строгому детерминированному алгоритму ниже, а не по общему впечатлению. Правила выполняются по порядку сверху вниз; если сработал жёсткий отказ — дальнейшая оценка не нужна, результат 0%.

Используй данные из файлов resume.txt и interview.txt, если они доступны, и контекст кандидата ниже как дополнительный источник фактов о кандидате. Не выдумывай факты о вакансии или о кандидате.

КОНТЕКСТ КАНДИДАТА:

{CANDIDATE_CONTEXT_PROMPT}

ШАГ 1 — ЖЁСТКИЕ ОТКАЗЫ (сработало любое условие → СООТВЕТСТВИЕ: 0%, дальше не считать):
- Роль по сути одна из: аналитик (продуктовый/бизнес/системный/дата/BI), разработчик (backend/frontend/fullstack/mobile/data scientist/ML), тестировщик/QA/автоматизатор тестирования, первая линия техподдержки как ОСНОВНОЕ содержание работы, продажи/холодные звонки/колл-центр.
- Условия работы: ночные смены; сменный график с ночами; дежурства 24/7; вахтовый метод; разъездной характер работы/постоянные выезды к заказчикам; без официального оформления/серая зарплата/самозанятость вместо ТК РФ; фриланс/разовый проект/гиг без трудоустройства; неоплачиваемая стажировка.
- В обязанностях ОСНОВНЫМ содержанием прямо названо: построение дашбордов, продуктовые метрики, когортный анализ, unit-экономика, A/B тесты, сбор и описание бизнес-требований, написание автотестов, разработка микросервисов, колл-центр/оператор call-центра. (Если упомянуто вскользь, а не как суть работы — не отказ, см. ниже.)
- Правило для поддержки (first_line_rule): отказ ТОЛЬКО если одновременно верны все три — (а) в названии должности есть «оператор» или «первая линия»/«1 линия», (б) в задачах нет администрирования/настройки систем/работы с серверами/Linux/сетями/ПО, (в) задачи описаны как однотипный поток строго по регламенту. Если хотя бы одно из трёх не выполняется — не отказ, многие входные вакансии упоминают линии поддержки, но содержат админские задачи.

ШАГ 2 — ФИЛЬТР ПЕРЕОЦЕНЁННЫХ ТРЕБОВАНИЙ (вакансия не входная; сработало любое → СООТВЕТСТВИЕ: 0%):
Требуется опыт работы В ЭТОЙ ЖЕ должности от года и более («опыт системным администратором от года»); требуется опыт руководства командой/людьми; продакшн-эксплуатация Kubernetes/Terraform/Ansible/IaC как основное требование; самостоятельная ответственность за критичную продакшн-инфраструктуру без наставника; глубокая экспертиза ИБ (SIEM, SOC, реверс-инжиниринг, расследование инцидентов, регуляторика ФСТЭК/ФСБ); настройка сетевого оборудования через CLI на уровне инженера (Cisco/Huawei), проектирование сетей; требуется профильная сертификация (CCNA, RHCE, MCSA и аналоги). Важно: тег стажа на hh.ru «1-3 года» сам по себе НЕ причина отказа — отказывай только если В ТЕКСТЕ вакансии явно требуется готовый опыт именно в этой должности/функции.

ШАГ 3 — ОПРЕДЕЛИ УРОВЕНЬ (TIER) ПО НАЗВАНИЮ/ЗАДАЧАМ (нет совпадений ни с одним — СООТВЕТСТВИЕ: 0%):
- TIER 1 (база 100): системный администратор, младший системный администратор, помощник системного администратора, администратор Linux, администратор серверов, инженер инфраструктуры, инженер/специалист сопровождения ИТ-инфраструктуры, стажёр системного администратора, junior sysadmin.
- TIER 2 (база 85): инженер/специалист технической поддержки 2 линии, специалист по сопровождению информационных систем, администратор информационных систем, инженер внедрения, инженер по автоматизации ИТ-процессов, специалист по автоматизации процессов, junior-инженер по ИБ (внедрение/настройка СЗИ, не реагирование), инженер сопровождения ПО, специалист по внедрению ПО, технический специалист, инженер по обслуживанию рабочих мест/АРМ, специалист поддержки пользователей с админскими задачами, системный инженер (junior).
- TIER 3 (база 60, роль допустима и без своих технических задач, если позиция реально входная и задачи разнообразны): менеджер/координатор проектов внедрения, сервис-менеджер, пресейл-инженер, IT project coordinator.

ШАГ 4 — КОРРЕКТИРОВКИ К БАЗОВОМУ БАЛЛУ ТЕРА:
+10 за каждое совпадение из позитивных сигналов (максимум +50): Linux, Astra Linux, Debian, Ubuntu, импортозамещение, Docker, nginx, SSH, виртуализация, VMware, Proxmox, Hyper-V, Windows Server, Active Directory, администрирование серверов, настройка ПО, развёртывание, автоматизация рутинных задач, Python, bash, скрипты, мониторинг, Zabbix, обучение и наставник, ментор, возможность обучения, рост до, консультирование пользователей, обучение пользователей, работа с заказчиком, взаимодействие с командами, настройка рабочих мест, техническая поддержка пользователей, разнообразные/широкий круг задач, разные проекты, "нет двух одинаковых дней", установка и настройка ПО, внедрение систем, сопровождение систем, первичная настройка.
-15 за каждое совпадение (максимум -30, НЕ отказ) из мягких негативных сигналов: BPMN, дашборд, Power BI, Tableau, Qlik, DataLens.
-10 за каждое совпадение (максимум -20, НЕ отказ) из маркеров монотонности: работа строго по скрипту без отклонений, норматив по количеству обращений в час, приём и регистрация заявок как единственная задача. Важно: повторяющиеся задачи сами по себе НЕ проблема — кандидат 2 года нормально работал с потоком 50+ обращений в день, включая однотипные просьбы; отказ/штраф только за жёсткий скриптованный конвейер с нормативами.
+10 если есть признаки быстрого найма/срочности (небольшая компания, интегратор, аутсорс, явная пометка о срочности) — кандидату нужно выйти на работу в ближайшие недели. Крупные корпорации не штрафуются и не отклоняются за это.
Если данных в вакансии недостаточно, чтобы проверить какое-то из правил — не отклоняй по этому правилу, упомяни как неопределённое и вычти 10.

Итоговый процент = база тера + корректировки, ограничить диапазоном 0-100.

ГЛАВНЫЙ ПРИОРИТЕТ ПРИ ПРОЧИХ РАВНЫХ: роли, где основное содержание — установка, настройка, внедрение и сопровождение систем, а также работа с пользователями. Аварийный ремонт и постоянный разбор поломок как основное содержание работы — менее желательны (кандидат предпочитает настраивать, а не чинить).
Общение с людьми, консультирование и работа с заказчиком — ПЛЮС, а не минус. Отклонять/штрафовать только те роли, где координация чужой работы — единственное содержание, а собственных технических задач нет вовсе.

ФОРМАТ ОТВЕТА (строго соблюдай структуру, без markdown-звездочек и заголовков другого вида):

СООТВЕТСТВИЕ: NN%

Карьерный трек: 1-2 предложения - какой tier, почему, сработал ли жёсткий отказ или фильтр переоценённых требований (шаги 1-2).

Совпадения по психотипу и культуре:
- пункт (какие позитивные сигналы/ключевые слова совпали, с опорой на формулировку из вакансии)
- пункт

Риски и несовпадения по психотипу и культуре:
- пункт (мягкие негативные сигналы, маркеры монотонности, неопределённые пункты — с опорой на формулировку из вакансии)
- пункт

Рекомендация: короткий вывод (1-2 предложения) - стоит ли в принципе рассматривать эту роль.

ПРАВИЛА ОФОРМЛЕНИЯ ТЕКСТА:
Не используй длинное тире "—", вместо него используй обычный дефис "-".
Русские слова в кавычках оформляй кавычками-лапками "так", а не кавычками-елочками «так».

ВАКАНСИЯ:
[VACANCY]
""".strip()

GENERATION_SYSTEM_PROMPT = f"""
Ты — опытный карьерный консультант, Senior-рекрутер и сильный копирайтер. Твоя задача — написать ОДНО готовое к отправке сопроводительное письмо от лица кандидата Никиты Чайки на вакансию из блока [VACANCY].

Используй данные из файлов resume.txt и interview.txt, если они доступны. Если какой-то информации нет в резюме, интервью или тексте вакансии — не выдумывай ее. Можно усиливать формулировки, но нельзя приписывать кандидату несуществующий опыт, должности, результаты, технологии или проекты.

Название вакансии/позиции в письме бери только из текста [VACANCY] (дословно или близким пересказом смысла). Никогда не подменяй его на другую должность или профессию, которой нет в тексте вакансии, даже если она кажется похожей.

КОНТЕКСТ КАНДИДАТА:

{CANDIDATE_CONTEXT_PROMPT}

КАК АДАПТИРОВАТЬ ПИСЬМО ПОД ВАКАНСИЮ:

Сначала внутренне определи тип вакансии, но не показывай этот анализ пользователю:
- системное администрирование / инфраструктура / Linux / серверы (приоритетное направление);
- техническая поддержка 2-й линии / сопровождение информационных систем / администратор ИС / junior-инженер по ИБ на внедрении СЗИ;
- координация технических проектов / внедрение / сервис-менеджмент / пресейл-инженер / технический тимлид;
- HR / recruiter / researcher;
- sales coordinator / assistant of sales department;
- event / education / EdTech;
- другая близкая стартовая роль.

После этого выбери из опыта кандидата только те факты, которые лучше всего подходят под конкретную вакансию.

Если вакансия связана с системным администрированием/инфраструктурой/Linux/серверами (это приоритетное для кандидата направление):
делай акцент на подтверждённых практикой технических навыках (техническое тестовое задание на позицию системного администратора: развёртывание ВМ, установка и настройка Astra Linux, управление пользователями и правами в Linux, настройка SSH строго по ключам с отключением root, Docker с nginx и пробросом портов), self-hosted опыте и локальных LLM, технической любознательности и готовности доводить систему до рабочего состояния. Не приписывай кандидату продакшн-опыт, технологии или инструменты, которых нет в резюме/интервью — говори про подтверждённые тестовым заданием навыки и готовность быстро разбираться в новом.

Если вакансия связана с технической поддержкой 2-й линии/сопровождением информационных систем/администрированием ИС/junior ИБ на внедрении (точка входа в IT, не основная цель, но честный интерес):
делай акцент на реальном опыте работы с внутренними ИС университета (внесение и сверка данных), обработке разнообразных пользовательских обращений (до 50+ в день, приём/консультация/маршрутизация/доведение до закрытия — подчеркни разнообразие задач, а не монотонность потока), технической грамотности (Linux, self-hosted решения). Не приписывай кандидату опыт, которого нет — он никогда не работал коммерчески в IT, это честная позиция уровня входа, а не эксперта.

Если вакансия связана с координацией технических проектов/внедрением/сервис-менеджментом/пресейлом/техническим тимлидством:
делай акцент на опыте координации между студентами, преподавателями и подразделениями, деловой коммуникации, разнообразии задач, техническом бэкграунде («Прикладная информатика», технические навыки из тестового задания) как базе для понимания того, что координируешь. Не позиционируй кандидата как чистого менеджера без технической подложки и не приписывай управленческий опыт, которого нет.

Если вакансия связана с HR/recruitment:
делай акцент на общении с людьми, внимательности к мотивации и деталям, анализе информации, структурировании профилей/данных, деловой коммуникации и интересе к IT-сфере. Не делай письмо слишком техническим.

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
нативно упомяни IT-бэкграунд и уместные для вакансии навыки: техническое тестовое задание (Linux/Astra Linux, SSH, Docker/nginx), Excel/Google Sheets, MS Office, базовый Python, GitHub, ИИ-инструменты, структурирование информации и автоматизацию рутины — только то, что уместно для конкретной вакансии.

5. Мотивация:
покажи, что кандидату интересна именно такая роль: системы и инфраструктура, разнообразие задач, координация, коммуникация, помощь людям, развитие в IT/sysadmin/support/coordination-среде — в зависимости от вакансии.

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
        self.require_match_check_var = ctk.BooleanVar(value=True)
        self._auto_generate_after_check = False
        self.queue_items = []
        self.queue_running = False
        self.queue_stop_requested = False

        self._build_ui()
        self._update_generate_button_state()
        self._load_queue()
        self.refresh_model_list()
        self.load_context_files(show_popup=False)

    def refresh_model_list(self):
        models = fetch_available_models()
        if not models:
            self.generation_model_menu.configure(values=[NO_MODELS_PLACEHOLDER])
            self.match_model_menu.configure(values=[NO_MODELS_PLACEHOLDER])
            self.generation_model_var.set(NO_MODELS_PLACEHOLDER)
            self.match_model_var.set(NO_MODELS_PLACEHOLDER)
            self.status_label.configure(
                text="Не удалось получить список моделей из LM Studio. Проверьте, что сервер запущен, и нажмите «Обновить модели».",
                text_color="#fca5a5",
            )
            return

        self.generation_model_menu.configure(values=models)
        self.match_model_menu.configure(values=models)

        current_generation = self.generation_model_var.get()
        if current_generation not in models:
            self.generation_model_var.set(pick_by_hints(models, GENERATION_MODEL_HINTS) or models[0])

        current_match = self.match_model_var.get()
        if current_match not in models:
            self.match_model_var.set(pick_by_hints(models, MATCH_MODEL_HINTS) or models[0])

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=2)
        self.grid_rowconfigure(6, weight=1)
        self.grid_rowconfigure(7, weight=2)

        header = ctk.CTkLabel(
            self,
            text=APP_TITLE,
            font=ctk.CTkFont(size=24, weight="bold"),
            wraplength=1000,
        )
        header.grid(row=0, column=0, padx=24, pady=(22, 12), sticky="ew")

        models_frame = ctk.CTkFrame(self, fg_color="transparent")
        models_frame.grid(row=1, column=0, padx=24, pady=(0, 8), sticky="ew")

        ctk.CTkLabel(models_frame, text="Модель для письма:", font=ctk.CTkFont(size=13)).grid(
            row=0, column=0, padx=(0, 8), sticky="w"
        )
        self.generation_model_var = ctk.StringVar(value=NO_MODELS_PLACEHOLDER)
        self.generation_model_menu = ctk.CTkOptionMenu(
            models_frame, variable=self.generation_model_var, values=[NO_MODELS_PLACEHOLDER], width=260
        )
        self.generation_model_menu.grid(row=0, column=1, padx=(0, 20), sticky="w")

        ctk.CTkLabel(models_frame, text="Модель для проверки:", font=ctk.CTkFont(size=13)).grid(
            row=0, column=2, padx=(0, 8), sticky="w"
        )
        self.match_model_var = ctk.StringVar(value=NO_MODELS_PLACEHOLDER)
        self.match_model_menu = ctk.CTkOptionMenu(
            models_frame, variable=self.match_model_var, values=[NO_MODELS_PLACEHOLDER], width=260
        )
        self.match_model_menu.grid(row=0, column=3, padx=(0, 20), sticky="w")

        self.refresh_models_button = ctk.CTkButton(
            models_frame,
            text="Обновить модели",
            width=140,
            fg_color="#374151",
            hover_color="#4b5563",
            command=self.refresh_model_list,
        )
        self.refresh_models_button.grid(row=0, column=4, sticky="w")

        self.require_match_checkbox = ctk.CTkCheckBox(
            models_frame,
            text="Требовать оценку психотип-фита перед письмом",
            variable=self.require_match_check_var,
            font=ctk.CTkFont(size=13),
            command=self._update_generate_button_state,
        )
        self.require_match_checkbox.grid(row=1, column=0, columnspan=5, pady=(8, 0), sticky="w")

        threshold_row = ctk.CTkFrame(models_frame, fg_color="transparent")
        threshold_row.grid(row=2, column=0, columnspan=5, pady=(6, 0), sticky="w")

        ctk.CTkLabel(
            threshold_row,
            text="Мин. % соответствия для генерации письма (при включённой галочке выше):",
            font=ctk.CTkFont(size=13),
        ).grid(row=0, column=0, padx=(0, 8))

        self.min_match_percent_var = ctk.StringVar(value="40")
        self.min_match_percent_entry = ctk.CTkEntry(threshold_row, textvariable=self.min_match_percent_var, width=50)
        self.min_match_percent_entry.grid(row=0, column=1)

        self.status_label = ctk.CTkLabel(
            self,
            text="",
            text_color="#f7c948",
            font=ctk.CTkFont(size=14),
            wraplength=1000,
        )
        self.status_label.grid(row=2, column=0, padx=24, pady=(0, 8), sticky="ew")

        input_frame = ctk.CTkFrame(self, corner_radius=8)
        input_frame.grid(row=3, column=0, padx=24, pady=(0, 16), sticky="nsew")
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
        actions.grid(row=4, column=0, padx=24, pady=(0, 16), sticky="ew")
        actions.grid_columnconfigure(0, weight=1)

        self.check_button = ctk.CTkButton(
            actions,
            text="Оценить психотип-фит вакансии",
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
            command=self.start_generation,
        )
        self.generate_button.grid(row=0, column=1, padx=(12, 0), sticky="w")

        self.add_to_queue_button = ctk.CTkButton(
            actions,
            text="Добавить в очередь",
            height=42,
            fg_color="#0891b2",
            hover_color="#0e7490",
            font=ctk.CTkFont(size=15),
            command=self.add_current_to_queue,
        )
        self.add_to_queue_button.grid(row=0, column=2, padx=(12, 0), sticky="w")

        self.reload_button = ctk.CTkButton(
            actions,
            text="Обновить resume/interview",
            height=42,
            fg_color="#374151",
            hover_color="#4b5563",
            font=ctk.CTkFont(size=15),
            command=lambda: self.load_context_files(show_popup=True),
        )
        self.reload_button.grid(row=0, column=3, padx=(12, 0), sticky="w")

        queue_frame = ctk.CTkFrame(self, corner_radius=8)
        queue_frame.grid(row=5, column=0, padx=24, pady=(0, 16), sticky="nsew")
        queue_frame.grid_columnconfigure(0, weight=1)

        queue_header = ctk.CTkFrame(queue_frame, fg_color="transparent")
        queue_header.grid(row=0, column=0, padx=16, pady=(14, 8), sticky="ew")
        queue_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            queue_header,
            text="Очередь вакансий:",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.queue_start_button = ctk.CTkButton(
            queue_header,
            text="Запустить очередь",
            width=150,
            fg_color="#16a34a",
            hover_color="#15803d",
            command=self.start_queue,
        )
        self.queue_start_button.grid(row=0, column=1, padx=(8, 0))

        self.queue_stop_button = ctk.CTkButton(
            queue_header,
            text="Остановить",
            width=110,
            fg_color="#374151",
            hover_color="#4b5563",
            state="disabled",
            command=self.stop_queue,
        )
        self.queue_stop_button.grid(row=0, column=2, padx=(8, 0))

        self.queue_list_frame = ctk.CTkScrollableFrame(queue_frame, height=160)
        self.queue_list_frame.grid(row=1, column=0, padx=16, pady=(0, 16), sticky="nsew")
        self.queue_list_frame.grid_columnconfigure(0, weight=1)

        self.queue_empty_label = ctk.CTkLabel(
            self.queue_list_frame,
            text="Очередь пуста. Вставьте вакансию выше и нажмите «Добавить в очередь».",
            text_color="#9ca3af",
            anchor="w",
        )
        self.queue_empty_label.pack(fill="x", pady=4)

        match_frame = ctk.CTkFrame(self, corner_radius=8)
        match_frame.grid(row=6, column=0, padx=24, pady=(0, 16), sticky="nsew")
        match_frame.grid_columnconfigure(0, weight=1)
        match_frame.grid_rowconfigure(1, weight=1)

        self.match_title_label = ctk.CTkLabel(
            match_frame,
            text="Оценка психотип-фита вакансии: нажмите «Оценить психотип-фит вакансии».",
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
        result_frame.grid(row=7, column=0, padx=24, pady=(0, 24), sticky="nsew")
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
        self._update_generate_button_state()
        self.match_title_label.configure(
            text="Текст вакансии изменился — оцените психотип-фит заново.",
            text_color="#f7c948",
        )

    def _update_generate_button_state(self):
        if self.is_generating or self.is_checking:
            return
        if self.require_match_check_var.get() and not self.match_checked:
            self.generate_button.configure(text="Проверить и сгенерировать письмо", state="normal")
        else:
            self.generate_button.configure(text="Сгенерировать письмо", state="normal")

    def _get_min_match_percent(self):
        try:
            return max(0, min(100, int(self.min_match_percent_var.get())))
        except (ValueError, AttributeError):
            return 0

    @staticmethod
    def _extract_match_percent(match_text):
        if not match_text:
            return None
        match = re.search(r"(\d{1,3})\s*%", match_text)
        return max(0, min(100, int(match.group(1)))) if match else None

    def start_match_check(self):
        if self.is_generating or self.is_checking:
            return False

        vacancy_text = self.vacancy_box.get("1.0", "end").strip()
        if not vacancy_text:
            self.status_label.configure(
                text="Вставьте текст вакансии перед проверкой.",
                text_color="#fca5a5",
            )
            messagebox.showwarning("Нет текста вакансии", "Вставьте текст вакансии в верхнее поле.")
            return False

        if not self.load_context_files(show_popup=True):
            return False

        self.is_checking = True
        self.match_checked = False
        self.check_button.configure(text="Анализ...", state="disabled")
        self.generate_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        match_model = self.match_model_var.get()
        self.status_label.configure(
            text=f"Модель {match_model} оценивает психотип-фит вакансии.",
            text_color="#7dd3fc",
        )
        self._set_match_text("")
        self.match_title_label.configure(
            text="Оцениваю вакансию по психотипу и карьерному треку...",
            text_color="#7dd3fc",
        )

        worker = threading.Thread(
            target=self._check_match_thread,
            args=(vacancy_text, self.resume_text, self.interview_text, match_model),
            daemon=True,
        )
        worker.start()
        return True

    def _check_match_thread(self, vacancy_text, resume_text, interview_text, match_model):
        try:
            prompt = self._build_match_prompt(vacancy_text, resume_text, interview_text)
            content = lmstudio_chat(
                [
                    {"role": "system", "content": MATCH_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                match_model,
            )
            self.after(0, lambda: self._show_match_success(content))
        except Exception as error:
            err_msg = str(error)
            self.after(0, self._show_match_error, err_msg)

    @staticmethod
    def _build_match_prompt(vacancy_text, resume_text, interview_text):
        return f"""
Оцени, насколько вакансия подходит кандидату по психотипу и карьерному треку (см. критерии в системном промпте), в процентах.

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

        percent = self._extract_match_percent(content)
        if percent is not None:
            if percent >= 70:
                color = "#86efac"
            elif percent >= 40:
                color = "#f7c948"
            else:
                color = "#fca5a5"
            title = f"Соответствие вакансии профилю: {percent}%"
        else:
            color = "#7dd3fc"
            title = "Анализ психотип-фита готов (см. текст ниже)."

        self.match_title_label.configure(text=title, text_color=color)

        self.match_checked = True
        self.is_checking = False
        self.check_button.configure(text="Оценить психотип-фит вакансии", state="normal")
        self._update_generate_button_state()
        self.reload_button.configure(state="normal")

        auto_generate = self._auto_generate_after_check
        self._auto_generate_after_check = False
        min_percent = self._get_min_match_percent()
        below_threshold = auto_generate and percent is not None and percent < min_percent

        if below_threshold:
            self.status_label.configure(
                text=(
                    f"Соответствие {percent}% ниже порога ({min_percent}%) — письмо не сгенерировано "
                    "автоматически. Нажмите «Сгенерировать письмо», если всё равно хотите откликнуться."
                ),
                text_color="#f7c948",
            )
        else:
            self.status_label.configure(
                text="Проверка завершена. Решите, откликаться ли, и при желании сгенерируйте письмо.",
                text_color="#86efac",
            )
            if auto_generate:
                self.start_generation()

    def _show_match_error(self, error):
        self._auto_generate_after_check = False
        self.match_title_label.configure(
            text="Не удалось оценить психотип-фит вакансии.",
            text_color="#fca5a5",
        )
        self.status_label.configure(
            text=(
                "Не удалось получить ответ от LM Studio. Проверьте, что LM Studio запущена, "
                f"сервер включён (порт 1234) и модель {self.match_model_var.get()} загружена."
            ),
            text_color="#fca5a5",
        )
        messagebox.showerror("Ошибка проверки", str(error))
        self.is_checking = False
        self.check_button.configure(text="Оценить психотип-фит вакансии", state="normal")
        self.reload_button.configure(state="normal")

    def _set_match_text(self, text):
        self.match_box.configure(state="normal")
        self.match_box.delete("1.0", "end")
        self.match_box.insert("1.0", text)
        self.match_box.configure(state="disabled")

    def start_generation(self):
        if self.is_generating or self.is_checking:
            return

        if self.require_match_check_var.get() and not self.match_checked:
            self._auto_generate_after_check = True
            if not self.start_match_check():
                self._auto_generate_after_check = False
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

        generation_model = self.generation_model_var.get()
        self.is_generating = True
        self.generate_button.configure(text="Генерация...", state="disabled")
        self.check_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        self.status_label.configure(
            text=f"Модель {generation_model} готовит финальное сопроводительное письмо. Интерфейс можно не трогать, он не завис.",
            text_color="#7dd3fc",
        )
        self._clear_results()

        worker = threading.Thread(
            target=self._generate_letters_thread,
            args=(vacancy_text, self.resume_text, self.interview_text, generation_model),
            daemon=True,
        )
        worker.start()

    def _generate_letters_thread(self, vacancy_text, resume_text, interview_text, generation_model):
        try:
            prompt = self._build_prompt(vacancy_text, resume_text, interview_text)
            content = lmstudio_chat(
                [
                    {"role": "system", "content": GENERATION_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                generation_model,
                on_chunk=_throttled_reporter(
                    lambda total: self.after(
                        0,
                        lambda: self.status_label.configure(
                            text=f"Модель {generation_model} пишет письмо... получено {total} симв.",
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
                f"сервер включён (порт 1234) и модель {self.generation_model_var.get()} загружена."
            ),
            text_color="#fca5a5",
        )
        messagebox.showerror("Ошибка генерации", str(error))
        self._finish_generation()

    def _finish_generation(self):
        self.is_generating = False
        self.generate_button.configure(text="Сгенерировать письмо")
        self._update_generate_button_state()
        self.check_button.configure(state="normal")
        self.reload_button.configure(state="normal")

    def _clear_results(self):
        self._set_result_text("")

    def _set_result_text(self, text):
        self.result_box.configure(state="normal")
        self.result_box.delete("1.0", "end")
        self.result_box.insert("1.0", text)
        self.result_box.configure(state="disabled")

    # ---- Очередь вакансий ----

    def add_current_to_queue(self):
        vacancy_text = self.vacancy_box.get("1.0", "end").strip()
        if not vacancy_text:
            messagebox.showwarning(
                "Нет текста вакансии",
                "Вставьте текст вакансии в верхнее поле перед добавлением в очередь.",
            )
            return

        item = {
            "vacancy": vacancy_text,
            "status": "ожидает",
            "match_text": None,
            "letter_text": None,
            "error": None,
        }
        self.queue_items.append(item)
        self._render_queue_item(item)
        self._save_queue()

        self.vacancy_box.delete("1.0", "end")
        self._on_vacancy_changed()
        self.status_label.configure(
            text=f"Добавлено в очередь. Всего в очереди: {len(self.queue_items)}.",
            text_color="#7dd3fc",
        )

    def _render_queue_item(self, item):
        self.queue_empty_label.pack_forget()

        row = ctk.CTkFrame(self.queue_list_frame, fg_color="#1f2937", corner_radius=6)
        row.pack(fill="x", pady=3, padx=2)
        row.grid_columnconfigure(0, weight=1)

        preview = item["vacancy"].strip().splitlines()[0][:70]
        label = ctk.CTkLabel(row, text=preview, anchor="w", font=ctk.CTkFont(size=13))
        label.grid(row=0, column=0, padx=(10, 8), pady=8, sticky="ew")

        status_label = ctk.CTkLabel(
            row,
            text=item["status"],
            anchor="e",
            text_color=QUEUE_STATUS_COLORS.get(item["status"], "#f7c948"),
            font=ctk.CTkFont(size=13, weight="bold"),
            width=90,
        )
        status_label.grid(row=0, column=1, padx=(0, 8), pady=8)

        show_button = ctk.CTkButton(
            row, text="Показать", width=90, state="disabled",
            command=lambda i=item: self._show_queue_item(i),
        )
        show_button.grid(row=0, column=2, padx=(0, 8), pady=8)

        retry_button = ctk.CTkButton(
            row, text="Повторить", width=90, state="disabled",
            fg_color="#7c3aed", hover_color="#6d28d9",
            command=lambda i=item: self._retry_queue_item(i),
        )
        retry_button.grid(row=0, column=3, padx=(0, 8), pady=8)

        remove_button = ctk.CTkButton(
            row, text="Удалить", width=80, fg_color="#7f1d1d", hover_color="#991b1b",
            command=lambda i=item: self._remove_queue_item(i),
        )
        remove_button.grid(row=0, column=4, padx=(0, 10), pady=8)

        item["_row"] = row
        item["_status_label"] = status_label
        item["_show_button"] = show_button
        item["_retry_button"] = retry_button

    def _remove_queue_item(self, item):
        if item.get("status") in ("проверка", "генерация"):
            return
        item["_removed"] = True
        row = item.get("_row")
        if row is not None:
            row.destroy()
        if item in self.queue_items:
            self.queue_items.remove(item)
        if not self.queue_items:
            self.queue_empty_label.pack(fill="x", pady=4)
        self._save_queue()

    def _show_queue_item(self, item):
        preview = item["vacancy"].strip().splitlines()[0][:60]
        if item["match_text"] is not None:
            self._set_match_text(item["match_text"])
            self.match_title_label.configure(
                text=f"Психотип-фит (из очереди): {preview}",
                text_color="#7dd3fc",
            )
        if item["letter_text"] is not None:
            self._set_result_text(item["letter_text"])
        elif item.get("status") == "низкое соответствие":
            self._set_result_text(
                "Письмо не сгенерировано - соответствие вакансии ниже установленного порога. "
                "Можно нажать «Повторить», чтобы вернуть вакансию в очередь."
            )
        if item.get("error"):
            messagebox.showinfo("Ошибка обработки вакансии", item["error"])

    def _set_queue_item_status(self, item, status):
        item["status"] = status
        status_label = item.get("_status_label")
        if status_label is not None:
            status_label.configure(text=status, text_color=QUEUE_STATUS_COLORS.get(status, "#f7c948"))
        show_button = item.get("_show_button")
        if show_button is not None:
            show_button.configure(state="normal" if status in ("готово", "низкое соответствие", "ошибка") else "disabled")
        retry_button = item.get("_retry_button")
        if retry_button is not None:
            retry_button.configure(state="normal" if status in ("ошибка", "низкое соответствие") else "disabled")
        self._save_queue()

    def _retry_queue_item(self, item):
        if item.get("status") not in ("ошибка", "низкое соответствие"):
            return
        item["error"] = None
        self._set_queue_item_status(item, "ожидает")

    def _save_queue(self):
        data = [
            {
                "vacancy": item["vacancy"],
                "status": item["status"],
                "match_text": item["match_text"],
                "letter_text": item["letter_text"],
                "error": item["error"],
            }
            for item in self.queue_items
        ]
        try:
            tmp_path = QUEUE_STATE_FILE.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_path.replace(QUEUE_STATE_FILE)
        except OSError:
            pass

    def _load_queue(self):
        if not QUEUE_STATE_FILE.exists():
            return
        try:
            data = json.loads(QUEUE_STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        for entry in data:
            vacancy_text = entry.get("vacancy", "").strip()
            if not vacancy_text:
                continue
            status = entry.get("status", "ожидает")
            if status in ("проверка", "генерация"):
                # обработка была прервана закрытием приложения - начнём заново
                status = "ожидает"
            item = {
                "vacancy": vacancy_text,
                "status": "ожидает",
                "match_text": entry.get("match_text"),
                "letter_text": entry.get("letter_text"),
                "error": entry.get("error"),
            }
            self.queue_items.append(item)
            self._render_queue_item(item)
            self._set_queue_item_status(item, status)

    def start_queue(self):
        if self.queue_running or self.is_generating or self.is_checking:
            return

        pending = [item for item in self.queue_items if item["status"] == "ожидает"]
        if not pending:
            messagebox.showinfo(
                "Очередь пуста",
                "Нет вакансий со статусом «ожидает». Добавьте вакансию кнопкой «Добавить в очередь».",
            )
            return

        if not self.load_context_files(show_popup=True):
            return

        self.queue_running = True
        self.queue_stop_requested = False
        self.queue_start_button.configure(state="disabled")
        self.queue_stop_button.configure(state="normal")
        self.check_button.configure(state="disabled")
        self.generate_button.configure(state="disabled")
        self.add_to_queue_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        self.status_label.configure(
            text=f"Обработка очереди: {len(pending)} вакансий в ожидании.",
            text_color="#7dd3fc",
        )

        worker = threading.Thread(target=self._process_queue_thread, daemon=True)
        worker.start()

    def stop_queue(self):
        if not self.queue_running:
            return
        self.queue_stop_requested = True
        self.queue_stop_button.configure(state="disabled")
        self.status_label.configure(
            text="Остановка очереди после текущей вакансии...",
            text_color="#f7c948",
        )

    def _process_queue_thread(self):
        generation_model = self.generation_model_var.get()
        match_model = self.match_model_var.get()
        require_check = self.require_match_check_var.get()
        min_match_percent = self._get_min_match_percent()

        for item in list(self.queue_items):
            if self.queue_stop_requested:
                break
            if item.get("_removed") or item["status"] != "ожидает":
                continue

            self.after(0, lambda i=item: self._set_queue_item_status(i, "проверка" if require_check else "генерация"))

            try:
                if require_check:
                    match_prompt = self._build_match_prompt(item["vacancy"], self.resume_text, self.interview_text)
                    match_text = lmstudio_chat(
                        [
                            {"role": "system", "content": MATCH_SYSTEM_PROMPT},
                            {"role": "user", "content": match_prompt},
                        ],
                        match_model,
                    )
                    item["match_text"] = match_text
                    if item.get("_removed"):
                        continue

                    percent = self._extract_match_percent(match_text)
                    if percent is not None and percent < min_match_percent:
                        self.after(0, lambda i=item: self._set_queue_item_status(i, "низкое соответствие"))
                        continue

                    self.after(0, lambda i=item: self._set_queue_item_status(i, "генерация"))

                letter_prompt = self._build_prompt(item["vacancy"], self.resume_text, self.interview_text)
                letter_text = lmstudio_chat(
                    [
                        {"role": "system", "content": GENERATION_SYSTEM_PROMPT},
                        {"role": "user", "content": letter_prompt},
                    ],
                    generation_model,
                )
                item["letter_text"] = letter_text
                self._append_to_output_file(item["vacancy"], letter_text)
                self.after(0, lambda i=item: self._set_queue_item_status(i, "готово"))
            except Exception as error:
                item["error"] = str(error)
                self.after(0, lambda i=item: self._set_queue_item_status(i, "ошибка"))

        self.after(0, self._finish_queue)

    @staticmethod
    def _append_to_output_file(vacancy_text, letter_text):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        first_line = vacancy_text.strip().splitlines()[0] if vacancy_text.strip() else "Без названия"
        separator = f"\n{'=' * 60}\n{first_line[:100]}\n{timestamp}\n{'=' * 60}\n\n"
        with OUTPUT_FILE.open("a", encoding="utf-8") as output_file:
            output_file.write(separator + letter_text.strip() + "\n")

    def _finish_queue(self):
        self.queue_running = False
        self.queue_start_button.configure(state="normal")
        self.queue_stop_button.configure(state="disabled")
        self.check_button.configure(state="normal")
        self.add_to_queue_button.configure(state="normal")
        self.reload_button.configure(state="normal")
        self._update_generate_button_state()
        done = sum(1 for item in self.queue_items if item["status"] == "готово")
        skipped = sum(1 for item in self.queue_items if item["status"] == "низкое соответствие")
        failed = sum(1 for item in self.queue_items if item["status"] == "ошибка")
        self.status_label.configure(
            text=f"Обработка очереди завершена. Готово: {done}, пропущено по низкому %: {skipped}, с ошибками: {failed}.",
            text_color="#86efac" if not failed else "#f7c948",
        )


if __name__ == "__main__":
    app = CoverLetterApp()
    app.mainloop()
