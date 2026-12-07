import asyncio, json
from pathlib import Path
import pytest
from backend.service import Service, preferences
from backend.browser import vacancy_ids, check_ws
from backend import transport
import prompts

def run(coro):return asyncio.run(coro)
def configured(tmp_path):
    service=Service(tmp_path)
    service.state['preferences'].update(generation_model='test-letter',match_model='test-match',require_check=False)
    service.state['context']=dict(resume='Обезличенное резюме: SQL и учебный проект.',interview='Хочу работать с аналитикой и командой.')
    return service

def test_generation_model_hints_preserved():
    # Keep the existing generation-model preference; do not switch user settings.
    import hashlib
    hashes=json.loads((Path(__file__).parent/'prompt_fingerprints.json').read_text(encoding='utf-8'))
    value=prompts.GENERATION_MODEL_HINTS
    assert hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()==hashes['GENERATION_MODEL_HINTS']


def assessment(percent=82,decision='ПОДХОДИТ'):
    return f'РЕШЕНИЕ: {decision}\nСООТВЕТСТВИЕ: {percent}%\nИтог: подтверждённые учебные задачи и допустимые условия.'


def test_bootstrap_never_connects_or_imports(tmp_path,monkeypatch):
    legacy=tmp_path/'legacy';legacy.mkdir();(legacy/'resume.txt').write_text('private',encoding='utf-8')
    monkeypatch.setattr(transport,'available_models',lambda *_:pytest.fail('Unexpected models request'))
    service=Service(tmp_path/'profile',legacy)
    state=run(service.handle('bootstrap'))
    assert not state['context']['resume'] and not state['items'] and state['legacy_available']
    assert not service.file.exists()

def test_legacy_import_preserves_files_and_statuses(tmp_path):
    legacy=tmp_path/'old';legacy.mkdir();(legacy/'resume.txt').write_text('старое резюме',encoding='utf-8');(legacy/'interview.txt').write_text('интервью',encoding='utf-8')
    entries=[dict(vacancy='Аналитик',status='готово',match_text='80%',letter_text='Письмо',error=None),dict(vacancy='Тест',status='генерация')]
    path=legacy/'queue_state.json';path.write_text(json.dumps(entries,ensure_ascii=False),encoding='utf-8');before={p.name:p.read_bytes() for p in legacy.iterdir()}
    service=Service(tmp_path/'new',legacy);service.state['context']['resume']='новое резюме'
    run(service.handle('legacy'));assert service.state['context']['resume']=='новое резюме'
    assert [row['status'] for row in service.state['items']]==['готово','прервано']
    assert service.state['items'][0]['letter']=='Письмо'
    assert before=={p.name:p.read_bytes() for p in legacy.iterdir()}
    with pytest.raises(ValueError):run(service.handle('legacy'))

def test_malformed_legacy_not_partially_imported(tmp_path):
    legacy=tmp_path/'old';legacy.mkdir();(legacy/'resume.txt').write_text('resume',encoding='utf-8');(legacy/'queue_state.json').write_text('[{"vacancy":4}]')
    service=Service(tmp_path/'new',legacy)
    with pytest.raises(ValueError):run(service.handle('legacy'))
    assert not service.state['context']['resume'] and not service.state['items']

def test_queue_continues_after_error_threshold_and_restart(tmp_path,monkeypatch):
    service=configured(tmp_path);calls=[]
    async def chat(endpoint,messages,model,on_chunk):
        user=messages[1]['content'];calls.append((model,user))
        if 'Плохая' in user:raise ValueError('own test failure')
        result=(assessment(20 if 'Низкая' in user else 82) if model=='test-match' else 'Здравствуйте! Учебный проект и SQL.')
        on_chunk(result);return result
    monkeypatch.setattr(transport,'chat',chat)
    for name in ['Плохая','Низкая','Хорошая']:service.add(name)
    async def scenario():await service.handle('queue');await service.task
    run(scenario());assert [r['status'] for r in service.state['items']]==['ошибка','готово','готово']
    assert any(model=='test-letter' and 'Низкая' in text for model,text in calls)
    reloaded=Service(tmp_path);assert reloaded.state['items'][-1]['letter'].startswith('Здравствуйте')

def test_assessment_mode_is_rejected_without_creating_record(tmp_path):
    service=configured(tmp_path)
    with pytest.raises(ValueError,match='режим'):
        run(service.handle('start',dict(text='Вакансия',mode='match')))
    assert not service.state['items'] and not service.busy


def test_generation_uses_current_context_on_every_request(tmp_path,monkeypatch):
    service=configured(tmp_path);calls=[]
    async def chat(endpoint,messages,model,on_chunk):calls.append((model,messages[1]['content']));return 'готовое письмо'
    monkeypatch.setattr(transport,'chat',chat)
    async def scenario():
        await service.handle('start',dict(text='Аналитик'));await service.task
        await service.handle('context',dict(resume='новый опыт',interview='новые предпочтения'))
        await service.handle('start',dict(text='Аналитик'));await service.task
    run(scenario());assert [c[0] for c in calls]==['test-letter','test-letter']
    assert 'новый опыт' not in calls[0][1] and 'новый опыт' in calls[-1][1]


def test_cancel_preserves_partial_and_pending_items(tmp_path,monkeypatch):
    service=configured(tmp_path);service.state['preferences']['require_check']=False
    async def chat(endpoint,messages,model,on_chunk):on_chunk('Частичный текст');await asyncio.sleep(100)
    monkeypatch.setattr(transport,'chat',chat);service.add('Первая');service.add('Вторая')
    async def scenario():
        await service.handle('queue');await asyncio.sleep(.02);await service.handle('cancel')
        assert not service.busy
    run(scenario());rows=Service(tmp_path).state['items'];assert rows[0]['status']=='остановлено' and rows[0]['partial_letter']=='Частичный текст';assert not rows[0]['letter'];assert rows[1]['status']=='ожидает'

def test_immediate_shutdown_does_not_strand_busy_task(tmp_path,monkeypatch):
    service=configured(tmp_path)
    async def chat(*args):await asyncio.sleep(100)
    monkeypatch.setattr(transport,'chat',chat)
    async def scenario():await service.handle('start',dict(text='Тест'));await service.handle('shutdown');assert not service.busy
    run(scenario())

def test_busy_prevents_mutation_and_new_jobs_not_in_running_batch(tmp_path,monkeypatch):
    service=configured(tmp_path)
    async def chat(*args):await asyncio.sleep(100)
    monkeypatch.setattr(transport,'chat',chat)
    async def scenario():
        await service.handle('start',dict(text='Тест'))
        for method,params in [('context',dict(resume='r',interview='i')),('add',dict(text='new')),('remove',dict(id=service.state['items'][0]['id'])),('preferences',dict(threshold=0)),('clear_library',dict(confirmed=True))]:
            with pytest.raises(ValueError):await service.handle(method,params)
        await service.handle('shutdown')
    run(scenario());assert len(service.state['items'])==1

def test_corrupt_workspace_requires_recovery_and_keeps_backup(tmp_path):
    path=tmp_path/'workspace.json';path.write_text('{broken',encoding='utf-8');service=Service(tmp_path);assert service.blocked
    with pytest.raises(ValueError):run(service.handle('draft',dict(text='test')))
    assert path.read_text()=='{broken'
    run(service.handle('recover'));assert not service.blocked;assert next(tmp_path.glob('workspace.corrupt-*')).read_text()=='{broken'

def test_io_error_is_reported_and_original_state_survives(tmp_path,monkeypatch):
    import backend.service as module
    service=configured(tmp_path);service.store();before=service.file.read_bytes()
    def fail(*_):raise OSError('disk full')
    monkeypatch.setattr(module,'atomic',fail)
    with pytest.raises(OSError):run(service.handle('draft',dict(text='new')))
    assert 'disk full' in service.warning and before==service.file.read_bytes()

@pytest.mark.parametrize('patch',[dict(threshold=-1),dict(threshold=101),dict(threshold=True),dict(require_check=1),dict(theme='bad'),dict(endpoint='https://example.com/v1'),dict(endpoint='http://127.0.0.1:1234/other'),dict(endpoint='http://user@localhost:1234/v1')])
def test_settings_validation(patch):
    with pytest.raises(ValueError):preferences(patch)

@pytest.mark.parametrize('url',['https://hh.ru.evil.com/vacancy/1','https://evilhh.ru/vacancy/1','https://hh.ru@evil.com/vacancy/1','file:///vacancy/1','https://hh.ru/resume/1'])
def test_link_allowlist(url):
    with pytest.raises(ValueError):vacancy_ids(url)

def test_links_deduplicate_and_support_regions():assert vacancy_ids('https://spb.hh.ru/vacancy/12?x=1\nhttps://hh.kz/vacancy/13\nhh.ru/vacancy/12')==['12','13']

def test_browser_websocket_cannot_escape_loopback():
    with pytest.raises(ValueError):check_ws('ws://evil.com:9222/devtools/page/1')
    assert check_ws('ws://127.0.0.1:9222/devtools/page/1')

def test_draft_saved_and_retry_does_not_erase_prior_result(tmp_path):
    service=configured(tmp_path);run(service.handle('draft',dict(text='Черновик')));row=service.add('Тест');row.update(status='ошибка',partial_letter='Черновой ответ');service.store();run(service.handle('retry',dict(id=row['id'])))
    restored=Service(tmp_path);assert restored.state['draft']=='Черновик';assert restored.state['items'][0]['partial_letter']=='Черновой ответ'


def test_clear_library_preserves_other_data_and_persists(tmp_path):
    import copy
    service=configured(tmp_path)
    service.state.update(draft='Сохранённый черновик',imported=True)
    for name,status in [('Первая','готово'),('Вторая','ожидает'),('Третья','ошибка')]:
        row=service.add(name);row.update(status=status,letter='Письмо',match='80%',partial_letter='Часть')
    exported=tmp_path/'exported.txt';exported.write_text('Экспортированное письмо',encoding='utf-8')
    before=copy.deepcopy(service.state)
    service.store()
    snapshot=run(service.handle('clear_library',dict(confirmed=True)))
    assert snapshot['items']==[] and snapshot['detail'] is None and snapshot['active'] is None
    assert service.state=={**before,'items':[]}
    assert Service(tmp_path).state==service.state
    assert exported.read_text(encoding='utf-8')=='Экспортированное письмо'
    run(service.handle('clear_library',dict(confirmed=True)))
    assert service.state['items']==[]


def test_clear_library_requires_confirmation(tmp_path):
    service=configured(tmp_path);service.add('Сохранить');service.store()
    before=service.file.read_bytes()
    for params in [{},{'confirmed':False},{'confirmed':1}]:
        with pytest.raises(ValueError,match='Подтвердите'):run(service.handle('clear_library',params))
    assert service.file.read_bytes()==before and len(service.state['items'])==1


def test_clear_library_write_failure_keeps_records_and_selection(tmp_path,monkeypatch):
    import backend.service as module
    service=configured(tmp_path);row=service.add('Не терять');service.store()
    before=service.file.read_bytes()
    def fail(*_):raise OSError('disk full')
    monkeypatch.setattr(module,'atomic',fail)
    with pytest.raises(OSError):run(service.handle('clear_library',dict(confirmed=True)))
    assert service.file.read_bytes()==before
    assert service.snapshot()['detail']['id']==row['id'] and len(service.state['items'])==1


@pytest.mark.parametrize('method,params',[
    ('remove',{}),('add',{'text':'Новая вакансия'}),('draft',{'text':'Новый черновик'}),
    ('preferences',{'threshold':50}),('context',{'resume':'Новые факты','interview':'Новые предпочтения'}),
    ('retry',{}),('clear_library',{'confirmed':True}),('start',{'text':'Новый запуск'}),
])
def test_failed_mutation_never_leaks_into_next_save(tmp_path,monkeypatch,method,params):
    import copy
    import backend.service as module
    target=configured(tmp_path)
    target.state['draft']='Исходный черновик'
    row=target.add('Исходная вакансия');row.update(status='ошибка',error='Прежняя ошибка',partial_letter='Черновик письма')
    target.store();before=copy.deepcopy(target.state);file_before=target.file.read_bytes();selected=target.selected
    if method in ('remove','retry'):params={**params,'id':row['id']}
    def fail(*args):raise OSError('test disk full')
    original=module.atomic
    monkeypatch.setattr(module,'atomic',fail)
    with pytest.raises(OSError):run(target.handle(method,params))
    assert target.state==before and target.selected==selected
    assert target.file.read_bytes()==file_before and 'disk full' in target.warning
    assert not target.busy and target.task is None
    monkeypatch.setattr(module,'atomic',original)
    run(target.handle('draft',{'text':'Следующий успешный черновик'}))
    expected={**before,'draft':'Следующий успешный черновик'}
    assert target.state==expected and Service(tmp_path).state==expected


def test_failed_legacy_save_rolls_back_import_and_selection(tmp_path,monkeypatch):
    import copy
    import backend.service as module
    legacy=tmp_path/'legacy';legacy.mkdir()
    (legacy/'resume.txt').write_text('Обезличенное резюме',encoding='utf-8')
    (legacy/'queue_state.json').write_text(json.dumps([{'vacancy':'Импортируемая вакансия'}]),encoding='utf-8')
    target=Service(tmp_path/'profile',legacy);target.add('Прежняя запись');target.store()
    before=copy.deepcopy(target.state);selected=target.selected;bytes_before=target.file.read_bytes()
    original=module.atomic
    def fail(*args):raise OSError('test disk full')
    monkeypatch.setattr(module,'atomic',fail)
    with pytest.raises(OSError):run(target.handle('legacy'))
    assert target.state==before and target.selected==selected and target.file.read_bytes()==bytes_before
    monkeypatch.setattr(module,'atomic',original)
    run(target.handle('legacy'))
    assert len(target.state['items'])==2 and target.state['imported']
    assert not Service(tmp_path/'profile').blocked


def test_successful_remove_clears_selection_and_survives_restart(tmp_path):
    target=configured(tmp_path);row=target.add('Удаляемая запись');target.store()
    result=run(target.handle('remove',{'id':row['id']}))
    assert target.selected is None and result['detail'] is None and not result['items']
    assert not Service(tmp_path).state['items']


def test_manual_generation_preserves_unrelated_saved_draft(tmp_path,monkeypatch):
    target=configured(tmp_path);run(target.handle('draft',{'text':'Другой сохранённый черновик'}));calls=[]
    async def chat(endpoint,messages,model,on_chunk):calls.append(model);return 'Здравствуйте! Готов обсудить задачи.'
    monkeypatch.setattr(transport,'chat',chat)
    async def scenario():
        await target.handle('start',{'text':'Вакансия из библиотеки','override':True,'preserve_draft':True})
        await target.task
    run(scenario())
    restored=Service(tmp_path)
    assert restored.state['draft']=='Другой сохранённый черновик'
    assert restored.state['items'][0]['status']=='готово' and calls==['test-letter']


@pytest.mark.parametrize('params',[
    {'text':'Вакансия','preserve_draft':'yes'},
    {'text':'Вакансия','preserve_draft':1},
])
def test_invalid_preserve_draft_flag_is_rejected(tmp_path,params):
    target=configured(tmp_path)
    with pytest.raises(ValueError):run(target.handle('start',params))
    assert not target.state['items'] and not target.busy


@pytest.mark.parametrize('all_ready',[False,True])
def test_requeue_ready_keeps_results_identity_and_context(tmp_path,all_ready):
    import copy
    target=configured(tmp_path);target.state['draft']='Отдельный черновик'
    first=target.add('Первая');first.update(status='готово',letter='Первое письмо',match='80%',percent=80,url='https://hh.ru/vacancy/1')
    second=target.add('Вторая');second.update(status='готово',letter='Второе письмо')
    other=target.add('Третья');other.update(status='ошибка',error='Старая ошибка')
    target.selected=first['id'];target.store();before=copy.deepcopy(target.state)
    run(target.handle('retry',{'all_ready':True} if all_ready else {'id':first['id']}))
    restored=Service(tmp_path)
    expected=copy.deepcopy(before)
    for row in expected['items'][:2 if all_ready else 1]:row['status']='ожидает';row['error']=''
    assert restored.state==expected and target.selected==first['id']
    assert not target.busy and target.task is None


def test_bulk_requeue_failed_save_rolls_back_all_records(tmp_path,monkeypatch):
    import copy
    target=configured(tmp_path)
    for title in ('Первая','Вторая'):target.add(title).update(status='готово',letter='Письмо')
    target.store();before=copy.deepcopy(target.state);file_before=target.file.read_bytes()
    def fail(*args):raise OSError('test disk full')
    monkeypatch.setattr('backend.service.atomic',fail)
    with pytest.raises(OSError):run(target.handle('retry',{'all_ready':True}))
    assert target.state==before and target.file.read_bytes()==file_before


@pytest.mark.parametrize('params',[{'all_ready':1},{'all_ready':False},{'all_ready':True,'id':'one'}])
def test_invalid_bulk_requeue_is_rejected(tmp_path,params):
    target=configured(tmp_path);target.add('Первая').update(status='готово',letter='Письмо')
    with pytest.raises(ValueError):run(target.handle('retry',params))
    assert target.state['items'][0]['status']=='готово'


@pytest.mark.parametrize('all_ready',[False,True])
def test_requeue_is_rejected_during_processing(tmp_path,all_ready):
    target=configured(tmp_path);row=target.add('Первая');row.update(status='готово',letter='Письмо');target.busy=True
    with pytest.raises(ValueError):run(target.handle('retry',{'all_ready':True} if all_ready else {'id':row['id']}))
    assert row['status']=='готово'


def test_requeued_letter_uses_current_model_without_duplicate(tmp_path,monkeypatch):
    target=configured(tmp_path);row=target.add('Исходная вакансия');row.update(status='готово',letter='Старое письмо');id=row['id'];target.store();calls=[]
    async def chat(endpoint,messages,model,on_chunk):calls.append(model);return 'Новое письмо'
    monkeypatch.setattr(transport,'chat',chat)
    async def scenario():
        await target.handle('retry',{'id':id})
        await target.handle('preferences',{'generation_model':'new-letter'})
        await target.handle('queue');await target.task
    run(scenario());saved=Service(tmp_path).state['items']
    assert len(saved)==1 and saved[0]['id']==id and saved[0]['letter']=='Новое письмо'
    assert saved[0]['status']=='готово' and saved[0]['settings']['generation_model']=='new-letter' and calls==['new-letter']
