import os
from flask import Flask, request, abort, render_template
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

SUITS = [("♠ 黑桃", "s"), ("♥ 紅心", "h"), ("♦ 方塊", "d"), ("♣ 梅花", "c")]
SUIT_SYMBOLS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
RANKS = ["A", "K", "Q", "J", "T", "9", "8", "7", "6", "5", "4", "3", "2"]


def make_suit_quick_reply():
    items = [
        QuickReplyItem(action=MessageAction(label=label, text=f"SUIT:{code}"))
        for label, code in SUITS
    ]
    return QuickReply(items=items)


def make_rank_quick_reply(suit_code):
    sym = SUIT_SYMBOLS[suit_code]
    items = [
        QuickReplyItem(action=MessageAction(label=f"{sym}{r}", text=f"RANK:{r}"))
        for r in RANKS
    ]
    return QuickReply(items=items)


def make_stack_quick_reply():
    presets = ["50", "100", "150", "200", "300", "500"]
    items = [QuickReplyItem(action=MessageAction(label=p, text=p)) for p in presets]
    return QuickReply(items=items)


def make_street_quick_reply():
    streets = [
        ("翻牌前 (無公牌)", "STREET:0"),
        ("翻牌圈 (選3張公牌)", "STREET:3"),
        ("轉牌圈 (選4張公牌)", "STREET:4"),
    ]
    items = [QuickReplyItem(action=MessageAction(label=l, text=t)) for l, t in streets]
    return QuickReply(items=items)


def make_pot_quick_reply():
    presets = ["10", "20", "30", "50", "80", "100", "150", "200"]
    items = [QuickReplyItem(action=MessageAction(label=p, text=p)) for p in presets]
    return QuickReply(items=items)


def make_archetype_quick_reply():
    items = [
        QuickReplyItem(action=MessageAction(label=name, text=f"TYPE:{name}"))
        for name in POKER_DATA["archetypes"].keys()
    ]
    return QuickReply(items=items)


def make_allin_quick_reply():
    presets = ["30", "50", "80", "100", "150", "200"]
    items = [QuickReplyItem(action=MessageAction(label=p, text=p)) for p in presets]
    return QuickReply(items=items)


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
    user_id = event.source.user_id
    text = event.message.text.strip()

    # --- 接收 LIFF 一頁式表單送來的完整牌局與下注過程 ---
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

        report = (
            f"📊【單挑 All-in 勝率與 EV 報告】\n"
            f"━━━━━━━━━━━━━━\n"
            f"🃏 你的手牌：{format_cards_pretty(hero)}\n"
            f"🎴 公共牌面：{format_cards_pretty(board)}\n"
            f"💰 底池 / 後手 / All-in：{pot} / {h_stack} / {call_amt}\n"
            f"👤 對手數據：VPIP {vpip}% / 翻牌率 {f_rate}% / 翻牌勝率 {f_win}%\n"
            f"⚡ 行動過程：{action_hist}\n"
            f"━━━━━━━━━━━━━━\n"
            f"📈 預估勝率 (Equity)：{res['equity']}%\n"
            f"⚖️ 所需底池賠率：{res['pot_odds']}%\n"
            f"💵 跟注期望值 (EV)：{res['ev']:+.2f}\n"
            f"🎯 最終建議：{res['decision']}"
        )
        send_reply(event.reply_token, report)
        return

    # --- 傳統聊天室按鍵流程（保留作為備用） ---
    if text in ["開始", "計算", "start", "重設", "嗨", "你好"] or user_id not in USER_SESSIONS:
        USER_SESSIONS[user_id] = {
            "step": "hero_suit",
            "hero": [],
            "board": [],
            "board_target": 0,
            "pending_suit": None
        }
        send_reply(
            event.reply_token,
            "♠️【單挑 All-in 勝率決策助手】♥️\n\n"
            "步驟 1/6：請點選「你的第 1 張手牌」花色：",
            make_suit_quick_reply()
        )
        return

    session = USER_SESSIONS[user_id]
    step = session["step"]

    if step == "hero_suit":
        if not text.startswith("SUIT:"):
            send_reply(event.reply_token, "請點擊下方按鈕選擇花色：", make_suit_quick_reply())
            return
        suit = text.split(":")[1]
        session["pending_suit"] = suit
        session["step"] = "hero_rank"
        card_idx = len(session["hero"]) + 1
        send_reply(
            event.reply_token,
            f"請點選「第 {card_idx} 張手牌」點數 ({SUIT_SYMBOLS[suit]})：",
            make_rank_quick_reply(suit)
        )
        return

    if step == "hero_rank":
        if not text.startswith("RANK:"):
            send_reply(event.reply_token, "請點擊下方按鈕選擇點數：", make_rank_quick_reply(session["pending_suit"]))
            return
        rank = text.split(":")[1]
        card = f"{rank}{session['pending_suit']}"
        if card in session["hero"]:
            send_reply(event.reply_token, "這張牌已經選過了喔！請重選這張牌的花色：", make_suit_quick_reply())
            session["step"] = "hero_suit"
            return

        session["hero"].append(card)
        if len(session["hero"]) < 2:
            session["step"] = "hero_suit"
            send_reply(
                event.reply_token,
                f"已選：{format_cards_pretty(session['hero'])}\n\n"
                "請點選「你的第 2 張手牌」花色：",
                make_suit_quick_reply()
            )
        else:
            session["step"] = "hero_stack"
            send_reply(
                event.reply_token,
                f"✅ 你的手牌：{format_cards_pretty(session['hero'])}\n\n"
                "步驟 2/6：請點選或直接輸入「你的後手籌碼」金額：",
                make_stack_quick_reply()
            )
        return

    if step == "hero_stack":
        try:
            val = float(text)
            if val <= 0:
                raise ValueError
            session["hero_stack"] = val
        except ValueError:
            send_reply(event.reply_token, "請輸入大於 0 的數字（或點擊下方按鈕）：", make_stack_quick_reply())
            return

        session["step"] = "street"
        send_reply(
            event.reply_token,
            f"✅ 你的後手：{session['hero_stack']}\n\n"
            "步驟 3/6：請選擇目前的「牌局進度」：",
            make_street_quick_reply()
        )
        return

    if step == "street":
        if not text.startswith("STREET:"):
            send_reply(event.reply_token, "請點擊下方按鈕選擇牌局進度：", make_street_quick_reply())
            return
        target = int(text.split(":")[1])
        session["board_target"] = target
        session["board"] = []

        if target == 0:
            session["step"] = "pot"
            send_reply(
                event.reply_token,
                "✅ 牌局進度：翻牌前 (無公牌)\n\n"
                "步驟 4/6：請點選或輸入目前「底池金額」：",
                make_pot_quick_reply()
            )
        else:
            session["step"] = "board_suit"
            send_reply(
                event.reply_token,
                f"請點選「第 1 張公牌」花色（共需選 {target} 張）：",
                make_suit_quick_reply()
            )
        return

    if step == "board_suit":
        if not text.startswith("SUIT:"):
            send_reply(event.reply_token, "請點擊下方按鈕選擇公牌花色：", make_suit_quick_reply())
            return
        suit = text.split(":")[1]
        session["pending_suit"] = suit
        session["step"] = "board_rank"
        idx = len(session["board"]) + 1
        send_reply(
            event.reply_token,
            f"請點選「第 {idx} 張公牌」點數 ({SUIT_SYMBOLS[suit]})：",
            make_rank_quick_reply(suit)
        )
        return

    if step == "board_rank":
        if not text.startswith("RANK:"):
            send_reply(event.reply_token, "請點擊下方按鈕選擇點數：", make_rank_quick_reply(session["pending_suit"]))
            return
        rank = text.split(":")[1]
        card = f"{rank}{session['pending_suit']}"
        if card in session["hero"] or card in session["board"]:
            send_reply(event.reply_token, "這張牌已經在手牌或公牌出現過囉！請重選這張公牌花色：", make_suit_quick_reply())
            session["step"] = "board_suit"
            return

        session["board"].append(card)
        if len(session["board"]) < session["board_target"]:
            session["step"] = "board_suit"
            idx = len(session["board"]) + 1
            send_reply(
                event.reply_token,
                f"目前公牌：{format_cards_pretty(session['board'])}\n"
                f"請點選「第 {idx} 張公牌」花色：",
                make_suit_quick_reply()
            )
        else:
            session["step"] = "pot"
            send_reply(
                event.reply_token,
                f"✅ 公牌完成：{format_cards_pretty(session['board'])}\n\n"
                "步驟 4/6：請點選或輸入目前「底池金額」：",
                make_pot_quick_reply()
            )
        return

    if step == "pot":
        try:
            val = float(text)
            if val <= 0:
                raise ValueError
            session["pot"] = val
        except ValueError:
            send_reply(event.reply_token, "請輸入大於 0 的底池金額（或點擊下方按鈕）：", make_pot_quick_reply())
            return

        session["step"] = "archetype"
        send_reply(
            event.reply_token,
            f"✅ 底池金額：{session['pot']}\n\n"
            "步驟 5/6：請點選「對手類型」（自動帶入入池率/翻牌率基準），"
            "或直接輸入三個數字（入池率 翻牌率 翻牌勝率，例如 25 65 52）：",
            make_archetype_quick_reply()
        )
        return

    if step == "archetype":
        if text.startswith("TYPE:"):
            arch_name = text.replace("TYPE:", "")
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
                send_reply(event.reply_token, "格式不符喔！請點選下方按鈕，或輸入三個數字（如 25 65 52）：", make_archetype_quick_reply())
                return

        session["step"] = "allin"
        send_reply(
            event.reply_token,
            f"✅ 對手模型：{session['arch_label']} (VPIP {session['vpip']}%)\n\n"
            "步驟 6/6：最後請點選或直接輸入「對手 All-in 金額」：",
            make_allin_quick_reply()
        )
        return

    if step == "allin":
        try:
            call_amt = float(text)
            if call_amt <= 0:
                raise ValueError
        except ValueError:
            send_reply(event.reply_token, "請輸入大於 0 的 All-in 金額（或點擊下方按鈕）：", make_allin_quick_reply())
            return

        action_label = "翻前推光" if not session["board"] else "翻後全下"

        res = calculate_allin_ev(
            hero_cards_str=session["hero"],
            board_cards_str=session["board"],
            pot_size=session["pot"],
            call_amount=call_amt,
            hero_stack=session["hero_stack"],
            villain_stack=call_amt,
            vpip_pct=session["vpip"],
            flop_rate=session["flop_rate"],
            flop_win_rate=session["flop_win"],
            action_context=action_label,
            ranked_hands=POKER_DATA["ranked_hands"]
        )

        if "error" in res:
            send_reply(event.reply_token, f"⚠️ 計算錯誤：{res['error']}\n請輸入「開始」重試。")
            USER_SESSIONS.pop(user_id, None)
            return

        report = (
            f"📊【單挑 All-in 勝率與 EV 報告】\n"
            f"━━━━━━━━━━━━━━\n"
            f"🃏 你的手牌：{format_cards_pretty(session['hero'])}\n"
            f"💰 你的後手：{session['hero_stack']}\n"
            f"🎴 公共牌面：{format_cards_pretty(session['board'])}\n"
            f"🏆 當前底池：{session['pot']}\n"
            f"👤 對手模型：{session['arch_label']} (VPIP {session['vpip']}% / 範圍 {res['combo_count']} 組合)\n"
            f"🔥 對手 All-in：{call_amt} (有效跟注 {res['effective_call']})\n"
            f"━━━━━━━━━━━━━━\n"
            f"📈 預估勝率 (Equity)：{res['equity']}%\n"
            f"⚖️ 所需底池賠率：{res['pot_odds']}%\n"
            f"💵 跟注期望值 (EV)：{res['ev']:+.2f}\n"
            f"🎯 最終建議：{res['decision']}\n"
            f"━━━━━━━━━━━━━━\n"
            f"輸入「開始」進行下一局分析！"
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
