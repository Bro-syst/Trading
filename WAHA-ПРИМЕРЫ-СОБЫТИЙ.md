# WAHA: примеры событий для проектирования

**Статус:** синтетические иллюстрации, составленные по [документации событий WAHA](https://waha.devlike.pro/docs/how-to/events/) и [документации приёма](https://waha.devlike.pro/docs/how-to/receive-messages/). Они не записаны с работающего WAHA и не доказывают форму WEBJS 2026.10.1 для конкретной группы. Все идентификаторы и тексты вымышлены. Фактические обезличенные payload фиксируются DevOps при испытании; различия приводят к корректировке адаптера и тестов.

Обычное входящее групповое сообщение с PDF и подписью. `from`, `participant`, идентификатор, имя, MIME, путь и дата — пример; правила группового маршрута должны быть подтверждены на выбранном движке:

```json
{
  "event": "message.any",
  "session": "default",
  "engine": "WEBJS",
  "payload": {
    "id": "false_123456789@g.us_A1_999999@lid",
    "timestamp": 1795593600,
    "from": "123456789@g.us",
    "participant": "999999@lid",
    "fromMe": false,
    "body": "Счёт во вложении",
    "hasMedia": true,
    "media": {
      "url": "http://127.0.0.1:3000/api/files/example.pdf",
      "mimetype": "application/pdf",
      "filename": "счет.pdf",
      "error": null
    },
    "replyTo": null
  }
}
```

Проекция должна сохранить `@lid` как ID участника, а не интерпретировать как номер; текст — подпись этого же сообщения. Название чата и имя автора не присутствуют и остаются неизвестными, пока не получены отдельно. URL не является сохранённым файлом. При `hasMedia: true` и `media.url: null` состояние файла — не `saved`.

Пример исходящего сообщения, ожидаемого через `message.any`. Адресация `from`/`to` на практике сверяется с фактическим WEBJS; значение `fromMe` показывает направление, но наличие события не доказывает передачу конкретному получателю:

```json
{
  "event": "message.any",
  "session": "default",
  "engine": "WEBJS",
  "payload": {
    "id": "true_123456789@g.us_B2",
    "timestamp": 1795593700,
    "from": "123456789@g.us",
    "fromMe": true,
    "body": "Тестовое сообщение",
    "hasMedia": false,
    "media": null,
    "replyTo": null
  }
}
```

Пример ответа: `replyTo.id` не всегда предоставляется движком. Если ID отсутствует или не удаётся надёжно установить чат исходника, связь неизвестна; встроенный текст исходника не доказывает наличие оригинального сообщения в архиве.

```json
{
  "event": "message.any",
  "session": "default",
  "engine": "WEBJS",
  "payload": {
    "id": "false_123456789@g.us_C3_999999@lid",
    "timestamp": 1795593800,
    "from": "123456789@g.us",
    "participant": "999999@lid",
    "fromMe": false,
    "body": "Да",
    "hasMedia": false,
    "replyTo": {"id": "false_123456789@g.us_A1_999999@lid", "body": "Счёт во вложении", "hasMedia": true}
  }
}
```

Правка и удаление — два события; согласно документации ID действия и короткий ID оригинала различаются, `before` при удалении может отсутствовать. Схематичные данные ниже не доказывают извлечение ID оригинала для WEBJS.

```json
{
  "event": "message.edited",
  "session": "default",
  "engine": "WEBJS",
  "payload": {"id": "false_123456789@g.us_EDIT1_999999@lid", "editedMessageId": "A1", "body": "Исправленная подпись"}
}
```

```json
{
  "event": "message.revoked",
  "session": "default",
  "engine": "WEBJS",
  "payload": {"after": {"id": "false_123456789@g.us_DEL1_999999@lid"}, "revokedMessageId": "A1", "before": null}
}
```

Проверка HMAC по [опубликованному вектору WAHA](https://waha.devlike.pro/docs/how-to/events/#hmac-authentication): для сырого UTF-8 тела `{"event":"message","session":"default","engine":"WEBJS"}` и ключа `my-secret-key` результат HMAC-SHA512 — `208f8a55dde9e05519e898b10b89bf0d0b3b0fdf11fdbf09b6b90476301b98d8097c462b2b17a6ce93b6b47a136cf2e78a33a63f6752c2c1631777076153fa89`. Независимый расчёт Python `hmac` 25.11.2026 совпал с документацией; это проверяет алгоритм и вектор, но не доставку webhook с реального сервера.

При проверке стенда дополнительно собрать примеры `session.status`, повторной доставки, исходящего события реальной группы, неизвестного участника, URL медиа, правки и удаления и сравнить поле за полем. Никогда не публиковать содержимое реальных сообщений, ключи, QR, URL с секретами или идентификаторы участников.
