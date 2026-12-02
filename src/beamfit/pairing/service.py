"""``beamfit.pairing.service`` 兼容模块：梁对榜装配入口。"""

from ..pair_board.service import build_pair_board, empty_pair_board
from ..pair_board.ranking import fuse_pair_ranks, rank_partner_candidates

assemble_pair_board = build_pair_board
build_board = build_pair_board

__all__ = ('build_pair_board', 'assemble_pair_board', 'build_board',
           'empty_pair_board', 'fuse_pair_ranks', 'rank_partner_candidates')
