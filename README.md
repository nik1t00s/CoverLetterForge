# CoverLetterForge

Локальное desktop-приложение на Python для генерации одного финального сопроводительного письма через Ollama и модель `qwen2.5:14b`.

## Подготовка

1. Установите зависимости:

```powershell
pip install customtkinter ollama
```

2. Установите и запустите Ollama, затем скачайте модель:

```powershell
ollama pull qwen2.5:14b
```

3. В папке приложения создайте файлы:

```text
resume.txt
interview.txt
```

Можно взять за основу `resume.example.txt` и `interview.example.txt`.

## Запуск

```powershell
python app.py
```

После генерации результат будет показан в интерфейсе и перезаписан в `cover_letters.txt`.
