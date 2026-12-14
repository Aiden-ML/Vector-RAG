"""描述知识库允许抽取和遍历的关系，以及查询可用的图约束。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

GraphName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
GraphPolarity = Literal["asserted", "negated", "uncertain"]


class GraphRelationType(BaseModel):
    """定义一个有向谓词的来源和目标实体类型。"""

    subject_type: GraphName
    object_type: GraphName


class GraphOntology(BaseModel):
    """由知识库配置的紧凑本体，关系名和类型采用稳定的标识。"""

    relations: dict[GraphName, GraphRelationType] = Field(min_length=1, max_length=32)


class GraphTraversalOptions(BaseModel):
    """可选的实体定位线索和逐跳约束，空列表表示该跳不限谓词。"""

    concepts: list[Annotated[str, Field(min_length=2, max_length=160)]] = Field(
        default_factory=list, max_length=4
    )
    seed_types: list[GraphName] = Field(default_factory=list, max_length=8)
    predicates_by_hop: list[Annotated[list[GraphName], Field(max_length=32)]] = Field(
        default_factory=list, max_length=2
    )
    direction: Literal["outgoing", "incoming", "both"] = "outgoing"
    min_edge_score: float | None = None
