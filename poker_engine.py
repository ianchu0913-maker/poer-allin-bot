import random
from treys import Card, Evaluator, Deck

evaluator = Evaluator()


def parse_card(c_str: str):
    """將 'As' / 'Th' 轉換為 treys 的 Card 整數格式"""
    c_str = c_str.strip()
    rank = c_str[0].upper()
    suit = c_str[1].lower()
    return Card.new(f"{rank}{suit}")


def expand_combo_to_hands(hand_class: str):
    """
    將起手牌分類（如 'AA', 'AKs', 'AKo'）展開為具體的兩張牌組合清單
    例如 'AKs' -> [('As','Ks'), ('Ah','Kh'), ('Ad','Kd'), ('Ac','Kc')]
    """
    suits = ["s", "h", "d", "c"]
    if len(hand_class) == 2:
        r = hand_class[0]
        return [(f"{r}{suits[i]}", f"{r}{suits[j]}") for i in range(4) for j in range(i + 1, 4)]
    r1, r2, kind = hand_class[0], hand_class[1], hand_class[2]
    if kind == "s":
        return [(f"{r1}{s}", f"{r2}{s}") for s in suits]
    return [(f"{r1}{s1}", f"{r2}{s2}") for s1 in suits for s2 in suits if s1 != s2]


def analyze_action_impact(base_vpip: float, action_context: str):
    """
    分析表單勾選的雙方下注過程，動態調整對手的起手牌範圍比例 (VPIP%)
    並回傳淺白易懂的中文影響說明清單。
    """
    if not action_context or action_context.strip() in ["無", "none", ""]:
        return base_vpip, ["未勾選下注過程，直接採用對手類型的基礎範圍。"]

    multiplier = 1.0
    notes = []

    # --- 1. 翻前階段 (Preflop) ---
    if "對方:all in" in action_context and "[翻前]" in action_context:
        multiplier *= 0.22
        notes.append("對手翻前直接 All-in → 範圍大幅縮窄至超強對子與大高張 (約 ×0.22)")
    elif "對方:4-bet 27-30BB" in action_context or "對方:4-bet 20BB" in action_context:
        multiplier *= 0.26
        notes.append("對手翻前 4-bet → 高度收窄至頂尖強牌 (AA/KK/QQ/AK 等，約 ×0.26)")
    elif "對方:3-bet >15BB" in action_context:
        multiplier *= 0.36
        notes.append("對手翻前 3-bet >15BB → 大尺度再加注，明顯排除弱牌 (約 ×0.36)")
    elif "對方:3-bet 9BB" in action_context:
        multiplier *= 0.52
        notes.append("對手翻前 3-bet 9BB → 標準再加注，收緊至中高強牌 (約 ×0.52)")
    elif "對方:raise 2-3BB" in action_context:
        multiplier *= 0.85
        notes.append("對手翻前開池加注 → 排除最差的邊緣弱牌 (約 ×0.85)")
    elif "對方:雙方limp" in action_context:
        multiplier *= 1.15
        notes.append("雙方 Limp 溜入 → 對手範圍較寬且偏弱，含大量投機牌 (約 ×1.15)")

    # --- 2. 翻後激進行動 (Flop / Turn / River) ---
    if "對方:check-raise 3*raise" in action_context:
        multiplier *= 0.42
        notes.append("對手 Check-Raise 3倍 → 通常是暗三條/兩對等強價值牌或強聽牌 (約 ×0.42)")
    elif "對方:raise 3*bet" in action_context:
        multiplier *= 0.48
        notes.append("對手翻後直接加注 3倍 → 牌力大幅濃縮，偏向強牌與極化詐唬 (約 ×0.48)")

    if "對方:bet >1.5pot" in action_context:
        multiplier *= 0.50
        notes.append("對手超池下注 (>1.5 pot) → 極化尺度，強價值牌比例大增 (約 ×0.50)")
    elif "對方:bet 100%pot" in action_context:
        multiplier *= 0.62
        notes.append("對手滿池下注 (100% pot) → 範圍明顯偏向中高牌力 (約 ×0.62)")
    elif "對方:bet 2/3pot" in action_context:
        multiplier *= 0.72
        notes.append("對手重注 (2/3 pot) → 淘汰部分空氣牌，範圍收緊 (約 ×0.72)")
    elif "對方:bet 1/2pot" in action_context:
        multiplier *= 0.82
        notes.append("對手中等下注 (1/2 pot) → 排除完全沒中牌的弱組合 (約 ×0.82)")
    elif "對方:bet 1/3pot" in action_context:
        multiplier *= 0.92
        notes.append("對手小尺度試探 (1/3 pot) → 範圍仍較寬，微幅收緊 (約 ×0.92)")

    if "對方:all in" in action_context and "[翻前]" not in action_context:
        multiplier *= 0.55
        notes.append("對手翻後 All-in → 最終壓制性範圍，進一步篩除邊緣牌 (約 ×0.55)")

    # --- 3. 位置與被動訊號 ---
    if "我方:後位優勢" in action_context:
        notes.append("我方具備後位優勢 → 資訊量較多，有利於評估對手範圍。")
    elif "對方:後位優勢" in action_context:
        multiplier = min(1.2, multiplier * 1.08)
        notes.append("對手具備後位優勢 → 偷雞與寬範圍進攻頻率可能略高 (約 ×1.08)")

    if not notes:
        notes.append("雙方以過牌/跟注為主，未出現明顯收窄範圍的激進加注。")

    # 限制最終 VPIP 落在合理區間 (3% ~ 95%)
    adjusted_vpip = max(3.0, min(95.0, round(base_vpip * multiplier, 1)))
    return adjusted_vpip, notes


def calculate_allin_ev(
    hero_cards_str,
    board_cards_str,
    pot_size: float,
    call_amount: float,
    hero_stack: float,
    villain_stack: float,
    vpip_pct: int,
    flop_rate: int,
    flop_win_rate: int,
    action_context: str,
    ranked_hands: list,
    iterations: int = 2000
):
    try:
        hero_cards = [parse_card(c) for c in hero_cards_str]
        board_cards = [parse_card(c) for c in board_cards_str] if board_cards_str else []

        used_cards = set(hero_cards + board_cards)
        if len(used_cards) != len(hero_cards) + len(board_cards):
            return {"error": "手牌與公共牌中有重複的撲克牌，請重新確認！"}

        # 1. 根據勾選的下注過程，動態調整對手的起手牌範圍比例
        adjusted_vpip, impact_notes = analyze_action_impact(float(vpip_pct), action_context)

        # 2. 依照調整後的 VPIP% 選出前 X% 的起手牌
        top_n = max(2, int(round(len(ranked_hands) * (adjusted_vpip / 100.0))))
        selected_classes = ranked_hands[:top_n]

        villain_combos = []
        for hc in selected_classes:
            for c1_str, c2_str in expand_combo_to_hands(hc):
                c1, c2 = parse_card(c1_str), parse_card(c2_str)
                if c1 not in used_cards and c2 not in used_cards:
                    villain_combos.append((c1, c2))

        if not villain_combos:
            return {"error": "對手範圍篩選後無可用手牌組合，請調整參數再試。"}

        # 3. 蒙地卡羅模擬計算勝率 (Equity)
        wins = 0.0
        missing_board = 5 - len(board_cards)
        base_deck = [c for c in Deck.GetFullDeck() if c not in used_cards]

        for _ in range(iterations):
            v_hand = random.choice(villain_combos)
            remaining = [c for c in base_deck if c != v_hand[0] and c != v_hand[1]]
            sim_board = board_cards + random.sample(remaining, missing_board)

            hero_score = evaluator.evaluate(sim_board, hero_cards)
            villain_score = evaluator.evaluate(sim_board, list(v_hand))

            # treys 分數越低代表牌型越大
            if hero_score < villain_score:
                wins += 1.0
            elif hero_score == villain_score:
                wins += 0.5

        equity = (wins / iterations) * 100.0

        # 4. 計算有效跟注、底池賠率與 EV
        effective_call = min(call_amount, hero_stack, villain_stack)
        total_pot_after_call = pot_size + effective_call
        pot_odds = (effective_call / total_pot_after_call) * 100.0 if total_pot_after_call > 0 else 0.0

        win_prob = equity / 100.0
        ev = (win_prob * pot_size) - ((1.0 - win_prob) * effective_call)

        if ev > 0.5:
            decision = "建議跟注 (CALL) — 長期正期望值 (+EV)"
        elif ev < -0.5:
            decision = "建議棄牌 (FOLD) — 長期負期望值 (-EV)"
        else:
            decision = "邊緣決策 (CLOSE) — 期望值接近打平"

        return {
            "equity": round(equity, 2),
            "pot_odds": round(pot_odds, 2),
            "ev": round(ev, 2),
            "effective_call": round(effective_call, 2),
            "decision": decision,
            "combo_count": len(villain_combos),
            "base_vpip": round(float(vpip_pct), 1),
            "adjusted_vpip": adjusted_vpip,
            "impact_notes": impact_notes
        }

    except Exception as e:
        return {"error": str(e)}
