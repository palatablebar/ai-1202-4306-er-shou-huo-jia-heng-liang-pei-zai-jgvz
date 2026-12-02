"""梁对榜的双目标秩融合。

「贴近查询」与「给实际货重留余量」可能把不同的梁推到搭档第一名：前者看检索
证据分数，后者看整对（锚点与搭档取小）折减后承载相对请求货重的余量。直接
加权原始分会被量纲绑架（与 TRAP-50 同一类问题），因此每个目标先各自定名次，
再按 ``1 / (28 + rank)`` 求和。秩融合对分数缩放不变，且两个目标都不缺席。
"""

from decimal import Decimal

FUSION_SHIFT = 28


def fuse_rank_maps(ordered_keys):
    """``ordered_keys`` 为按某目标排好序的键序列，返回 ``键 -> 名次``。"""
    return {key: place for place, key in enumerate(ordered_keys, 1)}


def fusion_score(rank_a, rank_b):
    return round(1.0 / (FUSION_SHIFT + rank_a) + 1.0 / (FUSION_SHIFT + rank_b), 9)


def rank_partner_candidates(anchor_decision, partner_decisions, hit_by_key):
    """为一个查询锚点的合规搭档候选做双目标融合排序。

    返回按融合分降序（余量、键兜底）排列的候选字典；每个候选带两个目标名次、
    融合分与整对余量。调用方取第一个作为入选搭档。
    """
    anchor_extra = Decimal(anchor_decision.details['extra_capacity_kg'])
    anchor_spare = int(anchor_decision.details['spare_height_mm'])
    candidates = []
    for decision in partner_decisions:
        key = decision.hit.row['key']
        hit = hit_by_key.get(key)
        query_score = float(hit.score) if hit is not None else 0.0
        partner_extra = Decimal(decision.details['extra_capacity_kg'])
        pair_margin = min(anchor_extra, partner_extra)
        pair_spare = min(anchor_spare, int(decision.details['spare_height_mm']))
        candidates.append({
            'key': key,
            'decision': decision,
            'query_hit': hit is not None,
            'query_score': round(query_score, 6),
            'pair_load_margin_kg': str(pair_margin),
            'min_spare_height_mm': pair_spare,
        })

    relevance_order = sorted(candidates, key=lambda c: (-c['query_score'], c['key']))
    margin_order = sorted(candidates,
                          key=lambda c: (-Decimal(c['pair_load_margin_kg']),
                                         -c['min_spare_height_mm'], c['key']))
    rel_rank = fuse_rank_maps(c['key'] for c in relevance_order)
    margin_rank = fuse_rank_maps(c['key'] for c in margin_order)
    for candidate in candidates:
        candidate['ranks'] = {'query_affinity': rel_rank[candidate['key']],
                              'load_margin': margin_rank[candidate['key']]}
        candidate['score'] = fusion_score(candidate['ranks']['query_affinity'],
                                          candidate['ranks']['load_margin'])
    candidates.sort(key=lambda c: (-c['score'],
                                    -Decimal(c['pair_load_margin_kg']), c['key']))
    for place, candidate in enumerate(candidates, 1):
        candidate['selection_rank'] = place
    return candidates


def fuse_pair_ranks(pairs):
    """对现成的梁对记录做双目标秩融合排序（供榜单级排序与单元测试使用）。

    就地写入 ``ranks`` 与融合 ``score``，并按榜单顺序排序。确定性兜底依次为
    融合分降序、配对码、锚点键、搭档键。
    """
    if not pairs:
        return pairs
    relevance = {}
    rel_order = sorted(pairs, key=lambda item: (
        -float(item['query_affinity']), -float(item['partner_query_score']),
        item['pair_code'], item['anchor']['key'], item['partner']['key']))
    for place, item in enumerate(rel_order, 1):
        relevance[item['pair_id']] = place
    margin = {}
    margin_order = sorted(pairs, key=lambda item: (
        -Decimal(item['load_margin_kg']), -int(item['min_spare_height_mm']),
        item['pair_code'], item['anchor']['key'], item['partner']['key']))
    for place, item in enumerate(margin_order, 1):
        margin[item['pair_id']] = place
    for pair in pairs:
        pair['ranks'] = {'query_affinity': relevance[pair['pair_id']],
                         'load_margin': margin[pair['pair_id']]}
        pair['score'] = fusion_score(pair['ranks']['query_affinity'],
                                     pair['ranks']['load_margin'])
    pairs.sort(key=lambda item: (
        -item['score'], item['pair_code'], item['anchor']['key'], item['partner']['key']))
    for place, pair in enumerate(pairs, 1):
        pair['rank'] = place
    return pairs


def pair_capacity(components):
    """整对最低折减承载：取两个构件 ``supported_kg`` 的最小值。

    ``components`` 为 ``{构件键: Decision.details}`` 映射；返回
    ``(最低承载 Decimal, 限制构件键)``。
    """
    supported = {key: Decimal(details['supported_kg'])
                 for key, details in components.items()}
    limiting = min(supported, key=lambda key: (supported[key], key))
    return supported[limiting], limiting
