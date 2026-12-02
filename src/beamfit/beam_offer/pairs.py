"""梁对榜在响应层的兼容入口。

M8 的装配实现位于 :mod:`beamfit.pair_board`；本模块把库管「梁件榜」的
构建/排序函数以 ``beam_offer`` 响应包的名义再导出，方便既有响应管线与外部
调用方按响应模块路径引用。
"""

from ..pair_board.service import (
    PAIR_READY,
    PAIR_BLOCKED_UNAVAILABLE,
    PAIR_BLOCKED_MISSING,
    PAIR_BLOCKED_LOAD,
    PAIR_BLOCKED_FIT,
    PAIR_BLOCKED_UNVERIFIED,
    build_pair_board,
    empty_pair_board,
    group_key,
    group_view,
)
from ..pair_board.ranking import (
    FUSION_SHIFT,
    fuse_pair_ranks,
    pair_capacity,
    rank_partner_candidates,
)

# 语义别名：不同调用习惯下的同一装配入口。
assemble_pair_board = build_pair_board
build_board = build_pair_board
pair_board = build_pair_board
rank_pairs = fuse_pair_ranks

__all__ = (
    'build_pair_board', 'assemble_pair_board', 'build_board', 'pair_board',
    'empty_pair_board', 'fuse_pair_ranks', 'rank_pairs',
    'rank_partner_candidates', 'pair_capacity', 'group_key', 'group_view',
    'FUSION_SHIFT', 'PAIR_READY', 'PAIR_BLOCKED_UNAVAILABLE',
    'PAIR_BLOCKED_MISSING', 'PAIR_BLOCKED_LOAD', 'PAIR_BLOCKED_FIT',
    'PAIR_BLOCKED_UNVERIFIED',
)
