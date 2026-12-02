"""配对（pairing）领域包的兼容别名。

梁对榜的正式实现位于 :mod:`beamfit.pair_board`；``pairing`` 与目录字段
``fields.pairing`` 同名，这里再导出同一套装配与排序入口。
"""

from ..pair_board.service import (
    build_pair_board,
    empty_pair_board,
    group_key,
    group_view,
)
from ..pair_board.ranking import fuse_pair_ranks, rank_partner_candidates, pair_capacity

assemble_pair_board = build_pair_board
build_board = build_pair_board

__all__ = ('build_pair_board', 'assemble_pair_board', 'build_board',
           'empty_pair_board', 'fuse_pair_ranks', 'rank_partner_candidates',
           'pair_capacity', 'group_key', 'group_view')
