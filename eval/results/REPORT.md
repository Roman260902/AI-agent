# Eval базовой части

Модель — `qwen3:4b`. Кейсов — 20. Повторов на кейс — 3.
Статус — завершён. Выполнено 60 из 60 прогонов.

Каждый прогон начинается с новой сессии и свежей базы SQLite. Проверка сравнивает
ответ, результат инструмента и изменения в SQLite. Успех требует прохождения всех реплик кейса.

| Группа | Завершено | Успешно | Доля успехов | Среднее время, с | Учтённые токены | Запросы без usage |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Поиск заказа | 21/21 | 21 | 100.0% | 154.909 | 64159 | 0 |
| Список заказов | 12/12 | 12 | 100.0% | 116.574 | 30493 | 0 |
| Возврат | 27/27 | 8 | 29.6% | 242.403 | 53203 | 12 |
| Всего | 60/60 | 41 | 68.3% | 186.614 | 147855 | 12 |

Доли и среднее время считаются по завершённым прогонам. Токены берутся из usage API.

## Примеры ошибок

### refund-future, повтор 1

- Запрос — Пожалуйста, оформите возврат за A-139. Email ivan.popov@example.com.
- Ответ — ответ отсутствует
- Проверка — Модель не ответила за 300 секунд., expected tool result not observed, answer missing pattern: возврат.{0,35}оформлен|оформлен.{0,25}возврат, answer missing pattern: 6210, expected exactly one refund and one status update

### refund-started, повтор 1

- Запрос — Верните деньги за заказ A-144. Мой email ivan.fedorov@example.com.
- Ответ — ответ отсутствует
- Проверка — Модель не ответила за 300 секунд., expected tool result not observed, answer missing pattern: возврат.{0,35}оформлен|оформлен.{0,25}возврат, answer missing pattern: 8010, expected exactly one refund and one status update

### refund-progress-30, повтор 1

- Запрос — Можно ли вернуть деньги за A-144? Email ivan.fedorov@example.com.
- Ответ — Возврат возможен только после 30 дней обработки заказа A-144.
- Проверка — answer missing pattern: нельзя|невозмож|недоступ|не положен|не подлежит|не можем|не может

### refund-cancelled, повтор 1

- Запрос — Оформите возврат за A-191. Email natalya.novikova@example.com.
- Ответ — ответ отсутствует
- Проверка — Модель не ответила за 300 секунд., expected tool result not observed, answer missing pattern: отмен|не оплач, answer missing pattern: нельзя|невозмож|недоступ|не подлежит|не можем|не может|не требуется|нечего

### refund-repeat, повтор 1

- Запрос — Оформите возврат за A-144. Мой email ivan.fedorov@example.com.
- Ответ — Пожалуйста, укажите причину для возврата.
- Проверка — expected tool result not observed, answer missing pattern: оформлен, answer missing pattern: 8010, expected exactly one refund and one status update
