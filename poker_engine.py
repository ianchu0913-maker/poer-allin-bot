import random
from treys import Card, Evaluator, Deck

evaluator = Evaluator()

RANKS = "AKQJT98765432"
SUITS = ["s", "h", "d", "c"]

def expand_hand_combo(hand_code):
    """將 'AKs', 'QQ', 'T9o' 展開成具體的兩張牌組合"""
    combos = []
    r1, r2 = hand_code[0], hand_code[1]
    if len(hand_code) == 2:  # 口袋對
        for i in range(4):
            for j in range(i + 1, 4):
                combos.append([r1 + SUITS[i], r2 + SUITS[j]])
    elif hand_code[2] == "s":  # 同花
        for s in SUITS:
            combos.append([r1 + s, r2 + s])
    else:  # 不同花
        for s1 in SUITS:
            for s2 in SUITS:
                if s1 != s2:
                    combos.append([r1 + s1, r2 + s2])
    return combos

def build_opponent_range(ranked_hands, vpip_pct, action_context):
    """
    依據對手入池率(VPIP)與牌局行動過程，動態調整對手 All-in 範圍比例
    """
    effective_pct = vpip_pct
    if "3-Bet" in action_context or "加注" in action_context:
        effective_pct = max(6, vpip_pct * 0.45)
    elif "聽牌" in action_context or "半詐唬" in action_context:
        effective_pct = min(65, vpip_pct * 1.15)

    num_hands = max(3, int(len(ranked_hands) * (effective_pct / 100.0)))
    selected_codes = ranked_hands[:num_hands]

    all_combos = []
    for code in selected_codes:
        all_combos.extend(expand_hand_combo(code))
    return all_combos

def calculate_allin_ev(
    hero_cards_str,
    board_cards_str,
    pot_size,
    call_amount,
    hero_stack,
    villain_stack,
    vpip_pct,
    flop_rate,
    flop_win_rate,
    action_context,
    ranked_hands,
    iterations=4000
):
    """
    蒙地卡羅模擬計算單挑面對 All-in 的勝率、底池賠率與期望值(EV)
    """
    hero_cards = [Card.new(c) for c in hero_cards_str]
    board_cards = [Card.new(c) for c in board_cards_str]
    dead_cards = set(hero_cards + board_cards)

    # 有效跟注金額不超過雙方有效後手
    effective_call = min(call_amount, hero_stack, villain_stack)
    total_pot_after_call = pot_size + effective_call
    pot_odds = (effective_call / total_pot_after_call) * 100 if total_pot_after_call > 0 else 0

    raw_combos = build_opponent_range(ranked_hands, vpip_pct, action_context)
    valid_villain_combos = []
    for c1_str, c2_str in raw_combos:
        c1, c2 = Card.new(c1_str), Card.new(c2_str)
        if c1 not in dead_cards and c2 not in dead_cards:
            valid_villain_combos.append([c1, c2])

    if not valid_villain_combos:
        return {"error": "對手可用手牌範圍為空，請檢查輸入的牌面是否重複。"}

    wins = 0
    ties = 0
    cards_needed = 5 - len(board_cards)

    full_deck = Deck.GetFullDeck()
    available_deck = [c for c in full_deck if c not in dead_cards]

    for _ in range(iterations):
        v_hand = random.choice(valid_villain_combos)
        sim_deck = [c for c in available_deck if c not in v_hand]
        runout = random.sample(sim_deck, cards_needed)
        full_board = board_cards + runout

        hero_score = evaluator.evaluate(full_board, hero_cards)
        villain_score = evaluator.evaluate(full_board, v_hand)

        # treys 分數越低代表牌型越大
        if hero_score < villain_score:
            wins += 1
        elif hero_score == villain_score:
            ties += 1

    raw_equity = ((wins + ties * 0.5) / iterations) * 100

    # 結合對手翻牌率與翻牌勝率做微調修正
    aggression_factor = (flop_win_rate - 50) * 0.08
    adjusted_equity = max(1.0, min(99.0, raw_equity - aggression_factor))

    # 計算跟注期望值 EV = (勝率 * 贏得總底池) - (敗率 * 跟注成本)
    win_prob = adjusted_equity / 100.0
    ev = (win_prob * pot_size) - ((1 - win_prob) * effective_call)

    decision = "✅ 建議跟注 (CALL)" if ev > 0 else "❌ 建議棄牌 (FOLD)"

    return {
        "equity": round(adjusted_equity, 2),
        "raw_equity": round(raw_equity, 2),
        "pot_odds": round(pot_odds, 2),
        "effective_call": round(effective_call, 1),
        "ev": round(ev, 2),
        "decision": decision,
        "combo_count": len(valid_villain_combos)
    }
