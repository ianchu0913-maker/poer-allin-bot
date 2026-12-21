import os
from flask import Flask, request, abort, render_template
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    Configuration, ApiClient, MessagingApi,
    ReplyMessageRequest, TextMessage, TemplateMessage,
    ButtonsTemplate, URIAction
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent
from scraper import fetch_poker_reference_data
from poker_engine import calculate_allin_ev

app = Flask(__name__)

CHANNEL_ACCESS_TOKEN = os.environ.get("CHANNEL_ACCESS_TOKEN", "")
CHANNEL_SECRET = os.environ.get("CHANNEL_SECRET", "")

configuration = Configuration(access_token=CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(CHANNEL_SECRET)

POKER_DATA = fetch_poker_reference_data()

# 你的專屬 LIFF URL
LIFF_URL = "https://liff.line.me/2013320647-LaTwqspw"

SUIT_SYMBOLS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}


def format_cards_pretty(cards):
    if not cards:
        return "無 (Preflop)"
    return " ".join([f"{SUIT_SYMBOLS[c[1]]}{c[0]}" for c in cards])


@app.route("/", methods=["GET"])
def health_check():
    return "Poker All-in Bot is running!", 200


@app.route("/liff", methods=["GET"])
def liff_page():
    return render_template("index.html")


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
    text = event.message.text.strip()

    if text.startswith("LIFF|"):
        parts = text.split("|")
        hero = parts[1].split(",")
        board = [] if parts[2] == "none" else parts[2].split(",")
        pot, call_amt, h_stack = float(parts[3]), float(parts[4]), float(parts[5])
        vpip, f_rate, f_win = int(parts[6]), int(parts[7]), int(parts[8])
        action_hist = parts[9]

        res = calculate_allin_ev(
            hero_cards_str=hero,
            board_cards_str=board,
            pot_size=pot,
            call_amount=call_amt,
            hero_stack=h_stack,
            villain_stack=call_amt,
            vpip_pct=vpip,
            flop_rate=f_rate,
            flop_win_rate=f_win,
            action_context=action_hist,
            ranked_hands=POKER_DATA["ranked_hands"]
        )
        if "error" in res:
            send_reply(event.reply_token, f"⚠️ 計算錯誤：{res['error']}")
            return

        impact_text = "\n".join([f"• {note}" for note in res["impact_notes"]])

        report = (
            f"📊【單挑 All-in 勝率與 EV 報告】\n"
            f"━━━━━━━━━━━━━━\n"
            f"🃏 你的手牌：{format_cards_pretty(hero)}\n"
            f"🎴 公共牌面：{format_cards_pretty(board)}\n"
            f"💰 底池 / 後手 / All-in：{pot} / {h_stack} / {call_amt}\n"
            f"⚡ 行動過程：{action_hist}\n"
            f"━━━━━━━━━━━━━━\n"
            f"🧠 下注行動如何影響計算：\n"
            f"{impact_text}\n"
            f"👉 對手起手牌範圍：{res['base_vpip']}% ➜ 調整為 {res['adjusted_vpip']}%（約 {res['combo_count']} 組牌）\n"
            f"━━━━━━━━━━━━━━\n"
            f"📈 預估勝率 (Equity)：{res['equity']}%\n"
            f"⚖️ 所需底池賠率：{res['pot_odds']}%\n"
            f"💵 跟注期望值 (EV)：{res['ev']:+.2f}\n"
            f"🎯 最終建議：{res['decision']}"
        )
        send_reply(event.reply_token, report)
        return

    # 輸入「開始」或其他文字時，跳出 LIFF 表單卡片
    menu_msg = TemplateMessage(
        alt_text="點此開啟單挑 All-in 勝率計算表單",
        template=ButtonsTemplate(
            title="♠️ 單挑 All-in 勝率助手",
            text="請點擊下方按鈕開啟一頁式勾選表單，記錄牌面與各街下注過程：",
            actions=[
                URIAction(label="開啟計算表單", uri=LIFF_URL)
            ]
        )
    )
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        line_bot_api.reply_message(
            ReplyMessageRequest(
                reply_token=event.reply_token,
                messages=[menu_msg]
            )
        )


def send_reply(reply_token, text):
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        line_bot_api.reply_message(
            ReplyMessageRequest(
                reply_token=reply_token,
                messages=[TextMessage(text=text)]
            )
        )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
