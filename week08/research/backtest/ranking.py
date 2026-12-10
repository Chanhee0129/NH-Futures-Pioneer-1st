"""Replay existing title-only responses. No API or model evaluation is performed."""
from .common import FROZEN, np, pd
import json


def validate_response(value):
    return (isinstance(value, dict)
            and set(value) == {'has_mechanism', 'strength', 'sign', 'reason'}
            and type(value['has_mechanism']) is bool
            and value['strength'] in ['none', 'low', 'medium', 'high']
            and value['sign'] in ['positive', 'negative']
            and isinstance(value['reason'], str) and bool(value['reason'].strip()))


def load_responses(candidates):
    template = (FROZEN / 'FIGURE3_PROMPT_VERBATIM.txt').read_text(encoding='utf-8')
    rows = [json.loads(s) for s in (FROZEN / 'LLM_RESPONSES.jsonl').read_text(encoding='utf-8').splitlines()]
    result = {}
    for r in rows:
        key = r['leader'], r['follower']
        assert key not in result, 'Duplicate directed input'
        pair = candidates[candidates.leader.eq(key[0]) & candidates.follower.eq(key[1])].iloc[0]
        expected = template.replace('{Leader Event Title}', pair.leader_title).replace('{Follower Event Title}', pair.follower_title)
        assert r['request']['input'] == expected, 'Cache title/prompt mismatch'
        assert r['actual_model'] == r['request']['model'] == 'gpt-5-nano-2025-08-07'
        assert r['request']['reasoning'] == {'effort': 'minimal'}
        assert r['request']['max_output_tokens'] == 2048
        assert validate_response(r['parsed']), 'Invalid response: never invent a fallback rating'
        result[key] = r
    return result


def run(candidates, windows):
    ratings = load_responses(candidates)
    active = set(windows[windows.active].window)
    records = []
    for w in windows.to_dict('records'):
        for r in candidates[candidates.window.eq(w['window'])].to_dict('records'):
            response = ratings.get((r['leader'], r['follower']))
            if w['active'] and response is None:
                raise ValueError('Unrated active pair; this offline replay cannot call an LLM')
            x = response['parsed'] if response else None
            r['score'] = (0 if not x['has_mechanism'] else {'none': 0, 'low': 1, 'medium': 2, 'high': 3}[x['strength']]) if x else None
            r['llm_sign'] = (r['co_movement'] if not x['has_mechanism'] else 1 if x['sign'] == 'positive' else -1) if x else None
            r['selected_S'] = bool(w['active'] and r['rank'] <= w['M'])
            r['active_window'] = w['active']
            r['historical_LLM_verified'] = False
            r['llm_generated_at'] = response['requested_at'] if response else None
            records.append(r)
    ranks = pd.DataFrame(records)
    ranks['hybrid_rank'] = np.nan
    ranks['selected_H'] = False
    for w in active:
        g = ranks[ranks.window.eq(w)].sort_values(['score', 'rank', 'leader', 'follower', 'lag'], ascending=[False, True, True, True, True])
        ranks.loc[g.index, 'hybrid_rank'] = np.arange(1, len(g) + 1)
        m = int(windows.set_index('window').loc[w, 'M'])
        ranks.loc[g.index[:m], 'selected_H'] = True
    return ranks
