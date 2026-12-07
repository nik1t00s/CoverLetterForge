"""Импорт из отдельного Chrome: только собственные вкладки, без ChromeDriver."""
import asyncio, json, os, re, subprocess
from pathlib import Path
from urllib.parse import urlsplit, unquote
import httpx
from websockets.asyncio.client import connect
from prompts import HH_EXTRACT_JS, _clean_hh_page_text

ADDRESS='http://127.0.0.1:9222'

def vacancy_ids(text):
    if not isinstance(text,str) or len(text)>100_000:raise ValueError('Список ссылок слишком большой.')
    found=[]
    for token in re.split(r'\s+',text.strip()):
        token=token.strip(' ,;<>"\'')
        if not token:continue
        parsed=urlsplit(token if '://' in token else 'https://'+token)
        host=parsed.hostname or ''
        match=re.fullmatch(r'/vacancy/(\d+)/?',unquote(parsed.path))
        if parsed.scheme not in ('http','https') or parsed.username or parsed.password or not re.fullmatch(r'(?:[a-z0-9-]+\.)*hh\.(?:ru|kz|uz|by|kg|az)',host,re.I) or not match:
            raise ValueError('Каждая строка должна содержать ссылку hh.ru/vacancy/123 (также поддерживаются региональные домены HH).')
        if match[1] not in found:found.append(match[1])
    if not found:raise ValueError('Добавьте ссылки на вакансии.')
    if len(found)>100:raise ValueError('За один импорт — не более 100 ссылок.')
    return found

def check_ws(value):
    parsed=urlsplit(value)
    if parsed.scheme!='ws' or parsed.hostname not in ('127.0.0.1','localhost','::1') or parsed.port!=9222:raise ValueError('Chrome вернул внешний адрес отладки.')
    return value

async def ready(client):
    response=await client.get(ADDRESS+'/json/version');response.raise_for_status();data=response.json()
    if 'Chrome/' not in data.get('Browser',''):raise ValueError('Порт 9222 не принадлежит Chrome.')
    check_ws(data['webSocketDebuggerUrl'])

async def launch(profile):
    async with httpx.AsyncClient(timeout=2,trust_env=False) as client:
        try:await ready(client);return 'Chrome уже готов к импорту.'
        except (httpx.HTTPError,ValueError,KeyError):pass
    candidates=[Path(os.environ.get(key,''))/suffix for key,suffix in [('PROGRAMFILES','Google/Chrome/Application/chrome.exe'),('PROGRAMFILES(X86)','Google/Chrome/Application/chrome.exe'),('LOCALAPPDATA','Google/Chrome/Application/chrome.exe')]]
    executable=next((path for path in candidates if path.is_file()),None)
    if executable is None:raise ValueError('Chrome не найден в стандартных папках.')
    directory=Path(profile)/'ChromeDebugProfile';directory.mkdir(parents=True,exist_ok=True)
    subprocess.Popen([str(executable),'--remote-debugging-port=9222','--remote-debugging-address=127.0.0.1',f'--user-data-dir={directory}','--no-first-run','--no-default-browser-check'],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    for _ in range(10):
        await asyncio.sleep(1)
        try:
            async with httpx.AsyncClient(timeout=2,trust_env=False) as client:await ready(client)
            return 'Отдельный Chrome готов. Пройдите вход или проверку на HH, если потребуется.'
        except (httpx.HTTPError,ValueError,KeyError):pass
    raise ValueError('Chrome запущен, но отладочный порт ещё не отвечает. Повторите импорт позже.')

async def fetch_vacancy(client,vacancy_id):
    response=await client.put(ADDRESS+'/json/new?https://hh.ru/vacancy/'+vacancy_id);response.raise_for_status();target=response.json();keep=False
    try:
        async with connect(check_ws(target['webSocketDebuggerUrl']),proxy=None,open_timeout=5,max_size=4_000_000) as ws:
            for index in range(20):
                await asyncio.sleep(.5)
                await ws.send(json.dumps({'id':index+1,'method':'Runtime.evaluate','params':{'expression':HH_EXTRACT_JS,'returnByValue':True}}))
                async with asyncio.timeout(10):
                    while True:
                        data=json.loads(await ws.recv())
                        if data.get('id')==index+1:break
                if data.get('error'):raise ValueError('Не удалось прочитать страницу Chrome.')
                result=data.get('result',{}).get('result',{}).get('value',{})
                if result.get('blocked'):
                    keep=True;raise ValueError('Проверка HH: вкладка оставлена открытой. Пройдите проверку вручную и повторите импорт.')
                if result.get('notFound'):raise ValueError('Вакансия недоступна или находится в архиве.')
                text=_clean_hh_page_text(result.get('text',''))
                if len(text)>100 and 'document' not in result.get('type',''):return text[:200_000]
        raise ValueError('Страница не успела загрузить текст вакансии.')
    finally:
        if not keep:
            try:await asyncio.shield(client.get(ADDRESS+'/json/close/'+target['id']))
            except (httpx.HTTPError,asyncio.CancelledError):pass
