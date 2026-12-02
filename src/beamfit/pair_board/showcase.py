"""``beamfit demo`` 的梁对榜回放场景。

在 M1–M7 主回放（normal/degraded/updated/restored）之后，用同一套
``Desk`` 与现有 ``select-beam`` 入口追加一幕自校验场景，依次演示：

1. 词面锚点 + 词面外合规搭档入榜（Rule D）与双目标搭档选择（Rule B）；
2. 搭档被停用后孤梁进入 PAIR_BLOCKED（Rule E 禁售）；
3. 低额定搭档导致整对承载不足（Rule E 承载）；
4. 目录发版撤换搭档后，同一请求键在新版号下召回与排位同步改判（Rule F）。

返回值全部为 JSON 安全结构；``checks`` 是场景自带的断言结果，供测试与
人工核对。
"""

AT = 1796176800
OPEN = AT - 100_000
CLOSE = AT + 100_000


def _beam(key, *, code, label='三孔钢梁',
          body='仓储横梁配蓝色立柱，三挂钩。库位标明梁对静态核准重量，腐蚀后折减。',
          tags=('仓储', '横梁'), rating=960.0, condition=93, height=75,
          holes=3, revision=1, audience=('reader', 'reviewer')):
    return {'key': key, 'revision': revision, 'label': label, 'body': body,
            'market': 'salvage', 'group': 'pair-showcase', 'opens': OPEN,
            'closes': CLOSE, 'audience': list(audience), 'tags': list(tags),
            'fields': {'step_mm': 50, 'holes': holes, 'height_mm': height,
                       'rating_kg': rating, 'condition': condition,
                       'maker': 'wellrack', 'pairing': code}}


def _textless(key, code, **overrides):
    params = dict(label='库区配套承重件',
                  body='同一库位成对领用，额定静载与腐蚀折减刻在标牌上。',
                  tags=('配套', '台账'), rating=900.0, condition=100, height=70)
    params.update(overrides)
    return _beam(key, code=code, **params)


def _message(request, at=AT, limit=20):
    return {'at': at, 'request': request, 'query': '找 蓝仓梁',
            'facts': {'step_mm': 50, 'holes': 3, 'clearance_mm': 78,
                      'load_kg': 720.0, 'maker': 'wellrack', 'min_condition': 85},
            'limit': limit}


def _compact_pair(entry):
    return {'rank': entry['rank'], 'pair_id': entry['pair_id'],
            'anchor': entry['anchor']['key'], 'partner': entry['partner']['key'],
            'pair_code': entry['pair_code'],
            'pair_supported_kg': entry['pair_supported_kg'],
            'load_margin_kg': entry['load_margin_kg'],
            'ranks': entry['ranks'], 'score': entry['score'],
            'partner_recall_channel': entry['partner']['recall_channel']}


def run_showcase(desk, role, aliases):
    edition_before = desk.inspect()['edition']
    feed = {'batch': 'pair-showcase-feed', 'rows': [
        # 双目标场景：锚点贴词面；text 搭档贴词面但余量薄；margin 搭档无词面但余量大。
        _beam('show-anchor', code='show-pair'),
        _beam('show-text', code='show-pair', label='三孔修补横梁',
              body='仓储修补横梁，挂钩齐全。', tags=('仓储', '横梁'),
              rating=760.0, condition=95, height=78),
        _textless('show-margin', 'show-pair'),
        # 只有一根命中梁、组内无搭档。
        _beam('show-lone', code='show-solo'),
        # 搭档可见且规格相符，但折减承载不足以覆盖货重。
        _beam('show-load-a', code='show-load'),
        _textless('show-load-poor', 'show-load', rating=790.0, condition=90),
        # 搭档随后被实时停用。
        _beam('show-block-a', code='show-block'),
        _textless('show-block-p', 'show-block'),
    ]}
    desk.stage(feed)
    released = desk.release({'expected': edition_before, 'batch': feed['batch'],
                             'aliases': aliases, 'at': AT})
    edition_feed = released['edition']

    initial = desk.lookup(_message('pair-showcase-main'), role)
    board = initial['pair_board']
    anchor_offer = next(p for p in board['pairs'] if p['anchor']['key'] == 'show-anchor')
    ranks_by_key = {view['key']: view['ranks'] for view in anchor_offer['partner_ranking']}
    checks = {
        # Rule D：词面外的高余量搭档经配对分组通道入榜并被选中。
        'non_lexical_partner_recalled': (
            anchor_offer['partner']['key'] == 'show-margin'
            and anchor_offer['partner']['recall_channel'] == 'pair_group'
            and any(view['key'] == 'show-margin' and view['selected']
                    for view in anchor_offer['partner_ranking'])),
        # Rule B：两个目标把 text/margin 推到互补名次；融合同分后余量兜底。
        'dual_objective_ranks_complementary': ranks_by_key == {
            'show-text': {'query_affinity': 1, 'load_margin': 2},
            'show-margin': {'query_affinity': 2, 'load_margin': 1}},
        'margin_tiebreak_selects_safe_partner': anchor_offer['partner']['key'] == 'show-margin',
        # Rule E（缺搭档记录）。
        'orphan_missing_record': any(
            item['anchor']['key'] == 'show-lone'
            and item['reason'] == 'PAIR_PARTNER_MISSING' for item in board['blocked']),
        # Rule E（整对最低承载不足）。
        'load_shortfall_gated': any(
            item['anchor']['key'] == 'show-load-a'
            and item['reason'] == 'PAIR_LOAD_INSUFFICIENT'
            and item.get('blocking_component') == 'show-load-poor'
            for item in board['blocked']),
    }

    # Rule E（禁售）：停用 show-block-p 后重新查询。
    desk.update({'event': 'pair-showcase-block', 'target': 'show-block-p',
                 'revision': 1, 'kind': 'block', 'at': AT, 'data': {}})
    blocked_lookup = desk.lookup(_message('pair-showcase-blocked', at=AT + 10), role)
    blocked_board = blocked_lookup['pair_board']
    block_entry = next(item for item in blocked_board['blocked']
                       if item['anchor']['key'] == 'show-block-a')
    checks['blocked_partner_orphan_gated'] = (
        block_entry['reason'] == 'PAIR_PARTNER_UNAVAILABLE'
        and block_entry.get('unavailable_components') == [
            {'key': 'show-block-p', 'revision': 1, 'cause': 'service_blocked'}]
        and not any(p['anchor']['key'] == 'show-block-a' for p in blocked_board['pairs']))

    # Rule F：目录发版撤换搭档（show-margin 撤版，换入词面高契合的 show-new）。
    swap = {'batch': 'pair-showcase-swap', 'rows': [
        {'key': 'show-margin', 'revision': 2, 'withdraw': True},
        _beam('show-new', code='show-pair', revision=2, label='发版换入的新搭档',
              body='仓储横梁配套蓝色立柱，三挂钩，复核合格。',
              tags=('仓储', '横梁', '复核'), rating=940.0, condition=98, height=72),
    ]}
    desk.stage(swap)
    swap_release = desk.release({'expected': edition_feed, 'batch': swap['batch'],
                                 'aliases': aliases, 'at': AT + 150})
    edition_swap = swap_release['edition']

    # 同一请求键、同一输入：索引/词典/裁决版号推进后必须同步改判。
    swapped = desk.lookup(_message('pair-showcase-main'), role)
    swapped_board = swapped['pair_board']
    swapped_keys = {component['key'] for pair in swapped_board['pairs']
                    for component in (pair['anchor'], pair['partner'])}
    checks['swap_rejudges_same_entry'] = (
        swapped['versions']['index'] == edition_swap
        and swapped_board['versions']['index'] == edition_swap
        and 'show-new' in swapped_keys and 'show-margin' not in swapped_keys
        and swapped_board['rows'] != board['rows'])
    checks['all_checks_passed'] = all(
        value is True for key, value in checks.items() if key != 'all_checks_passed')

    return {
        'editions': {'feed_release': edition_feed, 'swap_release': edition_swap},
        'checks': checks,
        'initial_board': board,
        'after_block': {'status': blocked_board['status'],
                        'blocked': [{'anchor': item['anchor']['key'], 'reason': item['reason'],
                                     'unavailable_components': item.get('unavailable_components'),
                                     'blocking_component': item.get('blocking_component')}
                                    for item in blocked_board['blocked']]},
        'swapped': {'versions': swapped['versions'],
                    'pairs': [_compact_pair(pair) for pair in swapped_board['rows']],
                    'blocked': [{'anchor': item['anchor']['key'], 'reason': item['reason']}
                                for item in swapped_board['blocked']]},
    }
