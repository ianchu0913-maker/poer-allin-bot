import os
import json
from flask import Flask, request, abort
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    Configuration, ApiClient, MessagingApi,
    ReplyMessageRequest, TextMessage, QuickReply, QuickReplyItem, MessageAction
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent
from scraper import fetch_poker_reference_data
from poker_engine import calculate_allin_ev

app = Flask(__name__)

CHANNEL_ACCESS_TOKEN = os.environ.get("CHANNEL_ACCESS_TOKEN", "")
CHANNEL_SECRET = os.environ.get("CHANNEL_SECRET", "")

configuration = Configuration(access_token=CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(CHANNEL_SECRET)

# 啟動時執行爬蟲建立基準資料庫
POKER_DATA = fetch_poker_reference_data()
USER_SESSIONS = {}

def get_archetype_quick_reply():
    items = [
        QuickReplyItem(action=MessageAction(label=name, text=f"類型:{name}"))
        for name in POKER_DATA["archetypes"].keys()
    ]
    return QuickReply(items=items)

def get_action_quick_reply():
    actions = ["翻前3-Bet推光", "翻牌圈C-Bet全下", "轉牌聽牌半詐唬", "河牌超池全下"]
    items = [
        QuickReplyItem(action=MessageAction(label=a, text=f"過程:{a}"))
        for a in actions
    ]
    return QuickReply(items=items)

def parse_cards(card_str):
    card_str = card_str.strip()
    if len(card_str) % 2 != 0:
        return None
    cards = [card_str[i:i+2] for i in range(0, len(card_str), 2)]
    formatted = []
    for c in cards:
        r, s = c[0].upper(), c[1].lower()
        if r not in "AKQJT98765432" or s not in "shdc":
            return None
        formatted.append(r + s)
    return formatted

@app.route("/", methods=["GET"])
def health_check():
    return "Poker All-in Bot is running!", 200

@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature", "")
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return "OK"

@handler.add(MessageEvent, message=TextMessageContent)
def handle_message(event):
    user_id = event.source.user_id
    text = event.message.text.strip()

    if text in ["開始", "計算", "start", "重設", "嗨", "你好"]:
        USER_SESSIONS[user_id] = {"step": "archetype"}
        reply = (
            "♠️【單挑 All-in 勝率決策助手】♥️\n"
            "步驟 1/4：請點擊下方按鈕選擇「對手類型」（自動帶入入池率/翻牌率基準），"
            "或直接輸入自訂數據（格式：入池率 翻牌率 翻牌勝率，例如：25 65 52）："
        )
        send_reply(event.reply_token, reply, get_archetype_quick_reply())
        return

    session = USER_SESSIONS.get(user_id)
    if not session:
        USER_SESSIONS[user_id] = {"step": "archetype"}
        send_reply(
            event.reply_token,
            "請輸入「開始」啟動牌局分析，或直接點選下方對手類型開始：",
            get_archetype_quick_reply()
        )
        return

    # 步驟 1：對手數據
    if session["step"] == "archetype":
        if text.startswith("類型:"):
            arch_name = text.replace("類型:", "")
            arch = POKER_DATA["archetypes"].get(arch_name)
            if arch:
                session["vpip"] = arch["vpip"]
                session["flop_rate"] = arch["flop_cbet"]
                session["flop_win"] = arch["wtsd"] + 22
                session["arch_label"] = arch_name
        else:
            parts = text.split()
            if len(parts) == 3 and all(p.isdigit() for p in parts):
                session["vpip"] = int(parts[0])
                session["flop_rate"] = int(parts[1])
                session["flop_win"] = int(parts[2])
                session["arch_label"] = "自訂數據"
            else:
                send_reply(event.reply_token, "格式不符喔！請點選下方按鈕，或輸入三個數字（例如：25 65 52）：", get_archetype_quick_reply())
                return

        session["step"] = "action"
        send_reply(
            event.reply_token,
            f"已設定對手：{session['arch_label']} (VPIP {session['vpip']}%)\n\n"
            "步驟 2/4：請選擇當下牌局的「雙方行動過程」：",
            get_action_quick_reply()
        )
        return

    # 步驟 2：牌局過程
    if session["step"] == "action":
        session["action"] = text.replace("過程:", "")
        session["step"] = "cards"
        send_reply(
            event.reply_token,
            "步驟 3/4：請輸入「你的手牌」與「目前公牌」\n"
            "（s=黑桃, h=紅心, d=方塊, c=梅花）\n"
            "• 翻牌圈範例：AhKh QhJh2c\n"
            "• 翻牌前範例：QQ none"
        )
        return

    # 步驟 3：手牌與公牌
    if session["step"] == "cards":
        parts = text.split()
        if len(parts) != 2:
            send_reply(event.reply_token, "請輸入兩組代碼（例如：AhKh QhJh2c，若無公牌請打 none）：")
            return
        hero = parse_cards(parts[0])
        board = [] if parts[1].lower() == "none" else parse_cards(parts[1])
        if not hero or len(hero) != 2 or board is None or len(board) not in [0, 3, 4]:
            send_reply(event.reply_token, "牌面格式錯誤！手牌需 2 張、公牌需 0/3/4 張（例如：AhKd 9s8h2d）：")
            return

        session["hero"] = hero
        session["board"] = board
        session["step"] = "stacks"
        send_reply(
            event.reply_token,
            "步驟 4/4：最後請輸入四個金額（用空白隔開）：\n"
            "「底池金額 對手All-in金額 你的後手 對手後手」\n"
            "• 範例：100 80 120 80"
        )
        return

    # 步驟 4：籌碼與計算結果
    if session["step"] == "stacks":
        try:
            nums = [float(x) for x in text.split()]
            if len(nums) != 4:
                raise ValueError
            pot, call_amt, h_stack, v_stack = nums
        except ValueError:
            send_reply(event.reply_token, "請輸入 4 個數字（底池 跟注額 你的後手 對手後手），例如：100 80 120 80")
            return

        res = calculate_allin_ev(
            hero_cards_str=session["hero"],
            board_cards_str=session["board"],
            pot_size=pot,
            call_amount=call_amt,
            hero_stack=h_stack,
            villain_stack=v_stack,
            vpip_pct=session["vpip"],
            flop_rate=session["flop_rate"],
            flop_win_rate=session["flop_win"],
            action_context=session["action"],
            ranked_hands=POKER_DATA["ranked_hands"]
        )

        if "error" in res:
            send_reply(event.reply_token, f"⚠️ 計算錯誤：{res['error']}\n請輸入「開始」重新測試。")
            USER_SESSIONS.pop(user_id, None)
            return

        board_display = " ".join(session["board"]) if session["board"] else "無 (Preflop)"
        report = (
            f"📊【單挑 All-in 勝率與 EV 報告】\n"
            f"━━━━━━━━━━━━━━\n"
            f"🃏 你的手牌：{' '.join(session['hero'])}\n"
            f"🎴 公共牌面：{board_display}\n"
            f"👤 對手模型：{session['arch_label']} (VPIP {session['vpip']}% / 範圍 {res['combo_count']} 組合)\n"
            f"⚡ 行動過程：{session['action']}\n"
            f"💰 底池 / 有效跟注：{pot} / {res['effective_call']}\n"
            f"━━━━━━━━━━━━━━\n"
            f"📈 預估勝率 (Equity)：{res['equity']}%\n"
            f"⚖️ 所需底池賠率：{res['pot_odds']}%\n"
            f"💵 跟注期望值 (EV)：{res['ev']:+.2f}\n"
            f"🎯 最終建議：{res['decision']}\n"
            f"━━━━━━━━━━━━━━\n"
            f"輸入「開始」可進行下一局計算！"
        )
        USER_SESSIONS.pop(user_id, None)
        send_reply(event.reply_token, report)

def send_reply(reply_token, text, quick_reply=None):
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        line_bot_api.reply_message(
            ReplyMessageRequest(
                reply_token=reply_token,
                messages=[TextMessage(text=text, quick_reply=quick_reply)]
            )
        )

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
