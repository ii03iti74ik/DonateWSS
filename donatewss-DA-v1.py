import asyncio
import json
import ssl
import time
import requests
import websockets
from typing import Optional, Tuple

# ================= НАСТРОЙКИ КОНСОЛИ ========================
# Если True - скрипт будет реагировать на кнопку "Повторить оповещение" (разрешит дубли).
# Если False - скрипт будет игнорировать уже показанные донаты (защита от спама).
ALLOW_REPEATS = False

# Включите True, если хотите видеть все сырые сообщения от сокета (для отладки)
DEBUG = False

# ================= НАСТРОЙКИ DONATIONALERTS =================
# 1. Токен от виджета DonationAlerts
DA_WIDGET_TOKEN = ""

# ================= НАСТРОЙКИ TWITCH =========================
# 1. Имя вашего канала (в нижнем регистре, без #)
TWITCH_CHANNEL = ""

# 2. Имя аккаунта, ОТ ИМЕНИ которого будут идти сообщения.
# - Если скрипт запускает сам стример, оставьте пустым ("").
# - Если скрипт запускает модератор, впишите сюда ник модератора.
TWITCH_SENDER_NICK = ""

# 3. Вставьте сюда чистый токен от аккаунта из пункта 2 (БЕЗ приставки "oauth:")
TWITCH_OAUTH_TOKEN = ""

# 4. Client ID приложения (можно использовать этот)
TWITCH_CLIENT_ID = ""

# Внутренние переменные для ID (заполнятся автоматически при запуске)
TWITCH_BROADCASTER_ID = None
TWITCH_SENDER_ID = None
# ============================================================

DA_HOST = "www.donationalerts.com"
DA_WS_HOST = "centrifugo.donationalerts.com"

DA_TOKEN_API_URL = f"https://{DA_HOST}/api/v1/token/widget"
DA_WIDGET_API_URL = f"https://{DA_HOST}/api/v1/user/widget"
DA_SUB_API_URL = f"https://{DA_HOST}/api/v1/centrifuge/subscribe"
DA_WS_URL = f"wss://{DA_WS_HOST}/connection/websocket"


def now() -> str:
    return time.strftime("%H:%M:%S")


def format_amount(value) -> str:
    """Выводит только целую часть суммы без копеек"""
    num = float(value)
    return f"{int(num):,}".replace(",", " ")


def map_currency(raw_curr: str) -> str:
    curr = (raw_curr or "RUB").upper()
    mapping = {
        "RUB": "руб.", "RUR": "руб.", "USD": "usd.", "EUR": "eur.",
        "UAH": "грн.", "KZT": "тенге", "BYN": "byn."
    }
    return mapping.get(curr, f"{curr.lower()}.")


# ================= ФУНКЦИИ TWITCH API =================

def get_twitch_ids() -> Tuple[Optional[str], Optional[str]]:
    """Запрашивает ID канала и ID отправителя (стримера или модератора)"""
    if not TWITCH_OAUTH_TOKEN or not TWITCH_CLIENT_ID or not TWITCH_CHANNEL:
        return None, None
        
    token = TWITCH_OAUTH_TOKEN.strip().replace("oauth:", "").strip()
    
    # Формируем список логинов для запроса
    logins_to_fetch = {TWITCH_CHANNEL.lower()}
    if TWITCH_SENDER_NICK:
        logins_to_fetch.add(TWITCH_SENDER_NICK.lower())
    else:
        # Если отправитель не указан, значит это сам стример
        logins_to_fetch.add(TWITCH_CHANNEL.lower())
        
    query = "&".join([f"login={login}" for login in logins_to_fetch])
    headers = {
        "Authorization": f"Bearer {token}",
        "Client-Id": TWITCH_CLIENT_ID
    }
    
    try:
        res = requests.get(f"https://api.twitch.tv/helix/users?{query}", headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json().get("data", [])
            
            broadcaster_id = None
            sender_id = None
            
            # Разбираем ответ от Twitch
            for user in data:
                if user["login"].lower() == TWITCH_CHANNEL.lower():
                    broadcaster_id = user["id"]
                
                # Если ник отправителя пустой, значит отправитель - это сам канал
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
    
    # ВАЖНО: broadcaster_id (куда шлем) и sender_id (от кого шлем) теперь могут отличаться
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


# ================= ФУНКЦИИ DONATIONALERTS =================

def get_da_session_and_user():
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": f"https://{DA_HOST}/widget/alerts?token={DA_WIDGET_TOKEN}",
        "Origin": f"https://{DA_HOST}",
        "X-Requested-With": "XMLHttpRequest"
    })
    tok_res = session.get(DA_TOKEN_API_URL, params={"token": DA_WIDGET_TOKEN}, timeout=10).json()
    bearer_token = tok_res["data"]["token"]
    session.headers["Authorization"] = f"Bearer {bearer_token}"
    user_res = session.get(DA_WIDGET_API_URL, timeout=10).json()["data"]
    user_id = user_res["id"]
    socket_token = user_res["socket_connection_token"]
    channel = f"$alerts:donation_{user_id}"
    return session, socket_token, channel


def extract_donation(pub_data: dict) -> Tuple[Optional[dict], Optional[int]]:
    if not isinstance(pub_data, dict):
        return None, None
    donation = pub_data.get("data")
    if isinstance(donation, dict) and "id" in donation:
        offset = pub_data.get("offset")
        if offset is None:
            offset = pub_data.get("seq")
        return donation, offset
    if "id" in pub_data:
        return pub_data, pub_data.get("offset") or pub_data.get("seq")
    return None, None


async def handle_da_donation(donation: dict, seen_ids: set):
    if not isinstance(donation, dict) or "id" not in donation:
        return

    don_id = donation["id"]

    if not ALLOW_REPEATS:
        if don_id in seen_ids:
            return
        seen_ids.add(don_id)
        while len(seen_ids) > 500:
            seen_ids.pop()

    amount = format_amount(donation.get("amount", 0))
    curr = map_currency(donation.get("currency", "RUB"))

    line = f"DonationAlerts +{amount} {curr}"
    print(f"[{now()}] {line}")
    asyncio.create_task(send_to_twitch(line))


async def da_ping_loop(ws):
    ping_id = 1000
    try:
        while True:
            await asyncio.sleep(25)
            await ws.send(json.dumps({"method": 7, "id": ping_id}))
            ping_id += 1
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


async def recv_handshake(ws, expected_id: int):
    pending_pubs = []
    while True:
        raw = await ws.recv()
        if DEBUG:
            print(f"[DEBUG] << {raw[:300]}")
        for line in raw.strip().split("\n"):
            if not line:
                continue
            if line == "{}":
                await ws.send("{}")
                continue
            data = json.loads(line)
            if data.get("id") == expected_id and ("result" in data or "error" in data):
                return data, pending_pubs
            if "id" in data:
                continue
            result = data.get("result")
            if isinstance(result, dict) and "channel" in result:
                pending_pubs.append(data)


async def listen_donationalerts():
    if not DA_WIDGET_TOKEN:
        return

    last_offset = None
    last_epoch = None
    seen_ids = set()
    is_disconnected = False

    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE

    while True:
        ping_task = None
        try:
            session, socket_token, channel = await asyncio.to_thread(get_da_session_and_user)

            async with websockets.connect(
                DA_WS_URL,
                ssl=ssl_context,
                ping_interval=20,
                ping_timeout=10,
                close_timeout=5
            ) as ws:
                # 1. Connect
                await ws.send(json.dumps({"params": {"token": socket_token}, "id": 1}))
                connect_resp, pending_pubs = await recv_handshake(ws, 1)
                if "error" in connect_resp:
                    raise RuntimeError(f"Ошибка авторизации сокета: {connect_resp['error']}")
                client_id = connect_resp["result"]["client"]

                # 2. Получаем токен подписки
                sub_req = await asyncio.to_thread(
                    lambda: session.post(
                        DA_SUB_API_URL,
                        json={"client": client_id, "channels": [channel]},
                        timeout=10
                    ).json()
                )
                sub_token = next(iter(sub_req["channels"]))["token"]

                # 3. Подписка
                sub_params = {"channel": channel, "token": sub_token}
                if last_offset is not None and last_epoch is not None:
                    sub_params.update({"recover": True, "seq": last_offset, "epoch": last_epoch})

                await ws.send(json.dumps({"method": 1, "params": sub_params, "id": 2}))
                sub_resp, more_pending = await recv_handshake(ws, 2)
                pending_pubs.extend(more_pending)
                if "error" in sub_resp:
                    raise RuntimeError(f"Ошибка подписки: {sub_resp['error']}")
                sub_data = sub_resp.get("result", {})

                if "epoch" in sub_data:
                    last_epoch = sub_data["epoch"]
                if not sub_data.get("recovered") and "seq" in sub_data:
                    last_offset = sub_data["seq"]

                if DEBUG:
                    print(f"[{now()}] Соединение к DonationAlerts установлено (канал {channel})")
                else:
                    print(f"[{now()}] Соединение к DonationAlerts установлено...")

                is_disconnected = False

                ping_task = asyncio.create_task(da_ping_loop(ws))

                # Восстановленные публикации
                for pub in sub_data.get("publications", []):
                    if not isinstance(pub, dict):
                        continue
                    donation, offset = extract_donation(pub.get("data", {}))
                    if donation:
                        await handle_da_donation(donation, seen_ids)
                    if offset is not None:
                        last_offset = offset
                    elif pub.get("offset") is not None:
                        last_offset = pub["offset"]

                # Публикации в очереди
                for msg in pending_pubs:
                    result = msg.get("result", {})
                    donation, offset = extract_donation(result.get("data", {}))
                    if donation:
                        await handle_da_donation(donation, seen_ids)
                    if offset is not None:
                        last_offset = offset
                    elif result.get("offset") is not None:
                        last_offset = result["offset"]

                # Основной цикл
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
                            print(f"[{now()}] Ошибка сервера: {data['error']}")
                            continue

                        result = data.get("result")
                        if not isinstance(result, dict):
                            continue
                        if "channel" in result:
                            donation, offset = extract_donation(result.get("data", {}))
                            if donation:
                                await handle_da_donation(donation, seen_ids)
                            if offset is not None:
                                last_offset = offset
                            elif result.get("offset") is not None:
                                last_offset = result["offset"]

        except Exception as e:
            if not is_disconnected:
                if DEBUG:
                    print(f"[{now()}] Разрыв соединения: {e}. Ожидание переподключения...")
                else:
                    print(f"[{now()}] Разрыв соединения. Ожидание переподключения...")
                is_disconnected = True
        finally:
            if ping_task:
                ping_task.cancel()

        await asyncio.sleep(3)


if __name__ == "__main__":
    # Инициализация Twitch перед запуском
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
        asyncio.run(listen_donationalerts())
    except KeyboardInterrupt:
        pass