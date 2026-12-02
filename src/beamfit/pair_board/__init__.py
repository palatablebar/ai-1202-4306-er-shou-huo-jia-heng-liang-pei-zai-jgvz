"""成对领用梁件榜（M8）。

库管仍走既有 ``POST /api/select-beam`` 入口；本包在 M4 多路检索与 M5 业务裁决
之上，把命中的梁按目录里的认证配对码（``pairing``，与
``rack_editions.reconcile.paired_safety_limits`` 同一分组键）装配成「梁对榜」。

六条业务约束对应关系：

* 榜由现有查询入口产出，结构见 :func:`beamfit.pair_board.service.build_pair_board`；
* 搭档的「贴近查询」与「货重余量」是两个独立名次通道，使用与 TRAP-50 相同的
  秩融合公式 ``1 / (28 + rank)``，两条件指向不同梁时由融合名次裁决；
* 搭档召回走配对分组扩展通道，只扩展命中锚点所在的组，在线开销与组大小线性；
* 词面只命中一根梁时，同组未命中词面但通过同一套业务裁决的搭档照样入榜；
* 搭档不可售（撤回/停用/授权/窗口/市场）或整对最低折减承载不足时，锚点记为
  孤梁（``PAIR_BLOCKED``），不进入可发放榜单；
* 榜单完全由当前版号的索引/词典/裁决快照构造，发版换入搭档后新版号重新装配，
  不复用旧版的分组与名次。
"""

from .service import build_pair_board, empty_pair_board

__all__ = ('build_pair_board', 'empty_pair_board')
