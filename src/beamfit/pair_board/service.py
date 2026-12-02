"""把检索/裁决结果装配成可成对领用的梁件榜。

本模块是纯装配层：不写库、不做版本推进；所有输入都来自同一次请求、同一个
版号快照（``Desk.respond`` 在一个写事务内完成 M3→M7→M8）。

榜单以 M5 放行的查询命中梁为**锚点**。锚点按目录认证配对码
（``fields.pairing``，即配对关系本身）扩展同组全部可见梁；同码但安装规格
不合的梁由与 M5 相同的裁决规则拒绝并作为阻断依据，规格口径与
``rack_editions.reconcile.paired_safety_limits`` 的安全分组一致。随后用双目标
秩融合选出最佳搭档（搭档级融合）；所有梁对 offer 再按「查询贴近度 / 整对
货重余量」做一次秩融合生成榜位（榜单级融合）。凑不出合规搭档的锚点记为
孤梁（``PAIR_BLOCKED``），不进入可发放榜单。
"""

from dataclasses import replace
from decimal import Decimal
from collections import defaultdict

from ..load_postings.contracts import Hit, visible_listing
from ..upright_fit.contracts import BayMeasure
from ..upright_fit.fit_rules import evaluate, upright_dimensions
from ..primitives import Problem
from .ranking import fuse_pair_ranks, pair_capacity, rank_partner_candidates

# 榜单条目处置原因（业务裁决口径，全部为稳定字符串）。
PAIR_READY = 'PAIR_COMPLETE_FITS'
PAIR_BLOCKED_UNAVAILABLE = 'PAIR_PARTNER_UNAVAILABLE'
PAIR_BLOCKED_MISSING = 'PAIR_PARTNER_MISSING'
PAIR_BLOCKED_LOAD = 'PAIR_LOAD_INSUFFICIENT'
PAIR_BLOCKED_FIT = 'PAIR_PARTNER_INCOMPATIBLE'
PAIR_BLOCKED_UNVERIFIED = 'PAIR_PARTNER_UNVERIFIED'

# M5 拒绝原因 → 梁对阻断原因。
_PARTNER_REASON_MAP = {
    'DERATED_LOAD_INSUFFICIENT': PAIR_BLOCKED_LOAD,
    'UPRIGHT_DOES_NOT_MATCH': PAIR_BLOCKED_FIT,
    'CONDITION_OR_PAIR_UNVERIFIED': PAIR_BLOCKED_UNVERIFIED,
}


def group_key(row):
    fields = row['fields']
    return fields['maker'], int(fields['step_mm']), int(fields['holes']), fields['pairing']


def pair_code_of(row):
    return row['fields'].get('pairing')


def group_view(key):
    maker, step, hooks, code = key
    return {'maker': maker, 'step_mm': step, 'holes': hooks, 'pairing': code}


def empty_pair_board(limit):
    return {
        'status': 'insufficient_evidence',
        'limit': int(limit),
        'ranking': {'method': 'dual_objective_rank_fusion', 'formula': '1/(28+rank)',
                    'objectives': ['query_affinity', 'load_margin']},
        'rows': [], 'pairs': [],
        'blocked': [], 'rejected': [],
        'metrics': {'seed_anchors': 0, 'seed_groups': 0, 'visible_group_components': 0,
                    'compliant_group_components': 0, 'partner_candidates': 0,
                    'pair_entries': 0, 'ranked_pairs': 0, 'issued_pairs': 0,
                    'omitted_pairs': 0, 'orphan_beams': 0,
                    'pair_group_expansions': 0, 'partner_recalls': 0,
                    'selected_group_partners': 0},
        'recall_paths': {},
        'versions': {},
    }


def component_projection(decision, hit, *, query_hit):
    """把一个已裁决构件投影为榜单里的梁件视图。"""
    row = decision.hit.row
    details = dict(decision.details)
    if query_hit and hit is not None and hit.routes:
        sources, matched = list(hit.routes), list(hit.overlap)
        query_score = round(float(hit.score), 6)
        channel = 'query'
    else:
        sources, matched = ['pair-group'], []
        query_score = 0.0
        channel = 'pair_group'
    return {
        'key': row['key'], 'revision': row['revision'], 'label': row['label'],
        'group': row['group'], 'pairing': row['fields'].get('pairing'),
        'reason': decision.reason, 'recall_channel': channel,
        'query_score': query_score, 'sources': sources, 'matched': matched,
        'details': details,
    }


def _visibility_cause(row, actor, at, signal):
    """对一条「在版但对当前请求不可见」的梁给出可对账的原因。"""
    if row['market'] != actor.market:
        return 'foreign_market'
    if not row['opens'] <= at < row['closes']:
        return 'not_yet_open' if at < row['opens'] else 'expired'
    if signal is not None and signal.blocked:
        return 'service_blocked'
    if signal is not None and signal.audience is not None and not actor.permits(signal.audience):
        return 'authorization_narrowed'
    if not row['audience'] or not actor.permits(row['audience']):
        return 'audience_restricted'
    if signal is not None and signal.audience == ():
        return 'access_scope_empty'
    return 'not_visible'


def _diagnose_orphan(seed_decision, code, groups, edition_rows,
                     withheld_by_key, frame, live, requirements):
    """解释一根命中梁为何凑不成可发放梁对。分组键是认证配对码。"""
    seed_key = seed_decision.hit.row['key']
    other_visible = [row for row in groups.get(code, ()) if row['key'] != seed_key]

    # 1) 同组有可见搭档，但业务裁决不通过 —— 保留最关键的数值依据。
    blockers = [(row, withheld_by_key[row['key']]) for row in other_visible
                if row['key'] in withheld_by_key]
    if blockers:
        load_block = next((item for item in blockers
                           if item[1].reason == 'DERATED_LOAD_INSUFFICIENT'), None)
        row, verdict = load_block or blockers[0]
        reason = _PARTNER_REASON_MAP.get(verdict.reason, PAIR_BLOCKED_FIT)
        evidence = {'blocking_component': row['key'], 'partner_reason': verdict.reason,
                    'required_load_kg': requirements.load_kg}
        if verdict.details.get('supported_kg') is not None:
            evidence['partner_supported_kg'] = verdict.details['supported_kg']
        return reason, evidence

    # 2) 目录里有同配对码梁，但在请求时刻/身份下不可售（停用、授权收窄、窗口、市场）。
    in_catalog = [row for row in edition_rows.values() if pair_code_of(row) == code]
    visible_keys = {row['key'] for row in groups.get(code, ())}
    unavailable = []
    for row in sorted(in_catalog, key=lambda item: item['key']):
        if row['key'] == seed_key or row['key'] in visible_keys:
            continue
        signal = live.states.get(row['key'])
        unavailable.append({'key': row['key'], 'revision': row['revision'],
                            'cause': _visibility_cause(row, frame.actor, frame.at, signal)})
    if unavailable:
        return PAIR_BLOCKED_UNAVAILABLE, {'unavailable_components': unavailable}

    # 3) 认证配对组里只有这一根梁（搭档从未入库或已被撤版移出当前快照）。
    return PAIR_BLOCKED_MISSING, {'pair_group_size': len(in_catalog)}


def build_pair_board(frame, terms, edition, live, retrieval, policy):
    if terms.edition != retrieval.edition or policy.edition != retrieval.edition \
            or terms.stamp != retrieval.stamp:
        raise Problem('PAIR_BOARD_VERSION_CHANGED', status=409)
    requirements = BayMeasure.read(terms.facts)

    hit_by_key = {hit.row['key']: hit for hit in retrieval.hits}
    query_hit_keys = set(hit_by_key)

    # 当前请求身份与时刻下可见的全部在版梁（与 M4 同一可见性谓词），按认证
    # 配对码索引；规格兼容性留给 M5 同一套裁决规则。
    visible_rows = [row for _, row in sorted(edition.rows.items())
                    if visible_listing(row, frame.actor, frame.at,
                                       live.states.get(row['key']))]
    groups = defaultdict(list)
    for row in visible_rows:
        code = pair_code_of(row)
        if code:
            groups[code].append(row)
    for members in groups.values():
        members.sort(key=lambda row: row['key'])

    # 锚点 = M5 已放行的检索命中梁；policy.allowed 已按业务余量/净空/键排序。
    anchor_decisions = tuple(policy.allowed)
    allowed_by_key = {decision.hit.row['key']: decision for decision in anchor_decisions}
    withheld_by_key = {decision.hit.row['key']: decision for decision in policy.withheld}
    seed_codes = sorted({pair_code_of(decision.hit.row) for decision in anchor_decisions})
    seed_code_set = set(seed_codes)

    # 配对分组扩展通道：把种子配对码组里检索路径未召回的可见梁拉进来，用与 M5
    # 完全相同的裁决规则判定，保证搭档合规口径与锚点一致。
    expansion_hits = []
    expanded_allowed_keys = set()
    for code in seed_codes:
        for row in groups.get(code, ()):
            if row['key'] not in query_hit_keys:
                expansion_hits.append(Hit(row=row, score=0.0, routes=(), overlap=(),
                                          edition=edition.number))
    if expansion_hits:
        expanded_verdicts = evaluate(expansion_hits, requirements, frame, live.states, terms)
        for decision in expanded_verdicts:
            if decision.eligible:
                enriched = replace(decision, details={
                    **decision.details,
                    **upright_dimensions(decision.hit, requirements, frame)})
                allowed_by_key[decision.hit.row['key']] = enriched
                expanded_allowed_keys.add(decision.hit.row['key'])
            else:
                withheld_by_key[decision.hit.row['key']] = decision

    ready_entries = []
    blocked = []
    partner_candidate_total = 0
    selected_group_partners = 0

    for anchor_decision in anchor_decisions:
        anchor_key = anchor_decision.hit.row['key']
        anchor_row = anchor_decision.hit.row
        code = pair_code_of(anchor_row)
        gauge = group_view(group_key(anchor_row))
        partner_decisions = [allowed_by_key[row['key']]
                             for row in groups.get(code, ())
                             if row['key'] != anchor_key and row['key'] in allowed_by_key]
        partner_candidate_total += len(partner_decisions)

        if not partner_decisions:
            reason, evidence = _diagnose_orphan(
                anchor_decision, code, groups, edition.rows, withheld_by_key,
                frame, live, requirements)
            anchor_proj = component_projection(
                anchor_decision, hit_by_key.get(anchor_key), query_hit=True)
            entry = {'status': 'PAIR_BLOCKED', 'reason': reason,
                     'pair_code': code, 'group': gauge,
                     'anchor': anchor_proj}
            entry.update(evidence)
            blocked.append(entry)
            continue

        # 搭档级双目标融合：贴近查询 vs 整对货重余量。
        candidates = rank_partner_candidates(
            anchor_decision, partner_decisions, hit_by_key)
        selected = candidates[0]
        partner_decision = selected['decision']
        partner_key = partner_decision.hit.row['key']
        if partner_key not in query_hit_keys:
            selected_group_partners += 1

        anchor_proj = component_projection(
            anchor_decision, hit_by_key.get(anchor_key), query_hit=True)
        partner_proj = component_projection(
            partner_decision, hit_by_key.get(partner_key),
            query_hit=partner_key in query_hit_keys)

        supported, limiting = pair_capacity(
            {anchor_key: anchor_decision.details, partner_key: partner_decision.details})
        margin = supported - Decimal(str(requirements.load_kg))

        candidate_views = []
        for candidate in candidates:
            dec = candidate['decision']
            key = candidate['key']
            view = component_projection(
                dec, hit_by_key.get(key), query_hit=key in query_hit_keys)
            view.update({
                'pair_load_margin_kg': candidate['pair_load_margin_kg'],
                'min_spare_height_mm': candidate['min_spare_height_mm'],
                'ranks': candidate['ranks'], 'score': candidate['score'],
                'selection_rank': candidate['selection_rank'],
                'selected': key == partner_key,
            })
            candidate_views.append(view)

        entry = {
            'pair_id': f'{anchor_key}~{partner_key}',
            'rank': None,
            'status': PAIR_READY,
            'reason': PAIR_READY,
            'pair_code': code,
            'group': gauge,
            'selection_method': 'dual_objective_rank_fusion',
            'partner_selection': {'selected_key': partner_key,
                                  'score': selected['score'],
                                  'ranks': selected['ranks']},
            'query_affinity': round(
                float(hit_by_key[anchor_key].score if anchor_key in hit_by_key else 0.0)
                + float(hit_by_key[partner_key].score if partner_key in hit_by_key else 0.0), 9),
            'partner_query_score': partner_proj['query_score'],
            'pair_supported_kg': str(supported),
            'required_load_kg': requirements.load_kg,
            'load_margin_kg': str(margin),
            'min_spare_height_mm': min(int(anchor_decision.details['spare_height_mm']),
                                       int(partner_decision.details['spare_height_mm'])),
            'limiting_component': limiting,
            'anchor': anchor_proj,
            'partner': partner_proj,
            'components': [anchor_proj, partner_proj],
            'partner_ranking': candidate_views,
            'recall': {
                'query_anchors': [anchor_key],
                'query_partners': [partner_key] if partner_key in query_hit_keys else [],
                'pair_group_recalls': [partner_key] if partner_key not in query_hit_keys else [],
            },
        }
        ready_entries.append(entry)

    blocked.sort(key=lambda item: (item['pair_code'], item['anchor']['key'], item['reason']))

    # 榜单级融合：所有梁对 offer 按查询贴近度与整对余量定榜，再受 limit 榜位约束。
    fuse_pair_ranks(ready_entries)
    ranked = ready_entries[:frame.size]

    compliant_keys = {key for key, decision in allowed_by_key.items()
                      if pair_code_of(decision.hit.row) in seed_code_set}
    recall_paths = dict(retrieval.route_counts)
    recall_paths['pair_group'] = len(expansion_hits)
    board = {
        'status': 'ready' if ranked else ('blocked' if blocked else 'insufficient_evidence'),
        'limit': frame.size,
        'ranking': {'method': 'two_stage_rank_fusion', 'formula': '1/(28+rank)',
                    'objectives': ['query_affinity', 'load_margin'],
                    'partner_tie_break': ['fusion_score_desc', 'pair_load_margin_desc', 'key'],
                    'board_tie_break': ['fusion_score_desc', 'pair_code', 'anchor_key', 'partner_key']},
        'rows': ranked,
        'pairs': ranked,
        'entries': ranked,
        'pairings': ranked,
        'blocked': blocked,
        'rejected': blocked,
        'metrics': {
            'seed_anchors': len(anchor_decisions),
            'seed_groups': len(seed_codes),
            'visible_group_components': sum(len(groups[code]) for code in seed_codes),
            'compliant_group_components': len(compliant_keys),
            'partner_candidates': partner_candidate_total,
            'pair_entries': len(ready_entries),
            'ranked_pairs': len(ranked),
            'issued_pairs': len(ranked),
            'omitted_pairs': max(0, len(ready_entries) - frame.size),
            'orphan_beams': len(blocked),
            'pair_group_expansions': len(expansion_hits),
            'partner_recalls': len(expanded_allowed_keys),
            'partner_without_text': len(expanded_allowed_keys),
            'selected_group_partners': selected_group_partners,
        },
        'recall_paths': recall_paths,
        'versions': {'terms': terms.edition, 'index': retrieval.edition,
                     'policy': policy.edition},
    }
    return board
