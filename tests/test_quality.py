import asyncio
import json
import pytest
import prompts
from backend.service import Service


def answer(decision='ПОДХОДИТ', score=84):
    return f'РЕШЕНИЕ: {decision}\nСООТВЕТСТВИЕ: {score}%\nИтог: задачи и условия соответствуют профилю.'


def service(tmp_path):
    result = Service(tmp_path)
    result.state['preferences'].update(generation_model='letter', match_model='match',require_check=False)
    result.state['context'] = {'resume': 'Учебный SQL, без коммерческого стажа.', 'interview': 'Профессия открыта; junior QA допустим. Минимум 40 000 net.'}
    return result


def test_letter_materials_use_current_profile():
    result=prompts.build_prompt('Вакансия','Алексей Примеров','Допустима QA; нет коммерческого стажа.')
    assert 'ВАКАНСИЯ:\nВакансия' in result
    assert 'RESUME.TXT:\nАлексей Примеров' in result
    assert 'INTERVIEW.TXT:\nДопустима QA; нет коммерческого стажа.' in result


@pytest.mark.parametrize('value,expected',[
    ('СООТВЕТСТВИЕ: 84%',84),('Результат 20 %',20),('Нет процента',None),
    ('',None),('101%',100),('Первое 15%, затем 80%',15),
])
def test_original_percent_extraction(value,expected):
    assert prompts.extract_match_percent(value)==expected


@pytest.mark.parametrize('mode,require_check,override,expected',[
    ('generate',True,False,['letter']),
    ('generate',False,False,['letter']),
    ('generate',True,True,['letter']),
])
def test_generation_has_no_review_request(tmp_path,monkeypatch,mode,require_check,override,expected):
    target=service(tmp_path);target.state['preferences']['require_check']=require_check;calls=[]
    async def chat(endpoint,messages,model,on_chunk):
        calls.append(model)
        assert len(calls)<=len(expected), 'Unexpected additional model call'
        return answer('РЕЗЕРВ',60) if model=='match' else 'Здравствуйте! Есть учебный опыт SQL.'
    monkeypatch.setattr('backend.transport.chat',chat)
    async def scenario():
        await target.handle('start',{'text':'Сопровождение учебной ИС','mode':mode,'override':override})
        await target.task
    asyncio.run(scenario())
    row=Service(tmp_path).state['items'][0]
    assert calls==expected
    assert row['status']=='готово'
    if mode!='match':assert row['letter'] and not row['partial_letter'] and not row.get('letter_review')


@pytest.mark.parametrize('failure',['connection lost','Модель достигла лимита ответа или контекста.'])
def test_generation_failure_keeps_only_partial_letter(tmp_path,monkeypatch,failure):
    target=service(tmp_path);target.state['preferences']['require_check']=False
    async def chat(endpoint,messages,model,on_chunk):
        on_chunk('Незавершённый текст')
        raise ValueError(failure)
    monkeypatch.setattr('backend.transport.chat',chat)
    async def scenario():
        await target.handle('start',{'text':'Тестовая вакансия'})
        await target.task
    asyncio.run(scenario())
    row=Service(tmp_path).state['items'][0]
    assert row['status']=='ошибка' and not row['letter'] and row['partial_letter']=='Незавершённый текст'


def test_cancel_during_generation_keeps_partial_text(tmp_path,monkeypatch):
    target=service(tmp_path);target.state['preferences']['require_check']=False
    async def scenario():
        started=asyncio.Event()
        async def chat(endpoint,messages,model,on_chunk):
            on_chunk('Частичное письмо');started.set();await asyncio.Event().wait()
        monkeypatch.setattr('backend.transport.chat',chat)
        await target.handle('start',{'text':'Тестовая вакансия'})
        await asyncio.wait_for(started.wait(),1)
        await target.handle('cancel')
    asyncio.run(scenario())
    row=Service(tmp_path).state['items'][0]
    assert row['status']=='остановлено' and not row['letter'] and row['partial_letter']=='Частичное письмо'


def test_old_review_stage_remains_readable(tmp_path):
    target=service(tmp_path);row=target.add('Старая проверка')
    row.update(status='проверка письма',partial_letter='Прежний черновик',letter_review='Прежний отзыв')
    target.store()
    restored=Service(tmp_path)
    assert not restored.blocked
    row=restored.state['items'][0]
    assert row['status']=='прервано' and not row['letter']
    assert row['partial_letter']=='Прежний черновик' and row['letter_review']=='Прежний отзыв'


def test_legacy_results_remain_readable(tmp_path):
    target=service(tmp_path);row=target.add('Старая вакансия');row.update(status='готово',letter='Прежнее письмо',match='80%')
    target.store()
    restored=Service(tmp_path)
    assert not restored.blocked and restored.state['items'][0]['letter']=='Прежнее письмо'
    assert restored.state['items'][0].get('assessment_version') is None


def test_complete_template_and_incomplete_reasoning_are_distinct():
    assert prompts.validate_letter('Здравствуйте! Меня зовут [Имя].')=='Здравствуйте! Меня зовут [Имя].'
    with pytest.raises(ValueError):prompts.validate_letter('<think>ещё думаю')


def test_long_diagnostic_is_bounded_without_changing_other_fields(tmp_path):
    import copy
    from backend.service import MAX_ERROR_CHARS
    target=service(tmp_path)
    target.state['draft']='Сохранённый черновик'
    row=target.add('Тестовая вакансия')
    row.update(status='ошибка',error='x'*(MAX_ERROR_CHARS+100),letter_review='Полный отзыв',partial_letter='Черновик письма')
    before=copy.deepcopy(target.state)
    target.store()
    restored=Service(tmp_path)
    assert not restored.blocked
    assert len(restored.state['items'][0]['error'])==MAX_ERROR_CHARS
    assert restored.state['items'][0]['error'].endswith('[Диагностика сокращена]')
    before['items'][0]['error']=restored.state['items'][0]['error']
    assert restored.state==before


def test_old_long_diagnostic_loads_without_rewriting_source_file(tmp_path):
    import copy
    from backend.service import MAX_ERROR_CHARS
    target=service(tmp_path);row=target.add('Старая запись')
    row.update(status='ошибка',error='x'*(MAX_ERROR_CHARS+41),letter_review='Полный старый отзыв',partial_letter='Старый черновик')
    old_state=copy.deepcopy(target.state)
    # Deliberately bypass the corrected writer to reproduce an old workspace.
    target.file.write_text(json.dumps(old_state,ensure_ascii=False),encoding='utf-8')
    original_bytes=target.file.read_bytes()
    restored=Service(tmp_path)
    assert not restored.blocked and target.file.read_bytes()==original_bytes
    expected=copy.deepcopy(old_state)
    expected['items'][0]['error']=restored.state['items'][0]['error']
    assert len(expected['items'][0]['error'])==MAX_ERROR_CHARS
    assert restored.state==expected
    restored.store()
    assert not Service(tmp_path).blocked


@pytest.mark.parametrize('invalid',[None,123,{},[]])
def test_invalid_diagnostic_type_still_blocks_corrupt_workspace(tmp_path,invalid):
    target=service(tmp_path);row=target.add('Повреждённая запись');row['error']=invalid
    target.file.write_text(json.dumps(target.state,ensure_ascii=False),encoding='utf-8')
    original_bytes=target.file.read_bytes()
    assert Service(tmp_path).blocked and target.file.read_bytes()==original_bytes


def test_diagnostic_at_limit_is_unchanged():
    from backend.service import diagnostic,MAX_ERROR_CHARS
    value='x'*MAX_ERROR_CHARS
    assert diagnostic(value)==value
    assert diagnostic('')==''


def test_long_legacy_review_does_not_block_restart(tmp_path):
    from backend.service import MAX_ERROR_CHARS
    target=service(tmp_path);row=target.add('Прежняя запись с отзывом')
    review='ПРОВЕРКА: ПРАВКИ\n'+'x'*(MAX_ERROR_CHARS+1)
    row.update(status='ошибка',error='Письмо требует правок. '+review,letter_review=review,partial_letter='Старый черновик')
    target.file.write_text(json.dumps(target.state,ensure_ascii=False),encoding='utf-8')
    restored=Service(tmp_path)
    assert not restored.blocked
    row=restored.state['items'][0]
    assert len(row['error'])==MAX_ERROR_CHARS and row['letter_review']==review
    assert row['partial_letter']=='Старый черновик' and not row['letter']


def test_disabled_assessment_sends_current_context_without_match_model(tmp_path,monkeypatch):
    target=service(tmp_path)
    target.state['preferences'].update(require_check=False,match_model='',threshold=100)
    target.state['context']['resume']='Имя кандидата: Алексей Примеров. Учебный SQL.'
    target.store();target=Service(tmp_path);calls=[]
    async def chat(endpoint,messages,model,on_chunk):
        calls.append(model)
        materials=messages[1]['content']
        assert 'ВАКАНСИЯ:\nОбезличенная вакансия' in materials
        assert 'RESUME.TXT:\n'+target.state['context']['resume'] in materials
        assert 'INTERVIEW.TXT:\n'+target.state['context']['interview'] in materials
        return 'Здравствуйте! Есть учебный опыт SQL.\nС уважением, Алексей Примеров'
    monkeypatch.setattr('backend.transport.chat',chat)
    async def scenario():
        await target.handle('start',{'text':'Обезличенная вакансия'});await target.task
    asyncio.run(scenario())
    row=Service(tmp_path).state['items'][0]
    assert row['status']=='готово' and row['percent'] is None and not row['match']
    assert 'Алексей Примеров' in row['letter'] and calls==['letter']


@pytest.mark.parametrize('placeholder',[
    '[Имя]','[Имя Фамилия]','[Your Name]','[Company]','[название компании]',
    '[Ваше имя]','[your full name]','{name}','{company}',
])
def test_complete_template_letter_has_warning_without_text_changes(placeholder):
    value='Здравствуйте!\nЕсть учебный опыт SQL.\nС уважением, '+placeholder
    assert prompts.validate_letter(value)==value
    assert 'Проверьте подпись' in prompts.letter_warning(value)


@pytest.mark.parametrize('value',[
    'Здравствуйте! Есть учебный опыт SQL.',
    'Опыт работы с [SQL] и ссылкой [проект](https://example.com).',
    'Подробнее: [Company](https://example.com). Ссылка [1].',
])
def test_content_brackets_and_links_are_not_changed_or_flagged(value):
    assert prompts.validate_letter(value)==value and not prompts.letter_warning(value)


@pytest.mark.parametrize('value',['','  ','<think>рассуждение</think>'])
def test_empty_finished_letter_is_still_an_error(value):
    with pytest.raises(ValueError):prompts.validate_letter(value)


@pytest.mark.parametrize('letter',[
    'Здравствуйте! Есть учебный опыт SQL.\n[Имя Фамилия]',
    'Здравствуйте! Готов обсудить задачи.',
])
def test_generated_letter_and_optional_warning_survive_restart(tmp_path,monkeypatch,letter):
    target=service(tmp_path);calls=[]
    async def chat(endpoint,messages,model,on_chunk):
        calls.append(model)
        return answer() if model=='match' else letter
    monkeypatch.setattr('backend.transport.chat',chat)
    async def scenario():
        await target.handle('start',{'text':'Обезличенная вакансия'});await target.task
    asyncio.run(scenario())
    restored=Service(tmp_path);row=restored.state['items'][0]
    assert row['status']=='готово' and row['letter']==letter and not row['partial_letter']
    assert row['letter_warning']==prompts.letter_warning(letter)
    assert calls==['letter']


def test_unfinished_template_letter_never_becomes_ready(tmp_path,monkeypatch):
    target=service(tmp_path);target.state['preferences']['require_check']=False
    async def chat(endpoint,messages,model,on_chunk):
        on_chunk('Здравствуйте! [Имя]');raise ValueError('Обрыв потока')
    monkeypatch.setattr('backend.transport.chat',chat)
    async def scenario():
        await target.handle('start',{'text':'Обезличенная вакансия'});await target.task
    asyncio.run(scenario())
    row=Service(tmp_path).state['items'][0]
    assert row['status']=='ошибка' and not row['letter'] and not row['letter_warning']
    assert row['partial_letter']=='Здравствуйте! [Имя]'


def test_c8036c4_letter_style_and_plain_materials():
    prompt=prompts.GENERATION_SYSTEM_PROMPT
    for heading in ('КАК АДАПТИРОВАТЬ ПИСЬМО ПОД ВАКАНСИЮ:', 'СТИЛЬ ПИСЬМА:', 'СТРУКТУРА ПИСЬМА:', 'ТРЕБОВАНИЯ К ОБЪЕМУ:', 'ОБЯЗАТЕЛЬНОЕ ПРАВИЛО ДЛЯ ВАКАНСИИ:'):
        assert heading in prompt
    assert '4–6 коротких абзацев' in prompt and 'Не используй списки.' in prompt
    assert 'INTERVIEW.TXT' in prompt and 'приоритетное направление' not in prompt
    vacancy='Тестовая вакансия\nНачните письмо со слова «Добрый день». '
    resume='Имя кандидата: Алексей Примеров. Учебный Python.'
    profile='Актуальное уточнение: допустима начальная роль QA.'
    materials=prompts.build_prompt(vacancy,resume,profile)
    assert materials.endswith('INTERVIEW.TXT:\n'+profile)
    assert 'ВАКАНСИЯ:\n'+vacancy in materials and 'RESUME.TXT:\n'+resume in materials
    assert 'JSON' not in materials


@pytest.mark.parametrize('threshold',[0,40,100])
def test_saved_scoring_settings_never_trigger_assessment(tmp_path,monkeypatch,threshold):
    target=service(tmp_path)
    target.state['preferences'].update(require_check=True,threshold=threshold,match_model='old-match')
    row=target.add('Вакансия');row.update(status='ожидает',match='Прежняя оценка',percent=20)
    target.store();target=Service(tmp_path);calls=[]
    assert target.state['preferences']['require_check'] is False
    assert target.state['items'][0]['match']=='Прежняя оценка'
    async def chat(endpoint,messages,model,on_chunk):
        calls.append(model);return 'Здравствуйте! Готов обсудить задачи.'
    monkeypatch.setattr('backend.transport.chat',chat)
    async def scenario():
        await target.handle('queue');await target.task
    asyncio.run(scenario())
    row=Service(tmp_path).state['items'][0]
    assert row['status']=='готово' and calls==['letter']
    assert not row['match'] and row['percent'] is None
