"""Потоковый локальный API. Никаких загрузок/выгрузок моделей."""
import json
from urllib.parse import urlsplit
import httpx

def local_endpoint(value):
    if not isinstance(value,str):raise ValueError('Укажите адрес локального сервера.')
    parsed=urlsplit(value.strip())
    if parsed.scheme!='http' or parsed.hostname not in ('localhost','127.0.0.1','::1') or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Поддерживается только локальный HTTP-сервер: localhost или 127.0.0.1.')
    try:port=parsed.port
    except ValueError:raise ValueError('Неверный порт сервера.')
    if not port or not 1<=port<=65535 or parsed.path.rstrip('/')!='/v1':raise ValueError('Пример адреса: http://127.0.0.1:1234/v1')
    return value.strip().rstrip('/')

async def available_models(endpoint):
    async with httpx.AsyncClient(timeout=10,trust_env=False) as client:
        response=await client.get(local_endpoint(endpoint)+'/models');response.raise_for_status()
        values=response.json().get('data',[])
        return list(dict.fromkeys(item['id'] for item in values if isinstance(item,dict) and isinstance(item.get('id'),str)))[:500]

async def chat(endpoint,messages,model,on_chunk):
    text='';finish=None;ended=False
    async with httpx.AsyncClient(timeout=httpx.Timeout(600,connect=10),trust_env=False) as client:
        async with client.stream('POST',local_endpoint(endpoint)+'/chat/completions',json={'model':model,'messages':messages,'stream':True}) as response:
            response.raise_for_status();response.encoding='utf-8'
            async for line in response.aiter_lines():
                if not line.startswith('data:'):continue
                value=line[5:].strip()
                if value=='[DONE]':ended=True;break
                try:data=json.loads(value)
                except json.JSONDecodeError:raise ValueError('Сервер прислал некорректный JSON в потоке.')
                if 'error' in data:raise ValueError(str(data['error'].get('message','Ошибка модели')) if isinstance(data['error'],dict) else str(data['error']))
                choices=data.get('choices',[])
                if not choices:continue
                choice=choices[0];piece=choice.get('delta',{}).get('content')
                if isinstance(piece,str):
                    text+=piece
                    if len(text)>2_000_000:raise ValueError('Ответ превысил ограничение 2 млн символов.')
                    on_chunk(text)
                if choice.get('finish_reason'):finish=choice['finish_reason']
    if finish=='length':raise ValueError('Модель достигла лимита ответа или контекста. Частичный ответ сохранён; проверьте лимит вывода и длину контекста в LM Studio.')
    if finish in ('content_filter','error'):raise ValueError('Сервер прервал ответ: '+finish)
    if not ended and finish!='stop':raise ValueError('Поток оборвался до завершения. Частичный ответ сохранён.')
    if not text.strip():raise ValueError('Модель вернула пустой ответ.')
    return text.strip()
