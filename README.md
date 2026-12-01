# DonateWSS

Консольный инструмент для стримеров

## Предоставляет стабильное соединение к донат сервисам по WebSocket протоколу (WSS)

Основная задача DonateWSS - оправить стримеру уведомление в чат платформы Twitch при поступлении доната. Такой способ уведомлений не имеет проблем с зависанием донатов как на обычном WEB виджете. Форма уведомления отображает только сумму и донат сервис из которого поступило уведомление. Если у стримера включена модерация донатов, уведомление в чате позволит заранее проверить содержимое текста на наличие запретных слов внутри WEB виджета, чтобы не нарушить правила платформы Twitch.

![Console DA](assets/images/console-DA.png)

![Chat Alerts](assets/images/chat-alerts.png)

### Установка и запуск

1. Установите Python 3.10 или выше

2. Установите необходимые зависимости:

```bash
pip install websockets requests
```

3. Скачайте файл donatewss-DA-v1.py (или версию выше)

4. Заполните настройки в верхней части файла (смотрите пример ниже):

```bash
DA_WIDGET_TOKEN = "erea5Rnl9NaNC07mYjuK" # Токен от виджета DonationAlerts
TWITCH_CHANNEL = "ii03iti74ik" # Имя вашего канала (в нижнем регистре)
TWITCH_SENDER_NICK = "" # Имя вашего модератора, если скрипт запускается у него (в нижнем регистре)
TWITCH_OAUTH_TOKEN = "zwg8li7ek7n5ryujr4gwtoq6fjmrl9" # Токен доступа от сервиса TwitchTokenGenerator
TWITCH_CLIENT_ID = "gx762nruoqtoxypju3c569th0wz7q4" # ID клиента от сервиса TwitchTokenGenerator
```

5. Для получения DonationAlerts токена достаточно скопировать его в ссылке для WEB виджета:

```shell
https://www.donationalerts.com/widget/alerts?group_id=1&token=erea5Rnl9NaNC07mYjuK
```

6. Для получения Twitch токенов переходим на сервис [TwitchTokenGenerator](https://twitchtokengenerator.com/ru/)

7. Находим в списке `user:read:chat` и `user:write:chat`, затем нажимаем в самом низу зеленую кнопку "Создать токен"

8. Пример того как выглядит список токенов для доступа к Twitch чату и какие разрешения предоставляет:

![Chat Alerts](assets/images/twitchtokengenerator.png)
