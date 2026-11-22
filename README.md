# My Eats

Клиент-серверное приложение для просмотра меню и оформления заказов. Backend построен на FastAPI, frontend — на React/Vite, данные хранятся в PostgreSQL.

## Локальный запуск через Docker Compose

Требования: Docker и Docker Compose.

1. Создайте локальный файл конфигурации из шаблона:

   ```bash
   cp .env.example .env
   ```

2. При необходимости измените значения в `.env`. Файл `.env` содержит локальные настройки и пароли, поэтому не добавляйте его в Git и не передавайте вместе с исходным кодом.

3. Соберите и запустите приложение:

   ```bash
   docker compose up --build
   ```

4. Откройте frontend по адресу `http://localhost:8080`.

Backend доступен на `http://localhost:8000`, проверка состояния — `http://localhost:8000/health`. Документация API FastAPI доступна по адресу `http://localhost:8000/docs`.

## Остановка

```bash
docker compose down
```

Данные PostgreSQL сохраняются в Docker volume `postgres_data`. Для остановки с удалением данных используйте `docker compose down -v`.

## Конфигурация

Шаблон `.env.example` содержит следующие группы параметров:

- параметры PostgreSQL;
- порт backend и уровень логирования;
- внешний порт frontend;
- строку подключения SQLAlchemy.

Для production-среды секреты следует передавать через защищенное хранилище секретов или переменные окружения CI/CD, а не хранить в файле рядом с исходным кодом.

## Пять стратегий развёртывания в minikube

Нужны Docker, minikube с профилем `minikube`, kubectl, Helm, OpenSSL и Python 3.10+. Из корня репозитория выполните

```bash
bash k8s/strategies/setup.sh
python3 k8s/strategies/demo.py
```

Стенд работает в namespace `my-eats-strategies`. Envoy Gateway принимает запросы через локальный порт 18081 во время демонстрации. Маршрут `/` ведёт на React/nginx, `/api` — на FastAPI. Blue и Green имеют по две реплики и отдельные Service. Обе версии работают с общей PostgreSQL на PVC. Alembic и заполнение меню выполняет отдельный Job перед запуском API. Метки образов `1.0.0` и `2.0.0` обозначают учебные релизы одной кодовой базы.

`GET /api/version` возвращает версию и имя пода. Версия также попадает в структурированные логи. Kubernetes использует `/health` для liveness и `/ready` с запросом к PostgreSQL для readiness.

| Стратегия | Что показывает запись |
|---|---|
| Rolling | Замена образа в одном Deployment. Видно число готовых подов каждого ReplicaSet и версии в ответах во время обновления. |
| Blue/Green | Весь API-трафик переключается на готовый Green и возвращается на Blue. |
| Canary | Веса Blue/Green меняются с 90/10 на 50/50 и 0/100. Для каждого шага записана выборка из 300 запросов. |
| A/B | Запросы с заголовком `X-Audience: beta` идут на Green, остальные — на Blue. |
| Shadow | Один GET к `/api/version` с уникальной меткой получает ответ Blue. Та же метка видна в access-логах Blue и Green. Создание заказов не зеркалируется. |

После прогона маршрут возвращается на Blue версии 1.0.0. Каждый запуск сохраняет текстовый лог и терминальную запись в `k8s/strategies/recordings/<дата-время>/`. Запись можно воспроизвести командой `asciinema play <путь-к-demo.cast>`.


[Rolling](k8s/strategies/recordings/20261122-214038/rolling.mp4) · [Blue/Green](k8s/strategies/recordings/20261122-214038/blue-green.mp4) · [Canary](k8s/strategies/recordings/20261122-214038/canary.mp4) · [A/B](k8s/strategies/recordings/20261122-214038/a-b.mp4) · [Shadow](k8s/strategies/recordings/20261122-214038/shadow.mp4) · [Полный лог](k8s/strategies/recordings/20261122-214038/demo.log)

В Canary версия 2.0.0 получила 30, 149 и 300 запросов из 300. В Shadow запрос с меткой `7092c5822e12` обработали обе версии, а клиент получил ответ 1.0.0.
