"""M8 成对领用梁件榜的回归测试。

对应任务叙述的六条边界：
1. 现有 select-beam 入口直接产出梁对榜；
2. 榜位紧张时搭档名次同时融合「贴近查询」与「货重余量」；
3. 在线装配只扩展种子组，召回不依赖词面命中；
4. 只命中一根梁时，未命中词面的合规搭档照样入榜；
5. 搭档禁售或整对最低承载不足时，孤梁不得作为梁对放行；
6. 目录发版换入搭档后，同一入口在新版号下召回与排位同步改判。
"""

from dataclasses import replace
from decimal import Decimal

from beamfit.pair_board.ranking import fuse_pair_ranks
from beamfit.primitives import Problem, RequestFrame
from beamfit.desk import principal
from tests import Workspace


AT = 1796176800
WIDE_OPEN = AT - 100_000
WIDE_CLOSE = AT + 100_000


def beam(key, *, pairing='pair-1', label='三孔钢梁',
         body='仓储横梁配蓝色立柱，三挂钩。库位标明梁对静态核准重量，腐蚀后折减。',
         tags=('仓储', '横梁'), maker='wellrack', step=50, holes=3, height=75,
         rating=960.0, condition=93, audience=('reader', 'reviewer'),
         revision=1, group='north', market='salvage', opens=WIDE_OPEN, closes=WIDE_CLOSE):
    return {'key': key, 'revision': revision, 'label': label, 'body': body,
            'market': market, 'group': group, 'opens': opens, 'closes': closes,
            'audience': list(audience), 'tags': list(tags),
            'fields': {'step_mm': step, 'holes': holes, 'height_mm': height,
                       'rating_kg': rating, 'condition': condition,
                       'maker': maker, 'pairing': pairing}}


def textless_partner(key, pairing, **overrides):
    """不包含查询词面（仓储/横梁）的同组搭档。"""
    params = dict(pairing=pairing, label='库区配套承重件',
                  body='同一库位成对领用，额定静载与腐蚀折减刻在标牌上。',
                  tags=('配套', '台账'), rating=900.0, condition=100, height=70)
    params.update(overrides)
    return beam(key, **params)


def pair_request(request='pair-q', query='找 蓝仓梁', facts=None, limit=6, at=AT):
    return {'at': at, 'request': request, 'query': query,
            'facts': facts or {'step_mm': 50, 'holes': 3, 'clearance_mm': 78,
                               'load_kg': 720.0, 'maker': 'wellrack',
                               'min_condition': 85},
            'limit': limit}


class TestPairBoard(Workspace):
    def install_pair_catalog(self, rows, *, batch='pair-feed', aliases=None, expected=0):
        self.desk.stage({'batch': batch, 'rows': rows})
        return self.desk.release({'expected': expected, 'batch': batch,
                                  'aliases': aliases or self.case['aliases'], 'at': self.at})

    def board(self, **overrides):
        result = self.desk.lookup(pair_request(**overrides), self.reader)
        return result, result['pair_board']

    def offer_for(self, board, anchor_key):
        return next(pair for pair in board['pairs'] if pair['anchor']['key'] == anchor_key)

    # ---- 1. 现有入口产出梁对榜 -------------------------------------------------

    def test_existing_endpoint_returns_ranked_pair_board(self):
        self.install_pair_catalog([
            beam('pb-a', pairing='pair-x'),
            textless_partner('pb-b', 'pair-x'),
        ])
        result, board = self.board()
        self.assertEqual(result['operation'], 'select-beam')
        self.assertEqual(board['status'], 'ready')
        self.assertEqual(board['metrics']['issued_pairs'], 1)
        self.assertEqual(len(board['pairs']), 1)
        pair = board['pairs'][0]
        self.assertEqual(pair['pair_code'], 'pair-x')
        self.assertEqual(pair['anchor']['key'], 'pb-a')
        self.assertEqual(pair['partner']['key'], 'pb-b')
        self.assertEqual(pair['reason'], 'PAIR_COMPLETE_FITS')
        # 整对最低承载 = 两根折减承载的较小值（同为 892.800，键序兜底）。
        self.assertEqual(pair['pair_supported_kg'], '892.800')
        self.assertEqual(pair['limiting_component'], 'pb-a')
        # 旧的单梁投影契约保持不变：命中锚点仍是 BEAM_FITS。
        self.assertEqual(result['rows'][0]['reason'], 'BEAM_FITS')
        # 库管读取的 business_result 内放完整梁对榜，另有紧凑摘要。
        self.assertEqual(result['business_result']['pair_board']['metrics']['issued_pairs'], 1)
        self.assertEqual(result['business_result']['pair_summary']['issued_pairs'], 1)
        self.assertEqual(result['pairs'], board['rows'])
        self.assertEqual(result['pairing_board'], board)
        self.assertEqual(result['business_result']['pair_board'], board)

    def test_board_respects_slot_limit(self):
        rows = []
        for i in range(3):
            code = f'pair-slot-{i}'
            rows.append(beam(f'sl-a{i}', pairing=code,
                              rating=900.0 + i * 10, condition=95))
            rows.append(textless_partner(f'sl-p{i}', code,
                                         rating=880.0 + i * 10, condition=96))
        self.install_pair_catalog(rows)
        full, full_board = self.board(request='slots-full', limit=6)
        self.assertEqual(full_board['metrics']['pair_entries'], 3)
        self.assertEqual(len(full_board['rows']), 3)

        capped, capped_board = self.board(request='slots-limit', limit=1)
        self.assertEqual(capped_board['limit'], 1)
        self.assertEqual(len(capped_board['rows']), 1)
        self.assertEqual(capped_board['rows'][0]['rank'], 1)
        self.assertEqual(capped_board['metrics']['ranked_pairs'], 1)
        self.assertEqual(capped_board['metrics']['omitted_pairs'], 2)
        # 榜位截断取融合后的榜首，与全量榜首一致。
        self.assertEqual(capped_board['rows'][0]['pair_id'], full_board['rows'][0]['pair_id'])
        self.assertEqual(len(capped['rows']), 1)

    # ---- 2. 双目标名次融合 ------------------------------------------------------

    def test_partner_selection_fuses_relevance_and_load_margin(self):
        # 一个查询锚点 + 三个合规搭档：
        #  dr-text    最贴词面，但整对货重余量最薄；
        #  dr-balanced 两项居中；
        #  dr-margin  不命中词面，但整对余量最大（Rule D 的召回对象）。
        rows = [beam('dr-anchor', pairing='pair-dual')]
        rows.append(beam('dr-text', pairing='pair-dual', label='三孔修补横梁',
                         body='仓储修补横梁，挂钩齐全。', tags=('仓储', '横梁'),
                         rating=760.0, condition=95, height=78))
        rows.append(beam('dr-balanced', pairing='pair-dual', label='三孔均衡横梁',
                         body='仓储横梁，工况均衡。', tags=('横梁',),
                         rating=820.0, condition=95, height=74))
        rows.append(textless_partner('dr-margin', 'pair-dual',
                                     rating=900.0, condition=100, height=70))
        self.install_pair_catalog(rows)
        _, board = self.board(request='dual', limit=6)
        offer = self.offer_for(board, 'dr-anchor')

        candidates = {view['key']: view for view in offer['partner_ranking']}
        self.assertEqual(set(candidates), {'dr-text', 'dr-balanced', 'dr-margin'})
        # 词面贴近度名次由检索证据决定：text > balanced > 无词面证据的 margin。
        self.assertEqual(candidates['dr-text']['ranks']['query_affinity'], 1)
        self.assertEqual(candidates['dr-balanced']['ranks']['query_affinity'], 2)
        self.assertEqual(candidates['dr-margin']['ranks']['query_affinity'], 3)
        # 货重余量名次由整对最低余量决定：margin(172.8) > balanced(59) > text(2)。
        self.assertEqual(candidates['dr-margin']['ranks']['load_margin'], 1)
        self.assertEqual(candidates['dr-balanced']['ranks']['load_margin'], 2)
        self.assertEqual(candidates['dr-text']['ranks']['load_margin'], 3)
        for key, view in candidates.items():
            expected = round(1 / (28 + view['ranks']['query_affinity'])
                             + 1 / (28 + view['ranks']['load_margin']), 9)
            self.assertAlmostEqual(view['score'], expected, places=9)
        # 两个极端搭档融合分相同，安全相关的余量兜底使高余量搭档入选。
        self.assertEqual(offer['partner']['key'], 'dr-margin')
        self.assertTrue(candidates['dr-margin']['selected'])
        self.assertEqual(offer['partner_selection']['selected_key'], 'dr-margin')
        self.assertEqual(offer['partner']['recall_channel'], 'pair_group')

    def test_rank_fusion_helper_is_scale_invariant(self):
        pairs = [{'pair_id': 'a', 'query_affinity': 1.0, 'partner_query_score': 1.0,
                  'load_margin_kg': '100', 'min_spare_height_mm': 5,
                  'pair_code': 'c', 'anchor': {'key': 'a'}, 'partner': {'key': 'a2'}},
                 {'pair_id': 'b', 'query_affinity': 500.0, 'partner_query_score': 500.0,
                  'load_margin_kg': '1', 'min_spare_height_mm': 0,
                  'pair_code': 'c', 'anchor': {'key': 'b'}, 'partner': {'key': 'b2'}}]
        ordered = fuse_pair_ranks(pairs)
        self.assertEqual({p['pair_id']: p['ranks'] for p in ordered},
                         {'a': {'query_affinity': 2, 'load_margin': 1},
                          'b': {'query_affinity': 1, 'load_margin': 2}})

    # ---- 3/4. 词面 singleton 时的搭档召回 ---------------------------------------

    def test_non_lexical_compliant_partner_still_enters_board(self):
        self.install_pair_catalog([
            beam('nl-hit', pairing='pair-nl'),
            textless_partner('nl-mate', 'pair-nl'),
        ])
        result, board = self.board(request='nl')
        hit_keys = {row['key'] for row in result['rows']}
        self.assertIn('nl-hit', hit_keys)
        self.assertNotIn('nl-mate', hit_keys)  # 词面路径确实没有召回搭档
        self.assertEqual(board['metrics']['partner_without_text'], 1)
        offer = self.offer_for(board, 'nl-hit')
        self.assertEqual(offer['partner']['key'], 'nl-mate')
        self.assertEqual(offer['partner']['recall_channel'], 'pair_group')
        self.assertEqual(offer['partner']['sources'], ['pair-group'])
        self.assertEqual(offer['partner']['matched'], [])
        self.assertEqual(board['recall_paths']['pair_group'], 1)

    def test_expanded_partner_must_pass_same_business_rules(self):
        # 未命中词面的搭档若几何不合规，不能靠分组通道混入榜单。
        self.install_pair_catalog([
            beam('fx-hit', pairing='pair-fx'),
            beam('fx-bad', pairing='pair-fx', label='高孔位配套件',
                 body='配套构件。', tags=('配套',), holes=4, height=88,
                 rating=900.0, condition=95),
        ])
        _, board = self.board(request='fx')
        self.assertEqual(board['pairs'], [])
        self.assertEqual(board['status'], 'blocked')
        blocked = board['blocked'][0]
        self.assertEqual(blocked['anchor']['key'], 'fx-hit')
        self.assertEqual(blocked['reason'], 'PAIR_PARTNER_INCOMPATIBLE')
        self.assertEqual(blocked['blocking_component'], 'fx-bad')
        self.assertEqual(blocked['partner_reason'], 'UPRIGHT_DOES_NOT_MATCH')

    # ---- 5. 孤梁硬门控 ----------------------------------------------------------

    def test_blocked_partner_orphan_is_not_released_as_pair(self):
        self.install_pair_catalog([
            beam('ob-anchor', pairing='pair-ob'),
            textless_partner('ob-partner', 'pair-ob'),
        ])
        before, board_before = self.board(request='ob')
        self.assertEqual(board_before['status'], 'ready')
        self.desk.update({'event': 'ob-stop', 'target': 'ob-partner', 'revision': 1,
                          'kind': 'block', 'at': AT, 'data': {}})
        after, board_after = self.board(request='ob-after', at=AT + 10)
        self.assertEqual(board_after['pairs'], [])
        self.assertEqual(board_after['status'], 'blocked')
        blocked = board_after['blocked'][0]
        self.assertEqual(blocked['anchor']['key'], 'ob-anchor')
        self.assertEqual(blocked['reason'], 'PAIR_PARTNER_UNAVAILABLE')
        self.assertEqual(blocked['unavailable_components'],
                         [{'key': 'ob-partner', 'revision': 1, 'cause': 'service_blocked'}])
        # 单梁投影仍保留 M5 裁决，但梁对榜不发放孤梁。
        self.assertTrue(any(row['key'] == 'ob-anchor' and row['reason'] == 'BEAM_FITS'
                           for row in after['rows']))
        self.assertEqual(board_before['status'], 'ready')
        self.assertEqual(board_after['status'], 'blocked')

    def test_audience_restricted_partner_blocks_reader_but_not_reviewer(self):
        self.install_pair_catalog([
            beam('au-anchor', pairing='pair-au'),
            textless_partner('au-partner', 'pair-au', audience=('reviewer',)),
        ])
        _, reader_board = self.board(request='au-reader')
        self.assertEqual(reader_board['pairs'], [])
        blocked = reader_board['blocked'][0]
        self.assertEqual(blocked['reason'], 'PAIR_PARTNER_UNAVAILABLE')
        self.assertEqual(blocked['unavailable_components'][0]['cause'], 'audience_restricted')

        reviewer = principal('reviewer', 'pair-reviewer')
        review_result = self.desk.lookup(pair_request(request='au-reviewer'), reviewer)
        self.assertEqual(review_result['pair_board']['status'], 'ready')
        self.assertEqual(len(review_result['pair_board']['pairs']), 1)
        self.assertEqual(review_result['pair_board']['pairs'][0]['partner']['key'], 'au-partner')

    def test_pair_minimum_load_shortfall_blocks_orphan(self):
        self.install_pair_catalog([
            beam('ld-anchor', pairing='pair-ld'),
            textless_partner('ld-poor', 'pair-ld', rating=790.0, condition=90),
        ])
        _, board = self.board(request='ld')
        self.assertEqual(board['pairs'], [])
        blocked = board['blocked'][0]
        self.assertEqual(blocked['reason'], 'PAIR_LOAD_INSUFFICIENT')
        self.assertEqual(blocked['blocking_component'], 'ld-poor')
        self.assertEqual(blocked['partner_reason'], 'DERATED_LOAD_INSUFFICIENT')
        self.assertEqual(Decimal(blocked['partner_supported_kg']), Decimal('711.0'))
        self.assertEqual(blocked['required_load_kg'], 720.0)

    def test_missing_partner_record_is_orphan(self):
        self.install_pair_catalog([beam('solo', pairing='pair-solo')])
        _, board = self.board(request='solo')
        self.assertEqual(board['pairs'], [])
        self.assertEqual(board['blocked'][0]['reason'], 'PAIR_PARTNER_MISSING')
        self.assertEqual(board['metrics']['orphan_beams'], 1)

    def test_expired_and_future_partners_are_unavailable(self):
        self.install_pair_catalog([
            beam('tw-anchor', pairing='pair-tw'),
            textless_partner('tw-future', 'pair-tw', opens=AT + 10_000, closes=AT + 20_000),
            textless_partner('tw-expired', 'pair-tw', opens=AT - 20_000, closes=AT - 10),
        ])
        _, board = self.board(request='tw')
        self.assertEqual(board['pairs'], [])
        causes = {item['key']: item['cause']
                  for item in board['blocked'][0]['unavailable_components']}
        self.assertEqual(causes, {'tw-future': 'not_yet_open', 'tw-expired': 'expired'})

    # ---- 6. 发版换入搭档后同步改判 ----------------------------------------------

    def test_catalog_release_swapping_partner_rejudges_same_entry(self):
        self.install_pair_catalog([
            beam('sw-anchor', pairing='pair-sw'),
            textless_partner('sw-old', 'pair-sw'),
        ])
        first = self.desk.lookup(pair_request(request='sw-q'), self.reader)
        self.assertEqual(self.offer_for(first['pair_board'], 'sw-anchor')['partner']['key'],
                         'sw-old')

        swap = {'batch': 'pair-swap', 'rows': [
            {'key': 'sw-old', 'revision': 2, 'withdraw': True},
            beam('sw-new', pairing='pair-sw', revision=2, label='换入的新搭档',
                 body='仓储横梁配套蓝色立柱，三挂钩，复核合格。',
                 tags=('仓储', '横梁', '复核'), rating=940.0, condition=98, height=72),
        ]}
        self.desk.stage(swap)
        self.desk.release({'expected': 1, 'batch': 'pair-swap',
                           'aliases': self.case['aliases'], 'at': AT + 150})

        restarted = self.desk.__class__(self.path)
        again = restarted.lookup(pair_request(request='sw-q'), self.reader)
        self.assertEqual(again['versions'],
                         {'terms': 2, 'index': 2, 'policy': 2, 'receipt': 2})
        board = again['pair_board']
        self.assertEqual(board['versions']['index'], 2)
        all_keys = {component['key'] for pair in board['pairs']
                    for component in (pair['anchor'], pair['partner'])}
        self.assertIn('sw-new', all_keys)
        self.assertNotIn('sw-old', all_keys)
        # 同一请求键、同一输入在新版号下得到改判后的榜单（不是旧快照复用）。
        self.assertNotEqual(board['rows'], first['pair_board']['rows'])
        # 新搭档词面命中后成为新锚点，其与 sw-anchor 的配对也在榜上。
        self.assertTrue(any(pair['anchor']['key'] == 'sw-new'
                           and pair['partner']['key'] == 'sw-anchor'
                           for pair in board['pairs']))

    def test_pair_board_is_version_bound(self):
        self.install_pair_catalog([
            beam('vb-a', pairing='pair-vb'),
            textless_partner('vb-b', 'pair-vb'),
        ])
        frame = RequestFrame.read(pair_request(request='vb'), self.reader)
        from beamfit.rack_editions.service import head
        from beamfit.bay_measure.service import prepare
        from beamfit.load_postings.service import retrieve
        from beamfit.hold_ledger.service import snapshot
        from beamfit.upright_fit.service import decide
        from beamfit.pair_board.service import build_pair_board
        with self.desk.store.transaction() as tx:
            edition = head(tx)
            live = snapshot(tx, edition, AT)
        terms = prepare(frame, edition)
        draw = retrieve(terms, edition, frame, live)
        examined = decide(draw, live, frame, terms)
        stale_terms = replace(terms, stamp='outdated-stamp')
        with self.assertRaisesRegex(Problem, 'PAIR_BOARD_VERSION_CHANGED'):
            build_pair_board(frame, stale_terms, edition, live, draw, examined)

    # ---- 批量独立性、HTTP、规模与性能 -------------------------------------------
    def test_batch_queries_get_independent_pair_boards(self):
        q3_facts = {'step_mm': 50, 'holes': 3, 'clearance_mm': 78,
                    'load_kg': 720.0, 'maker': 'wellrack', 'min_condition': 85}
        q4_facts = {'step_mm': 50, 'holes': 4, 'clearance_mm': 100,
                    'load_kg': 720.0, 'maker': 'wellrack', 'min_condition': 85}
        self.install_pair_catalog([
            beam('bt-a', pairing='pair-bt3', holes=3),
            textless_partner('bt-b', 'pair-bt3', holes=3),
            beam('bt-c', pairing='pair-bt4', holes=4, height=88),
            textless_partner('bt-d', 'pair-bt4', holes=4, height=88),
        ])
        batch = self.desk.lookup_many(
            {'queries': [pair_request(request='batch-3', facts=q3_facts),
                         pair_request(request='batch-4', facts=q4_facts)]},
            self.reader)
        b3, b4 = batch['decisions']
        keys3 = {component['key'] for pair in b3['pair_board']['pairs']
                 for component in (pair['anchor'], pair['partner'])}
        keys4 = {component['key'] for pair in b4['pair_board']['pairs']
                 for component in (pair['anchor'], pair['partner'])}
        self.assertEqual(keys3, {'bt-a', 'bt-b'})
        self.assertEqual(keys4, {'bt-c', 'bt-d'})

    def test_http_dispatch_carries_pair_board(self):
        from beamfit.domain import ROUTE
        from beamfit.http_api import dispatch
        self.install_pair_catalog([
            beam('http-a', pairing='pair-http'),
            textless_partner('http-b', 'pair-http'),
        ])
        status, answer = dispatch(self.desk, 'POST', ROUTE, pair_request(request='http-q'))
        self.assertEqual(status, 200)
        self.assertEqual(answer['pair_board']['status'], 'ready')
        self.assertEqual(answer['pairs'], answer['pair_board']['rows'])

    def test_large_catalog_recall_and_latency(self):
        import time
        rows = [beam('lg-anchor', pairing='pair-lg')]
        # 120 个互不相同配对组的背景梁：种子组扩展只触碰锚点所在组，线性可控。
        rows.extend(beam(f'lg-bg{i:03d}', pairing=f'pair-bulk-{i:03d}',
                         label=f'规模配套件{i}', body='同组配套构件。', tags=('配套',),
                         rating=880.0, condition=92) for i in range(120))
        # 锚点所在组补一个词面外合规搭档（Rule D 在规模下仍要召回）。
        rows.append(textless_partner('lg-mate', 'pair-lg',
                                     label='规模词面外搭档', tags=('库位配套',),
                                     rating=910.0, condition=96, height=72))
        self.install_pair_catalog(rows, batch='pair-large')
        started = time.perf_counter()
        _, board = self.board(request='large', limit=20)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 5.0)
        self.assertEqual(board['metrics']['pair_group_expansions'], 1)
        self.assertEqual(board['metrics']['partner_without_text'], 1)
        self.assertEqual(self.offer_for(board, 'lg-anchor')['partner']['key'], 'lg-mate')

    def test_demo_replay_pair_showcase_all_checks_pass(self):
        from beamfit.domain import replay
        actual = replay(self.desk)
        showcase = actual['pair_showcase']
        self.assertTrue(showcase['checks']['all_checks_passed'], showcase['checks'])
        self.assertEqual(showcase['editions'], {'feed_release': 4, 'swap_release': 5})
        # 主回放四阶段契约不受新增场景影响。
        self.assertEqual(actual['normal']['rows'][0]['reason'], self.case['expect']['baseline'])
        self.assertEqual(actual['rollback']['edition'], 3)
