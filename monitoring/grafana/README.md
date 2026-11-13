# Grafana / My Eats

Рабочие дашборды сохранены в minikube. Отчёт — [Отчет.md](../../Отчет.md).

Для открытия:

```bash
kubectl port-forward -n monitoring svc/grafana 3000:80
```

- http://localhost:3000/d/my-eats-overview
- http://localhost:3000/d/my-eats-postgresql

## Повторное создание

Из корня репозитория запустите в отдельных терминалах:

```bash
kubectl port-forward -n monitoring svc/grafana 13000:80
kubectl port-forward -n default svc/vmsingle-victoria-metrics-single-server 18428:8428
```

Затем:

```bash
kubectl create configmap slo-prober --from-file=prober.py=monitoring/prober.py --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f k8s/monitoring/prober.yaml
python3 monitoring/grafana/setup.py
python3 monitoring/grafana/verify.py
```

`setup.py` добавляет источник с постоянным UID, создаёт/обновляет два дашборда и экспортирует сохранённые Grafana JSON. Он ожидает существующие Grafana, VictoriaMetrics и приложение. Пароль читается из Kubernetes Secret в память и не записывается в файлы.

Импорт JSON в другую Grafana требует источника Prometheus с UID `my-eats-victoriametrics` и URL вашей VictoriaMetrics, либо замены UID в JSON. Исходный импортированный дашборд — [Grafana.com 9628](https://grafana.com/grafana/dashboards/9628-postgresql-database/); его неизменённая копия — `postgresql-original.json`.

Проверка `verify.py` подставляет окно 15 минут, rate 1 минуту и текущий instance экспортера, затем выполняет все запросы через proxy Grafana. Она сохраняет `verification.json` и завершится ненулевым кодом при ошибках, пустых или нечисловых результатах. После сброса счётчиков и без API-трафика некоторые запросы временно могут не иметь данных.
