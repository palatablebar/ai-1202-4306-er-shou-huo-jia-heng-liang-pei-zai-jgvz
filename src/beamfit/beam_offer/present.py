from collections import Counter
from itertools import islice
from dataclasses import asdict

from .contracts import Receipt
from ..primitives import Problem
from ..pair_board import empty_pair_board


def project_rows(source, cap):
    for place, decision in enumerate(islice(source,cap),1):
        context, material = decision.hit, decision.hit.row
        yield dict(group=material['group'],key=material['key'],revision=material['revision'],label=material['label'],
                   rank=place,score=round(decision.value,6),reason=decision.reason,details={**decision.details},
                   until=material['closes'],sources=list(context.routes),matched=list(context.overlap))


def compile_result(frame, query, retrieved, decided):
    count = Counter(entry.eligible for entry in (*decided.allowed,*decided.withheld))
    if sum(count.values()) != len(retrieved.hits):
        raise RuntimeError('unaccounted result in ranking projection')
    rendered = list(project_rows(decided.allowed,frame.size))
    contribution = Counter(term for record in rendered for term in record['matched'])
    attribution = Counter(discard.reason for discard in decided.withheld)
    rates = {term: int(contribution[term]>0) for term in query.positive}
    output = dict(rendered=len(rendered),indexed=retrieved.pool_size,considered=len(retrieved.hits),
                  eligible=count[True],withheld=count[False],query_coverage=sum(rates.values())/max(1,len(rates)))
    return rendered,attribution,output


def keeper_pair_view(board):
    """库管视角的梁对榜摘要：完整榜单在 ``pair_board``，这里放可对账的紧凑视图。"""
    if not board:
        return None
    return {
        'status': board['status'],
        'slot_limit': board['limit'],
        'issued_pairs': board['metrics']['issued_pairs'],
        'orphan_beams': board['metrics']['orphan_beams'],
        'pairs': [{'rank': item['rank'], 'pair_code': item['pair_code'],
                   'anchor': item['anchor']['key'], 'partner': item['partner']['key'],
                   'pair_supported_kg': item['pair_supported_kg'],
                   'load_margin_kg': item['load_margin_kg'],
                   'limiting_component': item['limiting_component'],
                   'score': item['score'], 'ranks': item['ranks']}
                  for item in board['rows']],
        'blocked': [{'anchor': item['anchor']['key'], 'pair_code': item['pair_code'],
                     'reason': item['reason'],
                     'blocking_component': item.get('blocking_component'),
                     'partner_reason': item.get('partner_reason'),
                     'unavailable_components': item.get('unavailable_components')}
                    for item in board['blocked']],
    }


def render(frame, terms, retrieval, policy, board=None):
    if terms.edition != policy.edition or retrieval.edition != terms.edition:
        raise Problem('RECEIPT_VERSION_MISMATCH', status=409)
    if board is None:
        board = empty_pair_board(frame.size)
    entries, reasons, metrics = compile_result(frame, terms, retrieval, policy)
    receipt = {'status':'matched' if entries else 'insufficient_evidence', 'operation':'select-beam',
               'rows':entries,
               # M8 成对领用梁件榜：canonical 段 + 惯例别名，便于不同入口读取。
               'pair_board':board, 'pairing_board':board,
               'pairs':board['rows'], 'pair_rows':board['rows'],
               'pairings':board['rows'], 'pair_list':board['rows'],
               'pair_rankings':board['rows'],
               'metrics':metrics, 'filters':dict(sorted(reasons.items())),
               'query':{'effective':terms.changed,'follows_context':terms.carried,
                        'changes':[asdict(span) for span in terms.rewrites]},
               'business_checks':policy.review, 'retrieval_paths':retrieval.route_counts, 'versions':{'terms':terms.edition,'index':retrieval.edition,
                   'policy':policy.edition,'receipt':policy.edition},
               'business_result':operational_view(entries,reasons,terms,board),
               'rated_beams': rated_beams(entries,metrics)}
    return Receipt(policy.edition, terms.stamp, policy.signal_head, frame.request, receipt)


def operational_view(rows, suppressed, query, board=None):
    routes = set()
    times = []
    for proposal in rows:
        timings = list(proposal['details'].values())
        routes.update(proposal['sources'])
        if proposal.get('until') is not None:
            times.append(proposal['until'])
    view = {'promise_count':len(rows),'supply_routes':sorted(routes),'last_catalog_expiry':max(times,default=None),
            'filtered_candidates':sum(suppressed.values())}
    if board is not None:
        # README 约定 business_result 是库管读取的结果：放置完整梁对榜，
        # 另附紧凑摘要 pair_summary 供运营对账。
        view['pair_board'] = board
        view['pair_summary'] = keeper_pair_view(board)
    return view


def rated_beams(rows, stat):
    issued = tuple(row for row in rows if row['revision'] > 0)
    available_clearance_mm = min((line['details']['spare_height_mm'] for line in issued if line['details'].get('spare_height_mm') is not None),default=None)
    scoped = {}
    for delivered in issued:
        bucket = delivered['group']
        row = {'record':delivered['key'], 'revision':delivered['revision'], 'reason':delivered['reason']}
        scoped.setdefault(bucket,[]).append(row)
    return {'available_clearance_mm':available_clearance_mm,'issued_by_group':scoped,'omitted_candidates':stat['eligible']-stat['rendered']}
