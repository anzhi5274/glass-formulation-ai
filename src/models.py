"""种子配方知识库的数据模型与加载器（Pydantic v2）。

职责边界：
    * 只负责把根目录的 ``seed_recipes.yaml`` 读成经过校验的 Pydantic 对象；
    * 不实现任何约束阈值或性能函数：H1/H2/H3 的阈值一律来自 rules.yaml 与
      seed_recipes.yaml 的 constraint_anchors，黏度/电导率等占位性能函数在后续
      模块实现（对应 AGENT_GUIDE.md 硬性规则 2、3）；
    * 硬性规则 1（文献/报告数值必须带 source_citation 与 uncertainty_flag）与
      硬性规则 5（必须转引 dataset_info.disclaimer）在模型层用必填字段强制落地。

本模块中含有的两个数值常量仅用于“组成是否归一为 100 wt%”的结构校验，
其口径直接来自 seed_recipes.yaml -> dataset_info.field_notes，不属于物理阈值。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal, TypeAlias

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

__all__ = [
    "COMPOSITION_SUM_TOLERANCE_WT_PCT",
    "RECIPES_PATH",
    "REPO_ROOT",
    "TARGET_COMPOSITION_SUM_WT_PCT",
    "Composition",
    "DatasetInfo",
    "MeasuredProperties",
    "RecipeDataset",
    "RecipeRecord",
    "SourceType",
    "UncertaintyFlag",
    "VerificationStatus",
    "WasteType",
    "load_recipe_dataset",
    "load_recipes",
    "max_mixture_deviation",
    "mixture_deviation",
]

# ---------------------------------------------------------------------------
# 路径与结构常量
# ---------------------------------------------------------------------------
REPO_ROOT: Path = Path(__file__).resolve().parents[1]
"""仓库根目录（src/models.py 的上两级）。"""

RECIPES_PATH: Path = REPO_ROOT / "seed_recipes.yaml"
"""配方知识库的默认位置：根目录 seed_recipes.yaml。"""

TARGET_COMPOSITION_SUM_WT_PCT: float = 100.0
"""氧化物基准组成的目标归一值（wt%），见 dataset_info.field_notes。"""

COMPOSITION_SUM_TOLERANCE_WT_PCT: float = 0.1
"""组成归一容差（wt%）：field_notes 要求 tests 校验误差 < 0.1 wt%。"""

# ---------------------------------------------------------------------------
# 枚举型字段的合法取值（与 seed_recipes.yaml 的 legend 一一对应）
# ---------------------------------------------------------------------------
SourceType: TypeAlias = Literal["PATENT", "JOURNAL", "REPORT", "DATABASE"]
WasteType: TypeAlias = Literal["LAW", "HLW", "MLW_ALKALINE_SCRUBBER"]
UncertaintyFlag: TypeAlias = Literal[
    "MEASURED", "MODEL_PREDICTED", "ENGINEERING_ESTIMATE"
]
VerificationStatus: TypeAlias = Literal[
    "ANCHOR_GIVEN", "LITERATURE_VERIFIED", "PENDING_VERIFICATION"
]

Composition: TypeAlias = dict[str, float]
"""组分 -> wt% 的映射；键名取自 dataset_info.component_universe。"""


def _normalize_composition(field_name: str, value: Any) -> Composition:
    """校验并规范化一组氧化物组成（wt%）。

    只做结构性校验：键名非空、数值有限、非负、非空映射；归一性在
    ``RecipeRecord`` 的模型级校验中统一检查，需要全部字段就位。
    """
    if not isinstance(value, dict):
        raise ValueError(
            f"{field_name} 必须是 {{组分: wt%}} 映射，当前为 {type(value).__name__}"
        )

    normalized: Composition = {}
    for component, amount in value.items():
        component_key = str(component).strip()
        if not component_key:
            raise ValueError(f"{field_name} 存在空组分键名")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise ValueError(
                f"{field_name}.{component_key} 必须是数值，当前为 {amount!r}"
            )
        amount_value = float(amount)
        if not math.isfinite(amount_value):
            raise ValueError(
                f"{field_name}.{component_key} 必须是有限数值，当前为 {amount!r}"
            )
        if amount_value < 0.0:
            raise ValueError(f"{field_name}.{component_key} 不得为负值：{amount_value}")
        normalized[component_key] = amount_value

    if not normalized:
        raise ValueError(f"{field_name} 不能为空映射")
    return normalized


# ---------------------------------------------------------------------------
# 数据集元信息
# ---------------------------------------------------------------------------
class DatasetInfo(BaseModel):
    """seed_recipes.yaml -> dataset_info。

    legend / field_notes / component_universe 等结构化说明通过 extra="allow"
    原样保留，避免把“数据说明”丢在加载环节。
    """

    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    schema_version: str = Field(min_length=1)
    record_count: int | None = Field(default=None, ge=0)
    last_updated: str | None = None
    disclaimer: str = Field(
        min_length=1,
        description="硬性规则 5：对外报告必须转引该声明，因此不允许为空。",
    )
    source_policy: str | None = None
    component_universe: list[str] = Field(default_factory=list)

    @field_validator("component_universe")
    @classmethod
    def _check_universe(cls, value: list[str]) -> list[str]:
        universe = [component.strip() for component in value]
        if any(not component for component in universe):
            raise ValueError("component_universe 存在空组分名")
        if len(set(universe)) != len(universe):
            raise ValueError("component_universe 存在重复组分名")
        return universe


# ---------------------------------------------------------------------------
# 单条配方记录
# ---------------------------------------------------------------------------
class MeasuredProperties(BaseModel):
    """实测/推算性能数据（seed_recipes.yaml -> records[i].measured_properties）。

    键名后缀即单位（``_wt_pct`` / ``_pa_s`` / ``_s_per_m`` / ``_c``），是后续
    占位性能函数的固定入参名（AGENT_GUIDE.md 硬性规则 3）：本模型因此使用显式
    字段保留这些键，无数据时取 ``None``（对应 YAML 中的 null），不删键、不改键。
    允许额外键（extra="allow"），便于后续实测字段扩展而不破坏加载。
    """

    model_config = ConfigDict(extra="allow")

    viscosity_1150c_pa_s: float | None = None
    conductivity_1150c_s_per_m: float | None = None
    liquidus_temp_c: float | None = None
    so3_limit_wt_pct: float | None = None
    so3_in_glass_wt_pct: float | None = None
    nepheline_probability: float | None = Field(default=None, ge=0.0, le=1.0)
    zro2_wt_pct: float | None = None
    zro2_saturation_wt_pct: float | None = None
    so3_margin_wt_pct: float | None = None
    active_constraints: list[str] = Field(default_factory=list)


class RecipeRecord(BaseModel):
    """一条玻璃固化配方记录（seed_recipes.yaml -> records[i]）。"""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )

    record_id: str = Field(min_length=1, description="记录唯一标识")
    source_type: SourceType
    source_citation: str = Field(
        min_length=1,
        description="硬性规则 1：必须可追溯到 DOI / 报告号 / 标准号 / 工程代号。",
    )
    waste_type: WasteType
    waste_oxide_composition: Composition | None = Field(
        default=None,
        description="废物煅烧后氧化物基准 wt%；null 表示未装载废物的基线玻璃。",
    )
    additive_composition: Composition = Field(
        description="基础玻璃/玻璃珠添加剂氧化物基准 wt%，归一为 100。"
    )
    final_glass_composition: Composition = Field(
        description="final = waste_loading * waste + (1 - waste_loading) * additive。"
    )
    waste_loading: float = Field(
        ge=0.0, le=1.0, description="质量包容量，0-1 之间的浮点数。"
    )
    measured_properties: MeasuredProperties
    uncertainty_flag: UncertaintyFlag
    verification_status: VerificationStatus = "PENDING_VERIFICATION"
    processing_notes: str | None = None

    @field_validator("waste_oxide_composition", mode="before")
    @classmethod
    def _validate_optional_composition(cls, value: Any) -> Composition | None:
        if value is None:
            return None
        return _normalize_composition("waste_oxide_composition", value)

    @field_validator("additive_composition", "final_glass_composition", mode="before")
    @classmethod
    def _validate_required_composition(
        cls, value: Any, info: ValidationInfo
    ) -> Composition:
        if value is None:
            raise ValueError(f"{info.field_name} 为必填项，不能为 null")
        return _normalize_composition(str(info.field_name), value)

    @model_validator(mode="after")
    def _check_composition_mass_balance(self) -> RecipeRecord:
        """三条组成必须各自归一为 100 wt%（field_notes 的硬性口径）。"""
        for field_name in (
            "waste_oxide_composition",
            "additive_composition",
            "final_glass_composition",
        ):
            composition = getattr(self, field_name)
            if composition is None:
                continue
            total = math.fsum(composition.values())
            if (
                abs(total - TARGET_COMPOSITION_SUM_WT_PCT)
                > COMPOSITION_SUM_TOLERANCE_WT_PCT
            ):
                raise ValueError(
                    f"{self.record_id}.{field_name} 总和 {total:.3f} wt% 未归一为 "
                    f"{TARGET_COMPOSITION_SUM_WT_PCT:g} ± "
                    f"{COMPOSITION_SUM_TOLERANCE_WT_PCT} wt%"
                )
        return self

    @property
    def is_waste_loaded(self) -> bool:
        """是否装载废物（waste_loading = 0 的基线玻璃返回 False）。"""
        return self.waste_loading > 0.0

    @property
    def has_waste_composition(self) -> bool:
        """是否给出了废物组成（基线玻璃为 False）。"""
        return bool(self.waste_oxide_composition)


# ---------------------------------------------------------------------------
# 数据集与加载器
# ---------------------------------------------------------------------------
class RecipeDataset(BaseModel):
    """seed_recipes.yaml 的 records + dataset_info 视图。

    顶层 ``constraint_anchors`` / ``verification_todo`` 属于阈值层（rules.yaml 的
    初始数据来源），不在本模型职责内，通过 extra="ignore" 显式跳过。
    """

    model_config = ConfigDict(extra="ignore")

    dataset_info: DatasetInfo
    records: list[RecipeRecord] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_dataset_consistency(self) -> RecipeDataset:
        record_ids = [record.record_id for record in self.records]
        duplicated = sorted({rid for rid in record_ids if record_ids.count(rid) > 1})
        if duplicated:
            raise ValueError(f"record_id 重复：{', '.join(duplicated)}")

        declared = self.dataset_info.record_count
        if declared is not None and declared != len(self.records):
            raise ValueError(
                f"dataset_info.record_count={declared} 与实际记录数 "
                f"{len(self.records)} 不一致"
            )

        universe = set(self.dataset_info.component_universe)
        if universe:
            for record in self.records:
                for field_name in (
                    "waste_oxide_composition",
                    "additive_composition",
                    "final_glass_composition",
                ):
                    composition = getattr(record, field_name) or {}
                    undeclared = sorted(set(composition) - universe)
                    if undeclared:
                        raise ValueError(
                            f"{record.record_id}.{field_name} 出现 component_universe "
                            f"未声明的组分：{', '.join(undeclared)}"
                        )
        return self

    @property
    def record_count(self) -> int:
        """实际加载到的记录数。"""
        return len(self.records)

    def get(self, record_id: str) -> RecipeRecord:
        """按 record_id 取记录，缺失时抛出 KeyError。"""
        for record in self.records:
            if record.record_id == record_id:
                return record
        raise KeyError(f"未找到 record_id={record_id!r} 的配方记录")


def load_recipe_dataset(path: str | Path | None = None) -> RecipeDataset:
    """读取 YAML 并校验为 :class:`RecipeDataset`。

    Args:
        path: YAML 路径；为 None 时使用根目录的 ``seed_recipes.yaml``。

    Raises:
        FileNotFoundError: 文件不存在。
        ValueError: 顶层结构不是映射，或缺少 records / dataset_info。
        pydantic.ValidationError: 记录或数据集元信息未通过校验。
    """
    yaml_path = Path(path) if path is not None else RECIPES_PATH
    if not yaml_path.is_file():
        raise FileNotFoundError(f"未找到配方知识库 YAML：{yaml_path}")

    document = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(
            f"{yaml_path} 顶层结构必须是映射，当前为 {type(document).__name__}"
        )

    records = document.get("records")
    if not isinstance(records, list):
        raise ValueError(f"{yaml_path} 缺少 records 列表")
    dataset_info = document.get("dataset_info")
    if not isinstance(dataset_info, dict):
        raise ValueError(f"{yaml_path} 缺少 dataset_info 映射")

    return RecipeDataset.model_validate(
        {"dataset_info": dataset_info, "records": records}
    )


def load_recipes(path: str | Path | None = None) -> list[RecipeRecord]:
    """读取根目录 ``seed_recipes.yaml`` 并返回校验通过的配方记录列表。

    这是本模块对外的主入口；每条记录都已完成溯源字段、包容量区间、
    组成归一（100 ± 0.1 wt%）与组分声明校验。
    """
    return load_recipe_dataset(path).records


def mixture_deviation(record: RecipeRecord) -> dict[str, float]:
    """逐组分计算 final 相对 ``wl * waste + (1 - wl) * additive`` 的偏差（wt%）。

    正值为 final 偏高。基线玻璃（waste_loading = 0 且无废物组成）同样适用：
    此时期望值退化为添加剂组成本身。
    """
    waste = record.waste_oxide_composition or {}
    additive = record.additive_composition
    final = record.final_glass_composition
    waste_loading = record.waste_loading

    components = sorted(set(waste) | set(additive) | set(final))
    return {
        component: final.get(component, 0.0)
        - (
            waste_loading * waste.get(component, 0.0)
            + (1.0 - waste_loading) * additive.get(component, 0.0)
        )
        for component in components
    }


def max_mixture_deviation(record: RecipeRecord) -> float:
    """返回 :func:`mixture_deviation` 的绝对值最大项（wt%）。"""
    deviations = mixture_deviation(record)
    return max((abs(value) for value in deviations.values()), default=0.0)
