"""seed_recipes.yaml 加载与校验的单元测试。

对应 AGENT_GUIDE.md 硬性规则 1（溯源字段必填）、规则 4（每个模块附带可运行
pytest）、规则 5（必须携带免责声明），以及 seed_recipes.yaml -> dataset_info.
field_notes 中“组成归一为 100”“混合一致性误差 < 0.1 wt%”的口径。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from src.models import (
    COMPOSITION_SUM_TOLERANCE_WT_PCT,
    RECIPES_PATH,
    MeasuredProperties,
    RecipeDataset,
    RecipeRecord,
    load_recipe_dataset,
    load_recipes,
    max_mixture_deviation,
)

EXPECTED_RECORD_IDS = [
    "US-Hanford-LAW-01",
    "US-Hanford-LAW-02",
    "US-Hanford-LAW-03",
    "US-SRS-DWPF-HLW-01",
    "CN-CIAE-BASEGLASS-01",
    "CN-CIAE-MLW-SCRUBBER-01",
    "CN-CIAE-MLW-SCRUBBER-02",
    "CN-CIAE-HLW-ZR-01",
]

EXPECTED_WASTE_LOADING = {
    "US-Hanford-LAW-01": 0.20,
    "US-Hanford-LAW-02": 0.26,
    "US-Hanford-LAW-03": 0.30,
    "US-SRS-DWPF-HLW-01": 0.32,
    "CN-CIAE-BASEGLASS-01": 0.0,
    "CN-CIAE-MLW-SCRUBBER-01": 0.10,
    "CN-CIAE-MLW-SCRUBBER-02": 0.20,
    "CN-CIAE-HLW-ZR-01": 0.30,
}

# field_notes：final = wl * waste + (1 - wl) * additive，tests 必须校验误差 < 0.1 wt%
MIX_TOLERANCE_WT_PCT = 0.1

# field_notes：带单位后缀的性能键是占位性能函数的固定入参名，键本身必须保留（值可 null）
FIXED_PROPERTY_KEYS = (
    "viscosity_1150c_pa_s",
    "conductivity_1150c_s_per_m",
    "so3_limit_wt_pct",
    "so3_in_glass_wt_pct",
    "zro2_wt_pct",
)

UNCERTAINTY_FLAGS = {"MEASURED", "MODEL_PREDICTED", "ENGINEERING_ESTIMATE"}
VERIFICATION_STATUSES = {"ANCHOR_GIVEN", "LITERATURE_VERIFIED", "PENDING_VERIFICATION"}


def _minimal_record_payload() -> dict[str, Any]:
    """一条自洽的最小记录：三条组成归一为 100，且 final 与混合计算结果一致。"""
    return {
        "record_id": "TEST-CASE-01",
        "source_type": "REPORT",
        "source_citation": "单元测试来源，工程代号 TEST-CASE",
        "waste_type": "MLW_ALKALINE_SCRUBBER",
        "waste_oxide_composition": {"Na2O": 60.0, "SO3": 40.0},
        "additive_composition": {"SiO2": 55.0, "B2O3": 20.0, "Na2O": 25.0},
        # 0.1 * waste + 0.9 * additive
        "final_glass_composition": {
            "SiO2": 49.5,
            "B2O3": 18.0,
            "Na2O": 28.5,
            "SO3": 4.0,
        },
        "waste_loading": 0.1,
        "measured_properties": {"viscosity_1150c_pa_s": 3.0},
        "uncertainty_flag": "ENGINEERING_ESTIMATE",
    }


def _minimal_document() -> dict[str, Any]:
    return {
        "dataset_info": {
            "name": "单元测试数据集",
            "version": "0.0.1",
            "schema_version": "1.0",
            "record_count": 1,
            "last_updated": "2026-12-12",
            "disclaimer": "本工具输出为工程参考，关键阈值需经目标废液体系实测校准。",
            "component_universe": ["SiO2", "B2O3", "Na2O", "SO3"],
        },
        "records": [_minimal_record_payload()],
        # 顶层阈值锚点属于 rules 层，加载器应忽略而不是报错
        "constraint_anchors": [],
    }


def _write_yaml(path: Path, document: dict[str, Any]) -> Path:
    path.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


@pytest.fixture(scope="module")
def dataset() -> RecipeDataset:
    return load_recipe_dataset()


@pytest.fixture(scope="module")
def records(dataset: RecipeDataset) -> list[RecipeRecord]:
    return dataset.records


@pytest.fixture(scope="module")
def by_id(records: list[RecipeRecord]) -> dict[str, RecipeRecord]:
    return {record.record_id: record for record in records}


# ---------------------------------------------------------------------------
# 读取：种子集必须完整、按序、可解析
# ---------------------------------------------------------------------------
def test_default_path_points_to_repo_root_file():
    assert RECIPES_PATH.name == "seed_recipes.yaml"
    assert RECIPES_PATH.is_file()


def test_load_recipes_reads_all_seed_records(
    dataset: RecipeDataset, records: list[RecipeRecord]
):
    assert isinstance(dataset, RecipeDataset)
    assert len(records) == len(EXPECTED_RECORD_IDS)
    assert dataset.dataset_info.record_count == len(records)
    assert [record.record_id for record in records] == EXPECTED_RECORD_IDS
    assert all(isinstance(record, RecipeRecord) for record in records)


def test_load_recipes_accepts_explicit_path():
    loaded = load_recipes(RECIPES_PATH)
    assert [record.record_id for record in loaded] == EXPECTED_RECORD_IDS


def test_dataset_info_carries_disclaimer(dataset: RecipeDataset):
    """硬性规则 5：报告必须能转引 dataset_info.disclaimer。"""
    info = dataset.dataset_info
    assert info.name
    assert info.version == "0.1.0"
    assert info.schema_version == "1.0"
    assert "工程参考" in info.disclaimer
    assert "SiO2" in info.component_universe


def test_dataset_get_by_record_id(dataset: RecipeDataset):
    record = dataset.get("CN-CIAE-MLW-SCRUBBER-01")
    assert record.waste_type == "MLW_ALKALINE_SCRUBBER"
    with pytest.raises(KeyError):
        dataset.get("NOT-EXIST")


# ---------------------------------------------------------------------------
# 校验：组成归一、包容量区间、混合一致性
# ---------------------------------------------------------------------------
def test_compositions_are_normalized_to_100(records: list[RecipeRecord]):
    for record in records:
        for field_name in (
            "waste_oxide_composition",
            "additive_composition",
            "final_glass_composition",
        ):
            composition = getattr(record, field_name)
            if composition is None:
                continue
            assert composition, f"{record.record_id}.{field_name} 为空映射"
            assert sum(composition.values()) == pytest.approx(
                100.0, abs=COMPOSITION_SUM_TOLERANCE_WT_PCT
            ), f"{record.record_id}.{field_name} 未归一为 100 wt%"
            assert all(value >= 0.0 for value in composition.values())


def test_waste_loading_matches_seed_values(by_id: dict[str, RecipeRecord]):
    assert set(by_id) == set(EXPECTED_WASTE_LOADING)
    for record_id, expected in EXPECTED_WASTE_LOADING.items():
        record = by_id[record_id]
        assert record.waste_loading == pytest.approx(expected)
        assert 0.0 <= record.waste_loading <= 1.0


def test_mixture_consistency_within_tolerance(records: list[RecipeRecord]):
    loaded = [record for record in records if record.is_waste_loaded]
    assert len(loaded) == 7
    for record in loaded:
        assert max_mixture_deviation(record) < MIX_TOLERANCE_WT_PCT, record.record_id


def test_baseline_glass_has_no_waste(by_id: dict[str, RecipeRecord]):
    record = by_id["CN-CIAE-BASEGLASS-01"]
    assert record.waste_loading == 0.0
    assert record.is_waste_loaded is False
    assert record.waste_oxide_composition is None
    assert record.has_waste_composition is False
    assert record.additive_composition == record.final_glass_composition
    assert max_mixture_deviation(record) == pytest.approx(0.0, abs=1e-9)


def test_traceability_fields_present(records: list[RecipeRecord]):
    """硬性规则 1：每条记录的数值都必须可溯源并带不确定性标记。"""
    for record in records:
        assert record.source_citation.strip(), record.record_id
        assert record.uncertainty_flag in UNCERTAINTY_FLAGS
        assert record.verification_status in VERIFICATION_STATUSES


# ---------------------------------------------------------------------------
# 性能字段：固定键保留、null 转 None、类型化
# ---------------------------------------------------------------------------
def test_measured_properties_are_typed(records: list[RecipeRecord]):
    for record in records:
        assert isinstance(record.measured_properties, MeasuredProperties)
        dumped = record.measured_properties.model_dump()
        for key in FIXED_PROPERTY_KEYS:
            assert key in dumped, f"{record.record_id} 缺少固定性能键 {key}"


def test_raw_yaml_keeps_null_property_keys():
    """field_notes：无数据时键本身保留、值写 null。"""
    raw = yaml.safe_load(RECIPES_PATH.read_text(encoding="utf-8"))
    raw_records = {item["record_id"]: item for item in raw["records"]}
    for record_id in EXPECTED_RECORD_IDS:
        properties = raw_records[record_id]["measured_properties"]
        for key in FIXED_PROPERTY_KEYS:
            assert key in properties, f"{record_id} 在 YAML 中缺少固定性能键 {key}"


def test_null_properties_become_none(by_id: dict[str, RecipeRecord]):
    properties = by_id["US-SRS-DWPF-HLW-01"].measured_properties
    assert properties.viscosity_1150c_pa_s == pytest.approx(6.0)
    assert properties.so3_limit_wt_pct is None
    assert properties.so3_in_glass_wt_pct == pytest.approx(0.0)
    assert properties.zro2_saturation_wt_pct == pytest.approx(4.0)


def test_active_constraints_are_typed(by_id: dict[str, RecipeRecord]):
    assert by_id["US-Hanford-LAW-03"].measured_properties.active_constraints == ["ZrO2"]
    assert by_id["CN-CIAE-MLW-SCRUBBER-02"].measured_properties.active_constraints == [
        "SO3"
    ]
    assert by_id["CN-CIAE-MLW-SCRUBBER-01"].measured_properties.active_constraints == []


def test_so3_margin_sign_matches_limit(by_id: dict[str, RecipeRecord]):
    for record_id in ("CN-CIAE-MLW-SCRUBBER-01", "CN-CIAE-MLW-SCRUBBER-02"):
        properties = by_id[record_id].measured_properties
        assert properties.so3_limit_wt_pct is not None
        assert properties.so3_in_glass_wt_pct is not None
        assert properties.so3_margin_wt_pct == pytest.approx(
            properties.so3_limit_wt_pct - properties.so3_in_glass_wt_pct, abs=1e-6
        )

    feasible = by_id["CN-CIAE-MLW-SCRUBBER-01"].measured_properties
    supra_limit = by_id["CN-CIAE-MLW-SCRUBBER-02"].measured_properties
    assert feasible.so3_margin_wt_pct > 0.0
    assert supra_limit.so3_margin_wt_pct < 0.0
    assert supra_limit.so3_in_glass_wt_pct > supra_limit.so3_limit_wt_pct


# ---------------------------------------------------------------------------
# 模型层校验：非法数据必须被拒绝
# ---------------------------------------------------------------------------
def test_minimal_payload_is_valid():
    record = RecipeRecord.model_validate(_minimal_record_payload())
    assert record.verification_status == "PENDING_VERIFICATION"
    assert record.is_waste_loaded is True
    assert record.processing_notes is None
    assert max_mixture_deviation(record) == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("record_id", ""),
        ("source_citation", ""),
        ("source_type", "BLOG"),
        ("waste_type", "LLW"),
        ("uncertainty_flag", "GUESS"),
        ("verification_status", "DONE"),
        ("waste_loading", 1.5),
        ("waste_loading", -0.01),
        ("measured_properties", {"nepheline_probability": 1.5}),
        ("unknown_field", 1),
    ],
)
def test_invalid_field_is_rejected(field: str, bad_value: Any):
    payload = _minimal_record_payload()
    payload[field] = bad_value
    with pytest.raises(ValidationError):
        RecipeRecord.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "bad_composition"),
    [
        ("additive_composition", {"SiO2": 55.0, "B2O3": 20.0, "Na2O": 24.0}),  # 99 wt%
        ("additive_composition", {"SiO2": 120.0, "B2O3": 20.0}),  # 140 wt%
        ("final_glass_composition", {"SiO2": 100.0, "Na2O": -1.0}),  # 负值
        ("waste_oxide_composition", {}),  # 空映射
        ("waste_oxide_composition", {"Na2O": "60"}),  # 非数值
    ],
)
def test_invalid_composition_is_rejected(field: str, bad_composition: Any):
    payload = _minimal_record_payload()
    payload[field] = bad_composition
    with pytest.raises(ValidationError):
        RecipeRecord.model_validate(payload)


def test_null_required_composition_is_rejected():
    payload = _minimal_record_payload()
    payload["additive_composition"] = None
    with pytest.raises(ValidationError):
        RecipeRecord.model_validate(payload)


# ---------------------------------------------------------------------------
# 加载器：路径解析与文件级错误处理
# ---------------------------------------------------------------------------
def test_missing_file_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_recipes(tmp_path / "seed_recipes.yaml")


def test_load_from_custom_path(tmp_path: Path):
    path = _write_yaml(tmp_path / "recipes.yaml", _minimal_document())
    loaded = load_recipes(path)
    assert [record.record_id for record in loaded] == ["TEST-CASE-01"]
    assert loaded[0].source_citation.startswith("单元测试来源")


def test_record_count_mismatch_is_rejected(tmp_path: Path):
    document = _minimal_document()
    document["dataset_info"]["record_count"] = 2
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValidationError, match="record_count"):
        load_recipe_dataset(path)


def test_duplicate_record_id_is_rejected(tmp_path: Path):
    document = _minimal_document()
    document["records"] = [
        _minimal_record_payload(),
        _minimal_record_payload(),
    ]
    document["dataset_info"]["record_count"] = 2
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValidationError, match="重复"):
        load_recipe_dataset(path)


def test_undeclared_component_is_rejected(tmp_path: Path):
    document = _minimal_document()
    record = document["records"][0]
    record["additive_composition"] = {
        "SiO2": 55.0,
        "B2O3": 20.0,
        "Na2O": 25.0,
        "Unobtainium2O3": 0.0,
    }
    record["final_glass_composition"]["Unobtainium2O3"] = 0.0
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValidationError, match="component_universe"):
        load_recipe_dataset(path)


def test_invalid_record_in_file_is_rejected(tmp_path: Path):
    document = _minimal_document()
    document["records"][0]["waste_loading"] = 1.5
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValidationError):
        load_recipes(path)


def test_missing_disclaimer_is_rejected(tmp_path: Path):
    """硬性规则 5：缺少免责声明时数据集不可加载。"""
    document = _minimal_document()
    document["dataset_info"].pop("disclaimer")
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValidationError):
        load_recipes(path)


def test_non_mapping_document_is_rejected(tmp_path: Path):
    path = tmp_path / "list.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ValueError, match="顶层结构"):
        load_recipes(path)


def test_missing_records_is_rejected(tmp_path: Path):
    document = _minimal_document()
    document.pop("records")
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValueError, match="records"):
        load_recipes(path)


def test_missing_dataset_info_is_rejected(tmp_path: Path):
    document = _minimal_document()
    document.pop("dataset_info")
    path = _write_yaml(tmp_path / "recipes.yaml", document)
    with pytest.raises(ValueError, match="dataset_info"):
        load_recipes(path)


