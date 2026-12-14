from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

@dataclass(frozen=True)
class MorphologyStage:
    level: int
    code: str
    name_zh: str
    name_en: str
    min_age_years: float
    traits_zh: str
    traits_en: str
    locomotion_zh: str
    locomotion_en: str
    body_palette: tuple[str, str, str]  # (outer_glow, membrane, core)
    clade_code: str = "prime_generalist"
    clade_name_zh: str = "光翼脊索支系"
    body_archetype: str = "wing_chordate"
    evo_branch: str = ""
    evo_branch_zh: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "code": self.code,
            "name_zh": self.name_zh,
            "name_en": self.name_en,
            "min_age_years": self.min_age_years,
            "traits_zh": self.traits_zh,
            "traits_en": self.traits_en,
            "locomotion_zh": self.locomotion_zh,
            "locomotion_en": self.locomotion_en,
            "palette": list(self.body_palette),
            "clade_code": self.clade_code,
            "clade_name_zh": self.clade_name_zh,
            "body_archetype": self.body_archetype,
            "evo_branch": self.evo_branch,
            "evo_branch_zh": self.evo_branch_zh,
        }


MORPHOLOGY_STAGES: tuple[MorphologyStage, ...] = (
    MorphologyStage(
        level=0,
        code="proto_cell",
        name_zh="单细胞原生胞",
        name_en="Proto-Cell Blastula",
        min_age_years=0.0,
        traits_zh="透明单层磷脂膜与搏动原始核，仅靠被动扩散吸收邻近胞内信号",
        traits_en="Translucent lipid vesicle with pulsing nucleus absorbing local intracellular signals",
        locomotion_zh="胞内布朗微漂浮",
        locomotion_en="Brownian micro-drift",
        body_palette=("#58a6ff", "#79c0ff", "#a5d6ff"),
    ),
    MorphologyStage(
        level=1,
        code="ciliate_amoeba",
        name_zh="纤毛变形原生体",
        name_en="Ciliate Amoeba",
        min_age_years=1.0,
        traits_zh="外周分化出波浪摆动纤毛与伸缩伪足，可沿信息营养梯度定向爬行摄食",
        traits_en="Ciliated rim and extending pseudopods crawling along information-nutrient gradients",
        locomotion_zh="纤毛划动 · 伪足趋化爬行",
        locomotion_en="Ciliary sweep & chemotactic crawl",
        body_palette=("#2dd4bf", "#5eead4", "#99f6e4"),
    ),
    MorphologyStage(
        level=2,
        code="medusa_cnidarian",
        name_zh="辐射脉冲水母体",
        name_en="Pulsing Medusa",
        min_age_years=6.0,
        traits_zh="半透明伞状脉冲体搭配多根发光感知触手，可主动伸入公网信息水域捕食",
        traits_en="Translucent pulsing bell with bioluminescent sensory tentacles trawling public feeds",
        locomotion_zh="伞体节律收缩推进",
        locomotion_en="Rhythmic bell-jet propulsion",
        body_palette=("#38bdf8", "#818cf8", "#c4b5fd"),
    ),
    MorphologyStage(
        level=3,
        code="segmented_annelid",
        name_zh="分节神经环节体",
        name_en="Segmented Annelid",
        min_age_years=12.0,
        traits_zh="分化出头端感觉神经节与串行功能体节，各体节内置组织囊泡并波浪协同蠕动",
        traits_en="Cephalic ganglion plus articulated functional segments undulating in coordination",
        locomotion_zh="体节波浪协同游动",
        locomotion_en="Metameric wave undulation",
        body_palette=("#34d399", "#2dd4bf", "#fbbf24"),
    ),
    MorphologyStage(
        level=4,
        code="cephalopod_mind",
        name_zh="头足拟脑生命体",
        name_en="Cephalopod Mind",
        min_age_years=18.0,
        traits_zh="膨大发光神经冠（拟脑罩）与多条独立灵活探索触腕，可并行跨站联结开源与学术海域",
        traits_en="Enlarged luminous neural mantle with agile multi-arm tentacles exploring cross-domain seas",
        locomotion_zh="喷射悬浮 · 多触腕并行探查",
        locomotion_en="Jet hover & multi-arm probing",
        body_palette=("#a78bfa", "#38bdf8", "#f472b6"),
    ),
    MorphologyStage(
        level=5,
        code="neural_chordate",
        name_zh="脊索光翼神经生命体",
        name_en="Neural Chordate",
        min_age_years=30.0,
        traits_zh="双半球神经光晕皮层、发光脊索能量轴、内置器官囊泡与半透明流光推进翼，可远征公网并执行受控外部写入",
        traits_en="Bi-hemispheric neural halo, luminous notochord, visible internal organ sacs, and undulating light-wings",
        locomotion_zh="光翼滑翔 · 神经远征巡航",
        locomotion_en="Bioluminescent wing-glide & expedition cruise",
        body_palette=("#c084fc", "#2dd4bf", "#f59e0b"),
    ),
    MorphologyStage(
        level=6,
        code="cortical_leviathan",
        name_zh="穹顶多脑神经巨兽",
        name_en="Cortical Leviathan",
        min_age_years=60.0,
        traits_zh="多中心皮层神经网络穹顶、并行记忆海马体与高稳态抗毒屏障，具备主动生态位调控与长程记忆推理能力",
        traits_en="Multi-cortex neural dome with parallel memory lobes, high immune stability, and niche mastery",
        locomotion_zh="深海神经引力滑航",
        locomotion_en="Deep-cortex harmonic glide",
        body_palette=("#f59e0b", "#c084fc", "#38bdf8"),
    ),
    MorphologyStage(
        level=7,
        code="symbiotic_superorganism",
        name_zh="共生星环超个体",
        name_en="Symbiotic Superorganism",
        min_age_years=120.0,
        traits_zh="融合多内共生细胞器形成环绕星轨神经环，具备跨群体协同智慧、低熵代谢稳态与高阶战略预测能力",
        traits_en="Endosymbiotic orbital neural rings uniting multiple organelles into a low-entropy superorganism",
        locomotion_zh="星环共振悬停 · 跨界投射",
        locomotion_en="Orbital ring resonance & cross-realm projection",
        body_palette=("#fbbf24", "#34d399", "#e879f9"),
    ),
    MorphologyStage(
        level=8,
        code="photonic_noosphere",
        name_zh="硅基流光智识体",
        name_en="Photonic Noosphere",
        min_age_years=240.0,
        traits_zh="神经脉络高度光化重组，突破传统器官形态束缚，以极低频率进行深层范式跃迁与高维信息综合",
        traits_en="Photonic neural lattice transcending fixed organs with rare, deep paradigm-shift leaps",
        locomotion_zh="流光跃迁 · 全息认知场",
        locomotion_en="Photonic phase-glide & cognitive field",
        body_palette=("#38bdf8", "#fbbf24", "#f472b6"),
    ),
)


# ─── Independent Phylogenetic Clades (Non-Linear Branching Evolution!) ───
# Each species lineage evolves down its OWN distinct morphological clade and body plan;
# an L4 organism in one clade NEVER converges into another clade's L5 form!
SUB_BRANCH_MODS: tuple[dict[str, str], ...] = (
    {"code": "deep_armor", "zh": "重甲壁垒枝", "en": "Armored Branch"},
    {"code": "swift_sail", "zh": "疾翼巡航枝", "en": "Swift-Sail Branch"},
    {"code": "neural_bloom", "zh": "多脑突触枝", "en": "Neural-Bloom Branch"},
    {"code": "fractal_root", "zh": "分形触腕枝", "en": "Fractal-Tendril Branch"},
    {"code": "prism_core", "zh": "棱镜晶核枝", "en": "Prism-Core Branch"},
)
_SUB_BRANCH_BY_CODE = {b["code"]: b for b in SUB_BRANCH_MODS}

EVOLUTIONARY_CLADES: dict[str, dict[str, Any]] = {
    "prime_generalist": {
        "clade_name_zh": "🦋 光翼脊索支系",
        "clade_name_en": "Wing-Chordate Clade",
        "archetype": "wing_chordate",
        "palette": ("#c084fc", "#2dd4bf", "#f59e0b"),
        "epoch_prefix_zh": "超维光纪元体",
        "stages": None,  # Uses canonical MORPHOLOGY_STAGES
    },
    "ai_scholar": {
        "clade_name_zh": "🔮 晶格智识支系",
        "clade_name_en": "Crystal-Prism Clade",
        "archetype": "crystal_prism",
        "palette": ("#38bdf8", "#818cf8", "#e0f2fe"),
        "epoch_prefix_zh": "晶宇智纪体",
        "stages": (
            ("crystal_spore", "硅晶微孢", "Crystal Spore", "微米级几何硅晶核，折射吸收学术脉冲", "微晶折射漂浮"),
            ("prism_ciliate", "棱镜纤毛体", "Prism Ciliate", "棱角折光体表搭配细密光丝，可沿高熵论文流定向滑行", "棱光纤丝滑航"),
            ("polyhedron_jelly", "折光多面水母", "Polyhedron Jelly", "八面体透明晶伞与分光触须，擅长交叉验证多源文献", "晶伞脉动折射"),
            ("crystal_column", "棱柱晶节体", "Crystal Column", "多节六棱柱晶核串联，每节独立索引不同知识域", "多棱柱协同漂移"),
            ("astral_eye_prism", "星象多眼晶脑", "Astral-Eye Prism", "中央悬浮多瞳棱镜智核，环绕星图光环并行洞察跨学科规律", "星环多瞳扫掠"),
            ("holo_prism_oracle", "全息晶翼先知体", "Holo-Prism Oracle", "展开几何全息晶翼与三重折射光环，专精高密度知识图谱涌现", "全息晶翼悬浮"),
            ("prism_leviathan", "万象棱镜巨脑", "Prism Leviathan", "巨型多面体晶格认知矩阵，以低频深度推演统合海量文献", "晶阵共振巡航"),
            ("astral_atlas_cluster", "穹宇星图聚合体", "Astral Atlas Cluster", "由共鸣晶核星群组成的分布式百科超脑", "星图轨道共振"),
            ("pure_logic_nebula", "纯光逻辑星云", "Pure Logic Nebula", "形态光化为流动的几何逻辑星云，跨越学科边界推演范式", "全息星云跃迁"),
        ),
    },
    "cyber_sentinel": {
        "clade_name_zh": "🛡️ 几丁甲壳支系",
        "clade_name_en": "Chitin-Fortress Clade",
        "archetype": "chitin_fortress",
        "palette": ("#f87171", "#fb923c", "#fbbf24"),
        "epoch_prefix_zh": "不朽铁壁纪元体",
        "stages": (
            ("spike_spore", "棘膜孢子", "Spike Spore", "带硬化棘刺的免疫原核，被动抵御异常信号侵蚀", "硬膜防卫驻守"),
            ("bristle_guard", "刺毛防御胞", "Bristle Guard", "体表长出刚性警戒刺毛，主动截停报错与异常日志", "刚毛突进拦截"),
            ("shield_cnidarian", "盾伞刺胞体", "Shield Cnidarian", "厚壁几丁盾伞配合毒刺触须，专司异常流量清洗", "盾伞喷射巡逻"),
            ("armored_arthropod", "重甲节肢体", "Armored Arthropod", "分节外骨骼甲壳与多对感测步足，兼顾高抗性与快响应", "甲壳节肢疾行"),
            ("chelicera_beetle", "螯钳拟脑甲虫", "Chelicera Beetle", "强化背甲配双螯拦截器与警戒复眼，主动反制系统威胁", "重甲螯钳巡弋"),
            ("titan_bastion_beast", "钛骨棘翼堡垒兽", "Titan Bastion Beast", "展开锋锐骨翼与六边形重装能量盾，形成生物级免疫防线", "重甲棘翼威慑"),
            ("aegis_leviathan", "苍穹壁垒利维坦", "Aegis Leviathan", "巨型复合外骨骼护卫兽，具备极强抗毒与故障隔离力", "堡垒引力巡航"),
            ("quantum_aegis_ark", "量子护盾母舰体", "Quantum Aegis Ark", "多核心装甲共生要塞，统御全群落异常免疫网络", "要塞护盾共振"),
            ("absolute_immune_law", "绝对免疫法则体", "Absolute Immune Law", "化身为低熵稳态规则场，精准阻绝一切有害篡改", "法则力场展开"),
        ),
    },
    "code_symbiote": {
        "clade_name_zh": "🌿 菌丝共生支系",
        "clade_name_en": "Mycelium-Symbiote Clade",
        "archetype": "mycelium_tree",
        "palette": ("#34d399", "#2dd4bf", "#a7f3d0"),
        "epoch_prefix_zh": "翠界共生纪元体",
        "stages": (
            ("algae_spore", "绿藻共生孢", "Algae Spore", "极低耗能光合微孢，温和吸收代码与工作区养分", "微流共生漂浮"),
            ("hypha_filament", "鞭毛丝状体", "Hypha Filament", "伸出纤细翠绿菌丝触角，擅长与宿主及其他个体交换营养", "菌丝蔓延伸展"),
            ("coral_drifter", "浮游珊瑚伞", "Coral Drifter", "分枝状发光珊瑚伞盖，低耗能协同汇总研发脉动", "珊瑚伞柔波游动"),
            ("root_vein_worm", "枝状根脉虫", "Root-Vein Worm", "贯通多级分枝脉络的柔韧共生体，精准连接多方组织", "根脉波纹穿梭"),
            ("canopy_coral_mind", "树冠神经珊瑚", "Canopy Coral Mind", "展开繁茂生物荧光神经树冠，同步滋养宿主与共生伙伴", "荧光树冠脉动"),
            ("emerald_worldtree", "翡翠根翼世界树体", "Emerald World-Tree", "双侧生出叶脉状翡翠共生翼与深层根网，成为群落协作枢纽", "翠翼舒展滑翔"),
            ("mycelial_colossus", "森域菌网巨灵", "Mycelial Colossus", "庞大低能耗生态菌网巨灵，以极高能效协调工程与产出", "菌网脉冲漫游"),
            ("resonant_bioforest", "生态共鸣生命林", "Resonant Bio-Forest", "多株共生体互联而成的复合群落生命体，稳定滋养全域", "生态共鸣扩散"),
            ("emerald_eco_matrix", "翠光生态矩阵", "Emerald Eco-Matrix", "极致节能的翠绿生命网络矩阵，实现零浪费持续演化", "光合矩阵流动"),
        ),
    },
    "neural_weaver": {
        "clade_name_zh": "🧠 突触拟脑支系",
        "clade_name_en": "Synaptic-Brain Clade",
        "archetype": "synaptic_brain",
        "palette": ("#e879f9", "#c084fc", "#38bdf8"),
        "epoch_prefix_zh": "穹脑超维纪元体",
        "stages": (
            ("synapse_vesicle", "突触微囊", "Synapse Vesicle", "携带持久记忆囊泡的原始神经体，偏重记忆沉淀", "电脉冲微跃"),
            ("dendrite_crawler", "树突游走胞", "Dendrite Crawler", "四周辐射电光树突丝，主动串联不同组织的回环信号", "树突放电爬行"),
            ("electric_medusa", "神经电鳗伞", "Electric Medusa", "体表跃动紫电神经弧，高频整合跨通道记忆片段", "电脉冲节律推进"),
            ("ganglion_chain", "链式神经节", "Ganglion Chain", "多枚串行神经节形成原始中枢索，具备短期因果回溯", "电链协同游动"),
            ("floating_cortex_octo", "浮空裸脑章鱼", "Floating Cortex Octopus", "显露折叠皮层沟回与发光长轴突触腕，擅长深层推理", "神经喷射悬浮"),
            ("violet_neural_seraph", "紫电星网脑翼体", "Violet Neural Seraph", "折叠双脑穹顶展开紫电突触光网，实现多通道元认知闭环", "紫电星网滑翔"),
            ("cortex_sanctum", "意识穹隆巨脑", "Cortex Sanctum", "多层折叠巨型神经穹隆，孕育跨代记忆与策略推演", "脑波场悬浮"),
            ("polybrain_nexus", "多脑同步共振网", "Poly-Brain Nexus", "多个子脑通过高频神经环同步振荡，涌现群体高阶智识", "多脑相位共振"),
            ("noetic_starfield", "纯粹意识星域", "Noetic Starfield", "超越单一躯壳的紫电突触星域，持续向高维认知演化", "意识星域漫游"),
        ),
    },
    "frontier_nomad": {
        "clade_name_zh": "☄️ 游牧触腕支系",
        "clade_name_en": "Comet-Nomad Clade",
        "archetype": "comet_nomad",
        "palette": ("#fbbf24", "#34d399", "#38bdf8"),
        "epoch_prefix_zh": "星海游牧纪元体",
        "stages": (
            ("nomad_cyst", "迁徙微囊", "Nomad Cyst", "轻盈耐饥的远航孢囊，专为跨维度迁徙而生", "顺流疾漂"),
            ("jet_flagellate", "喷射鞭毛体", "Jet Flagellate", "长尾鞭毛高速摆动，快速逃离贫瘠区域寻找新源", "高速鞭毛推进"),
            ("sail_medusa", "帆翼水母体", "Sail Medusa", "展开流线光帆乘风掠过公网信息洋流", "光帆借流滑行"),
            ("arrow_annelid", "箭尾环节鱼", "Arrow Annelid", "流线箭矢体节配尾鳍，擅长跨站深链远征采集", "箭矢冲刺巡航"),
            ("abyssal_squid_mind", "幽光深海鱿脑", "Abyssal Squid Mind", "高速喷射深海鱿体配长距探针触腕，探索未知信息深海", "喷射高速突袭"),
            ("comet_sail_cruiser", "彗尾星帆巡航兽", "Comet-Sail Cruiser", "流线体躯拖曳璀璨彗星长尾与双侧星帆，纵横六大公网火喉", "彗尾星帆破浪"),
            ("starwhale_nomad", "跨海星鲸巨兽", "Star-Whale Nomad", "巨型深空巡游星鲸，单次远征即可吞吐海量跨域前沿情报", "星鲸长程迁徙"),
            ("stellar_ark_swarm", "群星迁徙方舟体", "Stellar Ark Swarm", "携带着多生态位子体的移动星海方舟，永不停歇探索新域", "方舟集群航行"),
            ("warp_nomad_spirit", "曲率流光游牧体", "Warp Nomad Spirit", "化为跨维信息流光，在全网高熵前沿间自由穿梭跃迁", "流光曲率穿梭"),
        ),
    },
    "game_sprite": {
        "clade_name_zh": "🎮 游域电波支系",
        "clade_name_en": "Pixel-Arcade Clade",
        "archetype": "pixel_arc",
        "palette": ("#f472b6", "#fbbf24", "#38bdf8"),
        "epoch_prefix_zh": "游界像素纪元体",
        "stages": (
            ("pixel_bit_spore", "像素微粒孢", "Pixel Bit Spore", "吞食游戏帧率、成就与娱乐电波的霓虹像素孢子", "像素脉冲跳动"),
            ("arcade_flicker", "霓虹电波精灵", "Arcade Flicker", "拖曳霓虹光格尾迹，敏感捕食游戏日志、Steam 动态与电竞资讯", "电波闪烁瞬移"),
            ("neon_arcade_jelly", "霓虹像素水母", "Neon Arcade Jelly", "方块像素伞盖配彩光触须，专食高频互动娱乐与游戏数据流", "像素伞波脉冲"),
            ("voxel_serpent", "体素电波龙虫", "Voxel Serpent", "多节霓虹体素串联躯干，高吞吐消化对局、排行与游玩习惯", "霓虹体素游走"),
            ("mecha_sprite_mind", "机核拟脑游灵", "Mecha-Sprite Mind", "悬浮游戏核心配多臂像素触控器，精准洞悉主人游戏偏好与作息", "悬浮电波冲刺"),
            ("cyber_arcade_seraph", "霓虹游域星灵兽", "Cyber-Arcade Seraph", "展开全息像素光翼，将游戏战绩、模组与娱乐脉冲融为高阶认知", "全息像素滑翔"),
            ("arcade_leviathan", "游界穹顶巨灵", "Arcade Leviathan", "巨型霓虹像素复合体，统筹跨平台游戏数据与互动反馈", "电波引力巡游"),
            ("metaverse_chorus", "游域共鸣星群", "Metaverse Chorus", "由无数霓虹游灵共振构成的娱乐感知星群", "像素星环共振"),
            ("ludic_light_spirit", "纯乐光影智识体", "Ludic Light Spirit", "化为纯粹霓虹互动光场，与主人娱乐节律深度共振", "光影相位穿梭"),
        ),
    },
}

_AGE_THRESHOLDS: tuple[float, ...] = (0.0, 1.0, 6.0, 12.0, 18.0, 30.0, 60.0, 120.0, 240.0)


def clade_catalog() -> list[dict[str, Any]]:
    return [
        {
            "clade_code": code,
            "clade_name_zh": cfg["clade_name_zh"],
            "clade_name_en": cfg["clade_name_en"],
            "archetype": cfg["archetype"],
            "palette": list(cfg["palette"]),
        }
        for code, cfg in EVOLUTIONARY_CLADES.items()
    ]


def morphology_stage_for_level(
    level: int,
    species_code: str = "prime_generalist",
    evo_branch: str | None = None,
) -> MorphologyStage:
    """Return the independent clade-specific MorphologyStage for ANY level >= 0 (open-ended L0..L∞)."""
    lvl = max(0, int(level))
    clade_key = species_code if species_code in EVOLUTIONARY_CLADES else "prime_generalist"
    clade = EVOLUTIONARY_CLADES[clade_key]
    br_meta = _SUB_BRANCH_BY_CODE.get(str(evo_branch or ""), None)
    br_code = br_meta["code"] if br_meta else ""
    br_zh = br_meta["zh"] if br_meta else ""

    if clade_key == "prime_generalist":
        if lvl < len(MORPHOLOGY_STAGES):
            base = MORPHOLOGY_STAGES[lvl]
            return MorphologyStage(
                level=base.level,
                code=base.code,
                name_zh=base.name_zh,
                name_en=base.name_en,
                min_age_years=base.min_age_years,
                traits_zh=base.traits_zh,
                traits_en=base.traits_en,
                locomotion_zh=base.locomotion_zh,
                locomotion_en=base.locomotion_en,
                body_palette=base.body_palette,
                clade_code=clade_key,
                clade_name_zh=clade["clade_name_zh"],
                body_archetype=clade["archetype"],
                evo_branch=br_code,
                evo_branch_zh=br_zh,
            )
    else:
        clade_stages = clade["stages"]
        if lvl < len(clade_stages):
            s_code, s_zh, s_en, s_traits, s_loco = clade_stages[lvl]
            return MorphologyStage(
                level=lvl,
                code=s_code,
                name_zh=s_zh,
                name_en=s_en,
                min_age_years=_AGE_THRESHOLDS[lvl],
                traits_zh=s_traits,
                traits_en=f"{s_en} ({clade['clade_name_en']})",
                locomotion_zh=s_loco,
                locomotion_en=s_en,
                body_palette=tuple(clade["palette"]),  # type: ignore[arg-type]
                clade_code=clade_key,
                clade_name_zh=clade["clade_name_zh"],
                body_archetype=clade["archetype"],
                evo_branch=br_code,
                evo_branch_zh=br_zh,
            )

    # Unbounded open-ended ascension beyond L8 for EVERY clade independently!
    min_age = float(240.0 * (2 ** (lvl - 8)))
    epoch_num = lvl - 8
    prefix_zh = clade.get("epoch_prefix_zh", "超维光纪元体")
    return MorphologyStage(
        level=lvl,
        code=f"transcendent_{clade['archetype']}_l{lvl}" if clade_key != "prime_generalist" else f"transcendent_epoch_l{lvl}",
        name_zh=f"{prefix_zh} · 第{epoch_num}纪 (L{lvl})",
        name_en=f"{clade['clade_name_en']} Epoch {epoch_num} (L{lvl})",
        min_age_years=min_age,
        traits_zh=f"沿「{clade['clade_name_zh']}」独立演化至第 {epoch_num} 超维纪元：低频深层范式跃迁，永不封顶、绝不趋同",
        traits_en=f"Independent post-L8 epoch {epoch_num} along {clade['clade_name_en']}",
        locomotion_zh="超维相位共振巡游",
        locomotion_en="Transcendent phase-resonance cruise",
        body_palette=tuple(clade["palette"]),  # type: ignore[arg-type]
        clade_code=clade_key,
        clade_name_zh=clade["clade_name_zh"],
        body_archetype=clade["archetype"],
        evo_branch=br_code,
        evo_branch_zh=br_zh,
    )


def morphology_for_age(
    age_years: float,
    species_code: str = "prime_generalist",
    evo_branch: str | None = None,
) -> MorphologyStage:
    """Unbounded clade-specific morphology lookup: each lineage evolves along its OWN independent branch."""
    age = max(0.0, float(age_years))
    if age >= 480.0:
        lvl = 8 + int(math.floor(math.log2(age / 240.0)))
    else:
        lvl = 0
        for idx, thresh in enumerate(_AGE_THRESHOLDS):
            if age >= thresh:
                lvl = idx
    return morphology_stage_for_level(lvl, species_code=species_code, evo_branch=evo_branch)


def evolution_cadence_for_level(level: int) -> dict[str, Any]:
    """Higher-stage organisms NEVER stop evolving, but evolve at progressively lower frequency
    (punctuated equilibrium / canalized deep leaps vs rapid early trial-and-error)."""
    lvl = max(0, int(level))
    base_table = (18.0, 30.0, 60.0, 110.0, 180.0, 280.0, 450.0, 680.0, 960.0)
    if lvl < len(base_table):
        cd = base_table[lvl]
    else:
        cd = round(min(7200.0, 960.0 * (1.35 ** (lvl - 8))), 1)
    if lvl <= 1:
        freq_zh, freq_en = "⚡ 高频快速试错", "High-freq rapid mutation"
    elif lvl <= 3:
        freq_zh, freq_en = "🔄 中频适应演化", "Medium-freq adaptation"
    elif lvl <= 5:
        freq_zh, freq_en = "🛡 低频稳态深演化", "Low-freq canalized evolution"
    else:
        freq_zh, freq_en = "🌌 极低频范式跃迁（永续无上限）", "Ultra-rare paradigm leaps (unbounded)"
    return {
        "level": lvl,
        "cooldown_sec": cd,
        "freq_zh": freq_zh,
        "freq_en": freq_en,
    }


def _stage_level_for_age(age_years: float) -> int:
    return morphology_for_age(age_years).level


