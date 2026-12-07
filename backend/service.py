"""Состояние рабочего пространства и одна управляемая операция за раз."""
import asyncio, copy, hashlib, json, os, time, uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from . import transport, browser
from prompts import GENERATION_SYSTEM_PROMPT, build_prompt, extract_match_percent, GENERATION_MODEL_HINTS, validate_letter, final_response, letter_warning

DEFAULTS=dict(endpoint='http://127.0.0.1:1234/v1',generation_model='',match_model='',require_check=False,threshold=0,theme='light')
MAX_ERROR_CHARS=200_000
ACTIVE={'проверка','генерация','проверка письма'}
STATUSES=ACTIVE|{'ожидает','готово','оценено','низкое соответствие','ошибка','остановлено','прервано','не подходит','нужно уточнить'}

def text(value,limit=200_000):
    if not isinstance(value,str) or len(value)>limit:raise ValueError(f'Ожидался текст не длиннее {limit} символов.')
    return value

def diagnostic(value):
    # Old versions could copy a complete model review into this short field.
    # Normalize only diagnostics; do not relax validation of other user data.
    if not isinstance(value,str):raise ValueError('Диагностика должна быть текстом.')
    suffix='\n[Диагностика сокращена]'
    return value if len(value)<=MAX_ERROR_CHARS else value[:MAX_ERROR_CHARS-len(suffix)]+suffix

def atomic(path,value):
    temporary=path.with_name(path.name+'.tmp')
    try:
        with temporary.open('w',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False,allow_nan=False);stream.flush();os.fsync(stream.fileno())
        temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)

def preferences(value):
    if not isinstance(value,dict) or set(value)-set(DEFAULTS):raise ValueError('Неизвестные настройки.')
    result={**DEFAULTS,**value};result['endpoint']=transport.local_endpoint(result['endpoint'])
    if type(result['threshold']) is not int or not 0<=result['threshold']<=100:raise ValueError('Порог должен быть целым числом от 0 до 100.')
    if type(result['require_check']) is not bool or result['theme'] not in ('light','dark'):raise ValueError('Некорректные настройки.')
    for key in ('generation_model','match_model'):text(result[key],500)
    result['require_check']=False;result['threshold']=0
    return result

class Service:
    def __init__(self,profile,legacy=None,send=lambda value:None):
        self.profile=Path(profile).resolve();self.profile.mkdir(parents=True,exist_ok=True);self.file=self.profile/'workspace.json';self.legacy=Path(legacy).resolve() if legacy else None;self.send=send
        self.state=dict(preferences=copy.deepcopy(DEFAULTS),context=dict(resume='',interview=''),draft='',items=[],imported=False)
        self.warning='';self.blocked=False;self.models=[];self.task=None;self.busy=False;self.operation='';self.message='Готово к работе';self.active=None;self.selected=None;self.revision=0;self.last_emit=0
        if self.file.exists():
            try:
                if self.file.stat().st_size>60_000_000:raise ValueError('Файл состояния слишком большой.')
                value=json.loads(self.file.read_text(encoding='utf-8'));value['preferences']=preferences(value['preferences'])
                text(value['draft']);text(value['context']['resume'],2_000_000);text(value['context']['interview'],2_000_000)
                if not isinstance(value['items'],list) or len(value['items'])>500:raise ValueError('Некорректная очередь.')
                ids=set()
                for item in value['items']:
                    if not isinstance(item,dict) or not isinstance(item.get('id'),str) or item['id'] in ids or item.get('status') not in STATUSES:raise ValueError('Некорректный элемент очереди.')
                    ids.add(item['id']);text(item['vacancy']);text(item['title'],150);text(item['created'],100);datetime.fromisoformat(item['created']);text(item.get('url',''),2000);item['error']=diagnostic(item.get('error',''))
                    percent=item.get('percent')
                    if percent is not None and (type(percent) is not int or not 0<=percent<=100):raise ValueError('Некорректный процент оценки.')
                    if item.get('settings') is not None:preferences(item['settings'])
                    for key in ('match','letter','partial_match','partial_letter','error','url'):item.setdefault(key,'')
                    text(item.get('letter_warning',''),2000)
                    for key in ('match','letter','partial_match','partial_letter','letter_review'):text(item.get(key,''),2_000_000)
                    if item['status'] in ACTIVE:item['status']='прервано';item['error']='Предыдущая обработка была прервана. Повторите её вручную.'
                self.state=value
            except (ValueError,KeyError,TypeError,OSError) as error:self.blocked=True;self.warning=f'Не удалось прочитать состояние. Исходный файл сохранён: {error}'

    def store(self):
        if self.blocked:raise ValueError('Сначала восстановите рабочее пространство из настроек. Повреждённый файл будет сохранён отдельно.')
        try:
            for item in self.state['items']:item['error']=diagnostic(item.get('error',''))
            if len(json.dumps(self.state,ensure_ascii=False).encode('utf-8'))>60_000_000:raise OSError('Рабочее пространство превышает 60 МБ. Экспортируйте результаты и удалите лишние записи.')
            atomic(self.file,self.state)
        except OSError as error:
            self.warning='Ошибка сохранения. Изменения доступны в текущем окне, но могут не пережить перезапуск: '+str(error);raise

    @contextmanager
    def mutation(self):
        previous=copy.deepcopy(self.state)
        selected=self.selected
        try:
            yield
            self.store()
        except Exception:
            self.state=previous
            self.selected=selected
            raise

    def idle(self):
        if self.busy:raise ValueError('Дождитесь завершения текущей операции или остановите её.')
        if self.blocked:raise ValueError('Рабочее пространство требует восстановления в настройках.')

    def snapshot(self):
        detail=next((copy.deepcopy(row) for row in self.state['items'] if row['id']==self.selected),None)
        rows=[{key:row.get(key) for key in ('id','title','status','percent','created','url','decision')} for row in self.state['items']]
        return dict(revision=self.revision,preferences=self.state['preferences'],context=self.state['context'],draft=self.state['draft'],items=rows,detail=detail,models=self.models,busy=self.busy,operation=self.operation,active=self.active,message=self.message,warning=self.warning,blocked=self.blocked,legacy_available=bool(self.legacy and any((self.legacy/name).is_file() for name in ('resume.txt','interview.txt','queue_state.json'))),imported=self.state.get('imported',False))

    def emit(self,force=True):
        if not force and time.monotonic()-self.last_emit<.15:return
        self.last_emit=time.monotonic();self.revision+=1;self.send(dict(event='snapshot',payload=self.snapshot()))

    def item(self,id):
        row=next((row for row in self.state['items'] if row['id']==id),None)
        if row is None:raise ValueError('Вакансия не найдена.')
        return row

    def add(self,vacancy,url=''):
        vacancy=text(vacancy).strip()
        if not vacancy:raise ValueError('Вставьте текст вакансии.')
        if len(self.state['items'])>=500:raise ValueError('Достигнут лимит 500 вакансий. Экспортируйте результаты и удалите ненужные записи.')
        row=dict(id=uuid.uuid4().hex,title=vacancy.splitlines()[0][:150],vacancy=vacancy,url=url,status='ожидает',match='',letter='',partial_match='',partial_letter='',percent=None,error='',created=datetime.now().isoformat(timespec='seconds'))
        self.state['items'].append(row);self.selected=row['id'];return row

    def launch(self,coroutine,operation):
        self.busy=True;self.operation=operation;self.message='Начинаем…'
        self.task=asyncio.create_task(self.run(coroutine));self.emit();return self.snapshot()

    async def run(self,coroutine):
        try:await coroutine
        except asyncio.CancelledError:
            if self.active:
                item=self.item(self.active);item['status']='остановлено';item['error']='Ответ прерван пользователем. Незавершённый текст сохранён отдельно.'
            self.message='Остановлено. Готовые результаты и частичный текст сохранены.'
        except Exception as error:
            self.message='Ошибка: '+str(error)
            if self.active:self.item(self.active).update(status='ошибка',error=str(error))
        finally:
            self.busy=False;self.active=None;self.operation=''
            try:self.store()
            except Exception as error:self.warning='Не удалось сохранить результаты: '+str(error)
            self.emit()

    async def process(self,ids,mode,override=False):
        settings=copy.deepcopy(self.state['preferences']);context=copy.deepcopy(self.state['context'])
        for id in ids:
            row=self.item(id);self.active=id
            row.update(error='',partial_match='',partial_letter='',match='',letter='',percent=None,decision=None,letter_review='',letter_warning='',assessment_version='c8036c4-profile-v1')
            row['settings']=settings;row['context_revision']=hashlib.sha256(json.dumps(context,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()
            try:
                row['status']='генерация';self.message='Генерация: '+row['title'];self.store();self.emit()
                def chunk(value):row['partial_letter']=value;self.emit(False)
                messages=[dict(role='system',content=GENERATION_SYSTEM_PROMPT),dict(role='user',content=build_prompt(row['vacancy'],context['resume'],context['interview']))]
                draft=validate_letter(final_response(await transport.chat(settings['endpoint'],messages,settings['generation_model'],chunk)))
                row['letter_warning']=letter_warning(draft)
                row['letter']=draft;row['partial_letter']='';row['status']='готово';self.store();self.emit()
            except asyncio.CancelledError:raise
            except Exception as error:
                row.update(status='ошибка',error=str(error));self.store();self.emit()
            self.active=None
        self.active=None;self.message='Обработка завершена. Результаты сохранены в библиотеке.'

    def validate_run(self,mode,override=False):
        context=self.state['context'];settings=self.state['preferences']
        if not context['resume'].strip() or not context['interview'].strip():raise ValueError('Заполните резюме и интервью в разделе «Контекст».')
        if not settings['generation_model'].strip():raise ValueError('Укажите модель письма в настройках.')

    async def import_links(self,ids):
        added=0;failures=[]
        async with httpx_client() as client:
            await browser.ready(client)
            for index,id in enumerate(ids):
                if any(row.get('url')=='https://hh.ru/vacancy/'+id for row in self.state['items']):continue
                self.message=f'Загружаем {index+1} из {len(ids)}: {id}';self.emit()
                try:self.add(await browser.fetch_vacancy(client,id),'https://hh.ru/vacancy/'+id);added+=1;self.store();self.emit()
                except asyncio.CancelledError:raise
                except Exception as error:failures.append(id+': '+str(error))
                if index<len(ids)-1:await asyncio.sleep(15)
        self.message=f'Добавлено: {added}. '+('Ошибки: '+'; '.join(failures) if failures else 'Импорт завершён.')

    async def handle(self,method,params=None):
        params=params or {}
        if not isinstance(params,dict):raise ValueError('Некорректные параметры.')
        if method=='bootstrap':return self.snapshot()
        if method=='select':self.selected=self.item(params['id'])['id'];self.emit();return self.snapshot()
        if method=='cancel':
            if self.busy and self.task:
                await asyncio.sleep(0)
                self.task.cancel()
                await self.task
            return self.snapshot()
        if method=='shutdown':
            if self.task and not self.task.done():
                await asyncio.sleep(0)
                self.task.cancel();await self.task
            return True
        if method=='recover':
            if self.busy:raise ValueError('Идёт обработка.')
            if self.blocked:
                backup=self.file.with_name('workspace.corrupt-'+uuid.uuid4().hex+'.json');self.file.rename(backup);self.blocked=False;self.warning='Исходный повреждённый файл сохранён: '+backup.name;self.store()
            self.emit();return self.snapshot()
        self.idle()
        if method in ('preferences','draft','context','add','remove','clear_library','retry'):
            with self.mutation():
                if method=='preferences':self.state['preferences']=preferences({**self.state['preferences'],**params})
                elif method=='draft':self.state['draft']=text(params['text'])
                elif method=='context':self.state['context']=dict(resume=text(params['resume'],2_000_000),interview=text(params['interview'],2_000_000))
                elif method=='add':self.add(params['text']);self.state['draft']=''
                elif method=='remove':
                    self.item(params['id']);self.state['items']=[row for row in self.state['items'] if row['id']!=params['id']]
                    if self.selected==params['id']:self.selected=None
                elif method=='clear_library':
                    if params.get('confirmed') is not True:raise ValueError('Подтвердите очистку всей библиотеки.')
                    self.state['items']=[];self.selected=None
                elif method=='retry':
                    if params.get('all_ready') is True:
                        if set(params)!={'all_ready'}:raise ValueError('Выберите одну запись или все готовые письма.')
                        rows=[row for row in self.state['items'] if row['status']=='готово']
                        if not rows:raise ValueError('Нет готовых писем для повторной обработки.')
                    else:
                        if 'all_ready' in params:raise ValueError('Некорректный выбор готовых писем.')
                        row=self.item(params['id'])
                        if row['status'] not in ('готово','ошибка','низкое соответствие','остановлено','прервано','не подходит','нужно уточнить'):raise ValueError('Повтор недоступен для этого статуса.')
                        rows=[row]
                    for row in rows:row['status']='ожидает';row['error']=''
            if method=='clear_library':self.active=None;self.message='Библиотека очищена.'
        elif method=='models':
            self.models=await transport.available_models(self.state['preferences']['endpoint'])
            for key,hints in [('generation_model',GENERATION_MODEL_HINTS)]:
                if not self.state['preferences'][key] and self.models:self.state['preferences'][key]=next((model for hint in hints for model in self.models if hint.lower() in model.lower()),self.models[0])
            self.store();self.message=f'Доступно моделей: {len(self.models)}'
        elif method in ('start','queue'):
            mode=params.get('mode','generate');override=params.get('override',False);preserve_draft=params.get('preserve_draft',False)
            if mode!='generate' or type(override) is not bool or type(preserve_draft) is not bool or method=='queue' and (override or preserve_draft):raise ValueError('Недопустимый режим.')
            self.validate_run(mode,override)
            with self.mutation():
                if method=='start':
                    row=self.add(params['text']);ids=[row['id']]
                    if not preserve_draft:self.state['draft']=''
                else:
                    ids=[row['id'] for row in self.state['items'] if row['status']=='ожидает']
                    if not ids:raise ValueError('Нет вакансий в ожидании.')
            return self.launch(self.process(ids,mode,override),method)
        elif method=='legacy':
            if not self.legacy or self.state.get('imported'):raise ValueError('Прежние данные уже импортированы или недоступны.')
            context={}
            for key,filename in [('resume','resume.txt'),('interview','interview.txt')]:
                path=self.legacy/filename
                if path.is_file():
                    if path.stat().st_size>8_000_000:raise ValueError('Файл контекста слишком большой: '+filename)
                    context[key]=text(path.read_text(encoding='utf-8-sig'),2_000_000)
            queue=self.legacy/'queue_state.json';entries=[]
            if queue.is_file():
                if queue.stat().st_size>60_000_000:raise ValueError('Прежняя очередь слишком большая.')
                entries=json.loads(queue.read_text(encoding='utf-8-sig'))
                if not isinstance(entries,list):raise ValueError('Прежняя очередь не является списком.')
                if len(entries)+len(self.state['items'])>500:raise ValueError('В прежней очереди более 500 записей. Импорт не выполнен, исходник сохранён.')
                for entry in entries:
                    if not isinstance(entry,dict):raise ValueError('Повреждена запись прежней очереди.')
                    text(entry.get('vacancy',''))
                    for field in ('match_text','letter_text'):text(entry.get(field) or '',2_000_000)
            with self.mutation():
                for key,value in context.items():
                    if not self.state['context'][key].strip():self.state['context'][key]=value
                for entry in entries:
                    if not entry.get('vacancy','').strip():continue
                    row=self.add(entry['vacancy']);status=entry.get('status','ожидает');row.update(status='прервано' if status in ACTIVE else status if status in STATUSES else 'ожидает',match=entry.get('match_text') or '',letter=entry.get('letter_text') or '',error=str(entry.get('error') or ''));row['percent']=extract_match_percent(row['match'])
                self.state['imported']=True
            self.message='Прежние данные скопированы. Исходные файлы сохранены без изменений.'
        elif method=='links':return self.launch(self.import_links(browser.vacancy_ids(params['text'])),'links')
        elif method=='chrome':
            async def launch_chrome():self.message=await browser.launch(self.profile)
            return self.launch(launch_chrome(),'chrome')
        else:raise ValueError('Неизвестная команда.')
        self.emit();return self.snapshot()

def httpx_client():
    import httpx
    return httpx.AsyncClient(timeout=10,trust_env=False)
