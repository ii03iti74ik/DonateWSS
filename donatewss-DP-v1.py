import asyncio
import base64
import json
import re
import ssl
import time
from urllib.parse import unquote
import requests
import websockets
from typing import Optional, Tuple

# ================= НАСТРОЙКИ КОНСОЛИ ========================
# Включите True, если хотите видеть все сырые сообщения от сокета и статусы отправки
DEBUG = False
# ================= НАСТРОЙКИ DONATEPAY ======================
DONATEPAY_WIDGET_TOKEN = "" # Токен от виджета DonatePay
CURRENCY = "руб."  # Валюта вашего аккаунта ("руб.", "usd.", "eur.")

# ================= НАСТРОЙКИ TWITCH =========================
TWITCH_CHANNEL = "" # Имя вашего канала (в нижнем регистре)
TWITCH_SENDER_NICK = "" # Имя вашего модератора, если скрипт запускается у него (в нижнем регистре)
TWITCH_OAUTH_TOKEN = "" # Токен доступа от сервиса TwitchTokenGenerator
TWITCH_CLIENT_ID = "" # ID клиента от сервиса TwitchTokenGenerator

TWITCH_BROADCASTER_ID = None 
TWITCH_SENDER_ID = None
# ============================================================

WIDGET_PAGE_URL = f"https://widget.donatepay.ru/alert-box/all-settings/{DONATEPAY_WIDGET_TOKEN}"
TOKEN_URL = "https://widget.donatepay.ru/socket/token"
WS_URL = "wss://centrifugo.donatepay.ru/connection/websocket"


def now() -> str:
    return time.strftime("%H:%M:%S")


def extract_user_id(jwt_token: str) -> str:
    _, payload_b64, _ = jwt_token.split(".")
    payload_b64 += "=" * ((4 - len(payload_b64) % 4) % 4)
    payload_data = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
    return str(payload_data.get("sub"))


def format_amount(value) -> str:
    """Выводит только целую часть суммы без копеек"""
    num = float(value)
    return f"{int(num):,}".replace(",", " ")


# ================= ФУНКЦИИ TWITCH API =================

def get_twitch_ids() -> Tuple[Optional[str], Optional[str]]:
    if not TWITCH_OAUTH_TOKEN or not TWITCH_CLIENT_ID or not TWITCH_CHANNEL:
        return None, None
        
    token = TWITCH_OAUTH_TOKEN.strip().replace("oauth:", "").strip()
    
    logins_to_fetch = {TWITCH_CHANNEL.lower()}
    if TWITCH_SENDER_NICK:
        logins_to_fetch.add(TWITCH_SENDER_NICK.lower())
    else:
        logins_to_fetch.add(TWITCH_CHANNEL.lower())
        
    query = "&".join([f"login={login}" for login in logins_to_fetch])
    headers = {"Authorization": f"Bearer {token}", "Client-Id": TWITCH_CLIENT_ID}
    
    try:
        res = requests.get(f"https://api.twitch.tv/helix/users?{query}", headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json().get("data", [])
            broadcaster_id = None
            sender_id = None
            
            for user in data:
                if user["login"].lower() == TWITCH_CHANNEL.lower():
                    broadcaster_id = user["id"]
                
                target_sender_login = TWITCH_SENDER_NICK.lower() if TWITCH_SENDER_NICK else TWITCH_CHANNEL.lower()
                if user["login"].lower() == target_sender_login:
                    sender_id = user["id"]
            
            return broadcaster_id, sender_id
        elif res.status_code == 401:
            print(f"[{now()}] [Twitch] Ошибка авторизации токена при запросе ID.")
        else:
            print(f"[{now()}] [Twitch] Ошибка API при получении ID: {res.status_code} {res.text}")
    except Exception as e:
        print(f"[{now()}] [Twitch] Не удалось получить ID: {e}")
    return None, None


async def send_to_twitch(message: str):
    if not TWITCH_OAUTH_TOKEN or not TWITCH_BROADCASTER_ID or not TWITCH_SENDER_ID:
        return

    token = TWITCH_OAUTH_TOKEN.strip().replace("oauth:", "").strip()
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Client-Id": TWITCH_CLIENT_ID,
        "Content-Type": "application/json"
    }
    
    payload = {
        "broadcaster_id": TWITCH_BROADCASTER_ID,
        "sender_id": TWITCH_SENDER_ID,
        "message": message
    }
    
    try:
        response = await asyncio.to_thread(
            requests.post,
            "https://api.twitch.tv/helix/chat/messages",
            headers=headers,
            json=payload,
            timeout=10
        )
        
        if response.status_code == 200:
            data = response.json()
            if not data["data"][0].get("is_sent", False):
                reason = data["data"][0].get("drop_reason", {}).get("message", "Спам-фильтр или лимит")
                print(f"[{now()}] [Twitch] Сообщение не доставлено: {reason}")
        else:
            print(f"[{now()}] [Twitch] Ошибка API {response.status_code}: {response.text}")

    except Exception as e:
        print(f"[{now()}] [Twitch] Ошибка сети: {e}")


# ================= ФУНКЦИИ DONATEPAY =================

def get_auth_data():
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": WIDGET_PAGE_URL,
        "Origin": "https://donatepay.ru",
        "X-Requested-With": "XMLHttpRequest"
    })

    # Убрали verify=False, вернули стандартную проверку SSL
    page_res = session.get(WIDGET_PAGE_URL, timeout=30)
    xsrf_cookie = session.cookies.get("XSRF-TOKEN")
    csrf_meta = re.search(r'<meta name="csrf-token" content="([^"]+)"', page_res.text)

    post_headers = {}
    if xsrf_cookie:
        post_headers["X-XSRF-TOKEN"] = unquote(xsrf_cookie)
    if csrf_meta:
        post_headers["X-CSRF-TOKEN"] = csrf_meta.group(1)

    # Убрали verify=False и здесь
    token_res = session.post(TOKEN_URL, json={"token": DONATEPAY_WIDGET_TOKEN}, headers=post_headers, timeout=30)
    
    if DEBUG:
        print(f"[{now()}] [DonatePay DEBUG] Ответ авторизации: {token_res.status_code}")
        
    jwt_token = token_res.json().get("token")
    if not jwt_token:
        raise ValueError("DonatePay не вернул JWT-токен (возможно, неверный токен виджета).")
        
    user_id = extract_user_id(jwt_token)
    return jwt_token, user_id


async def handle_publication(pub_wrapper: dict):
    pub_data = pub_wrapper.get("data", {})
    if pub_data and "notification" in pub_data:
        notif = pub_data["notification"]
        if notif.get("type") == "donation":
            try:
                vars_data = json.loads(notif.get("vars", "{}"))
                raw_sum = vars_data.get("sum", 0)
                formatted_sum = format_amount(raw_sum)

                chat_message = f"DonatePay +{formatted_sum} {CURRENCY}"
                print(f"[{now()}] {chat_message}")

                asyncio.create_task(send_to_twitch(chat_message))
            except json.JSONDecodeError:
                if DEBUG:
                    print(f"[{now()}] [DonatePay DEBUG] Ошибка парсинга vars: {notif.get('vars')}")


async def run_forever():
    last_offset = None
    last_epoch = None
    is_disconnected = False

    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE

    while True:
        try:
            jwt_token, user_id = await asyncio.to_thread(get_auth_data)
            channel_name = f"notifications#{user_id}"

            async with websockets.connect(
                WS_URL,
                ssl=ssl_context,
                ping_interval=20,
                ping_timeout=10,
                close_timeout=5
            ) as ws:
                # 1. Авторизация (ИСПРАВЛЕНА СКОБКА ЗДЕСЬ)
                await ws.send(json.dumps({"params": {"token": jwt_token}, "id": 1}))
                
                raw = await ws.recv()
                if DEBUG:
                    print(f"[DEBUG] << {raw[:300]}")
                
                # 2. Подписка
                sub_params = {"channel": channel_name}
                if last_offset is not None and last_epoch is not None:
                    sub_params["recover"] = True
                    sub_params["offset"] = last_offset
                    sub_params["epoch"] = last_epoch

                await ws.send(json.dumps({"method": 1, "params": sub_params, "id": 2}))
                sub_raw = await ws.recv()
                if DEBUG:
                    print(f"[DEBUG] << {sub_raw[:300]}")

                sub_data = json.loads(sub_raw)
                res_obj = sub_data.get("result", {})
                
                if "epoch" in res_obj:
                    last_epoch = res_obj["epoch"]
                if "offset" in res_obj and last_offset is None:
                    last_offset = res_obj["offset"]

                if DEBUG:
                    print(f"[{now()}] Соединение к DonatePay установлено (канал {channel_name})")
                else:
                    print(f"[{now()}] Соединение к DonatePay установлено...")

                is_disconnected = False

                for pub in res_obj.get("publications", []):
                    await handle_publication(pub)
                    if "offset" in pub:
                        last_offset = pub["offset"]

                # 3. Основной цикл
                while True:
                    raw_msg = await ws.recv()
                    if DEBUG:
                        print(f"[DEBUG] << {raw_msg[:300]}")
                        
                    for line in raw_msg.strip().split("\n"):
                        if not line:
                            continue
                        if line == "{}":
                            await ws.send("{}")
                            continue

                        data = json.loads(line)
                        
                        if "error" in data:
                            print(f"[{now()}] Ошибка сервера DonatePay: {data['error']}")
                            continue
                            
                        pub_wrapper = data.get("result", {}).get("data", {})
                        if pub_wrapper:
                            offset = pub_wrapper.get("offset")
                            if offset is not None:
                                last_offset = offset
                            await handle_publication(pub_wrapper)

        except requests.exceptions.ReadTimeout:
            if not is_disconnected:
                print(f"[{now()}] Сервер DonatePay не ответил вовремя (Read Timeout). Переподключение...")
                is_disconnected = True
        except Exception as e:
            if not is_disconnected:
                if DEBUG:
                    print(f"[{now()}] Разрыв соединения: {e}. Ожидание переподключения...")
                else:
                    print(f"[{now()}] Разрыв соединения. Ожидание переподключения...")
                is_disconnected = True

        await asyncio.sleep(3)


if __name__ == "__main__":
    if TWITCH_OAUTH_TOKEN and TWITCH_CHANNEL and TWITCH_CLIENT_ID:
        print("Получаем ID канала и отправителя Twitch...")
        TWITCH_BROADCASTER_ID, TWITCH_SENDER_ID = get_twitch_ids()
        
        if TWITCH_BROADCASTER_ID and TWITCH_SENDER_ID:
            print(f"Успешно. Канал ID: {TWITCH_BROADCASTER_ID} | Отправитель ID: {TWITCH_SENDER_ID}")
        else:
            print("ВНИМАНИЕ: Не удалось получить ID. Проверьте настройки Twitch (и права токена).")
    else:
        print("Настройки Twitch не заполнены. Работает только вывод в консоль.")

    try:
        asyncio.run(run_forever())
    except KeyboardInterrupt:
        pass