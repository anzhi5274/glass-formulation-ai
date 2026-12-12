"""临时校验脚本：解析 seed_recipes.yaml 并做结构与一致性检查。运行后删除。"""
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print("MISSING_PYYAML")
    sys.exit(2)

P = Path(__file__).with_name("seed_recipes.yaml")
doc = yaml.safe_load(P.read_text(encoding="utf-8"))

REQUIRED = [
    "record_id", "source_type", "source_citation", "waste_type",
    "waste_oxide_composition", "additive_composition", "final_glass_composition",
    "waste_loading", "measured_properties", "uncertainty_flag",
]
OPTIONAL = ["verification_status", "processing_notes"]
SOURCE_TYPES = {"PATENT", "JOURNAL", "REPORT", "DATABASE"}
WASTE_TYPES = {"LAW", "HLW", "MLW_ALKALINE_SCRUBBER"}
FLAGS = {"MEASURED", "MODEL_PREDICTED", "ENGINEERING_ESTIMATE"}
STATUS = {"ANCHOR_GIVEN", "LITERATURE_VERIFIED", "PENDING_VERIFICATION"}

errors, warns, lines = [], [], []

lines.append(f"top-level keys: {sorted(doc.keys())}")
info = doc.get("dataset_info", {})
lines.append(f"dataset_info.record_count = {info.get('record_count')}  version = {info.get('version')}")
recs = doc.get("records") or []
lines.append(f"records parsed = {len(recs)}")
if len(recs) < 8:
    errors.append(f"记录数 {len(recs)} < 8")
if info.get("record_count") != len(recs):
    errors.append("dataset_info.record_count 与实际记录数不一致")

ids = set()
for r in recs:
    rid = r.get("record_id")
    tag = rid or "<no-id>"
    for k in REQUIRED:
        if k not in r:
            errors.append(f"{tag}: 缺少必填字段 {k}")
    for k in OPTIONAL:
        if k not in r:
            warns.append(f"{tag}: 缺少溯源字段 {k}")
    if rid in ids:
        errors.append(f"{tag}: record_id 重复")
    ids.add(rid)
    if r.get("source_type") not in SOURCE_TYPES:
        errors.append(f"{tag}: source_type 非法 {r.get('source_type')}")
    if r.get("waste_type") not in WASTE_TYPES:
        errors.append(f"{tag}: waste_type 非法 {r.get('waste_type')}")
    if r.get("uncertainty_flag") not in FLAGS:
        errors.append(f"{tag}: uncertainty_flag 非法 {r.get('uncertainty_flag')}")
    if r.get("verification_status") not in STATUS:
        errors.append(f"{tag}: verification_status 非法 {r.get('verification_status')}")
    if not r.get("source_citation"):
        errors.append(f"{tag}: source_citation 为空（硬性规则 1）")

    wl = r.get("waste_loading")
    if not isinstance(wl, (int, float)) or not 0.0 <= float(wl) <= 1.0:
        errors.append(f"{tag}: waste_loading 越界 {wl}")

    waste = r.get("waste_oxide_composition") or {}
    add = r.get("additive_composition") or {}
    final = r.get("final_glass_composition") or {}

    for name, comp in (("waste", waste), ("additive", add), ("final", final)):
        if comp:
            s = sum(float(v) for v in comp.values())
            if abs(s - 100.0) > 0.1:
                errors.append(f"{tag}: {name} 总和 {s:.3f} != 100")
            else:
                lines.append(f"  {tag:26s} {name:8s} sum={s:.3f}  n={len(comp)}")

    if wl and waste and add and final:
        keys = set(waste) | set(add) | set(final)
        worst, worst_k = 0.0, None
        for k in keys:
            expect = float(wl) * float(waste.get(k, 0.0)) + (1 - float(wl)) * float(add.get(k, 0.0))
            got = float(final.get(k, 0.0))
            d = abs(expect - got)
            if d > worst:
                worst, worst_k = d, k
        if worst > 0.05:
            errors.append(f"{tag}: 混合一致性最差分量 {worst_k} 偏差 {worst:.3f} wt%")
        else:
            lines.append(f"  {tag:26s} mix-consistency max_err={worst:.3f} wt% ({worst_k})")
    if wl == 0.0 and waste is not None:
        warns.append(f"{tag}: waste_loading=0 但 waste_oxide_composition 非 null")

anchors = doc.get("constraint_anchors") or []
lines.append(f"constraint_anchors parsed = {len(anchors)}")
aids = [a.get("anchor_id") for a in anchors]
if len(set(aids)) != len(aids):
    errors.append("anchor_id 重复")
for a in anchors:
    if not a.get("source_citation"):
        errors.append(f"{a.get('anchor_id')}: source_citation 为空（硬性规则 1）")
    if a.get("uncertainty_flag") not in FLAGS:
        errors.append(f"{a.get('anchor_id')}: uncertainty_flag 非法")
rules = {a.get("tied_rule") for a in anchors}
for need in ("H2", "H3"):
    if need not in rules:
        errors.append(f"constraint_anchors 缺少 {need} 绑定锚点")

todo = doc.get("verification_todo") or []
lines.append(f"verification_todo parsed = {len(todo)}")
if not info.get("disclaimer"):
    errors.append("dataset_info.disclaimer 为空（硬性规则 5）")

print("\n".join(lines))
print("-" * 60)
for w in warns:
    print(f"[WARN] {w}")
for e in errors:
    print(f"[FAIL] {e}")
print("-" * 60)
print(f"RESULT: {'FAIL' if errors else 'PASS'}  errors={len(errors)} warnings={len(warns)}")
