from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Iterable

try:
    from scripts.build_character_manifest import validate_bible
except ModuleNotFoundError:
    from build_character_manifest import validate_bible

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_BIBLE = ROOT / "character_refs" / "_character_bible.json"
DEFAULT_OUTPUT = ROOT / "character_refs" / "_character_bible_1_608.json"
SRT_DIR = ROOT / "srts"
BATCH_RANGES = ((1, 74), (75, 190), (191, 338), (339, 518), (519, 608))


def stage(
    label: str,
    age: str,
    prompt: str,
    *,
    stage_id: str = "prime",
) -> tuple[str, dict[str, str]]:
    return stage_id, {"label": label, "age": age, "prompt": prompt}


def role_spec(
    display_name: str,
    first_episode: int,
    identity_dna: str,
    costume: str,
    archetype: str,
    *stages: tuple[str, dict[str, str]],
    aliases: Iterable[str] = (),
) -> dict[str, Any]:
    if not stages:
        raise ValueError(f"{display_name} requires at least one stage")
    return {
        "display_name": display_name,
        "first_episode": first_episode,
        "reference_status": "description-based identity; no reliable portrait acquired",
        "reference_file": "",
        "reference_url": "",
        "identity_dna": identity_dna,
        "costume": costume,
        "archetype": archetype,
        "aliases": list(aliases),
        "stages": dict(stages),
    }


ROLE_SPECS: dict[str, dict[str, Any]] = {
    # 1-74: Yuan collapse, Zhu Yuanzhang, rival states, and founding generals.
    "zhu_yuanzhang": role_spec(
        "朱元璋",
        1,
        "long lean face with high cheekbones, heavy jaw, sharp deep-set eyes, broad nose and a forceful mouth",
        "worn monk robe, red rebel armor, or imperial yellow dragon robe according to the stage",
        "survivor turned empire-builder, ruthless, patient and personally magnetic",
        stage("游僧", "early 20s", "early 20s, shaved novice head, gaunt hungry face, wary eyes, coarse patched monk robe", stage_id="monk"),
        stage("红巾", "late 20s", "late 20s, short black beard, hard campaign gaze, red rebel scarf and dusty armor", stage_id="rebel"),
        stage("洪武", "early 40s", "early 40s, dense black beard, sovereign confidence, imperial dragon robe and black cap", stage_id="emperor"),
        stage("晚年", "late 60s", "late 60s, grey beard, suspicious hooded eyes, deep lines and heavy imperial authority", stage_id="elder"),
        aliases=("朱重八", "朱国瑞", "洪武帝", "明太祖"),
    ),
    "ma_huanghou": role_spec(
        "马皇后",
        3,
        "round kind face with clear steady eyes, broad forehead and an intelligent compassionate expression",
        "simple deep-red Ming palace robe with restrained gold trim and a plain phoenix hairpin",
        "resolute empress and moral anchor, warm, practical and fearless",
        stage("皇后", "early 40s", "early 40s, calm compassionate gaze, unadorned palace dignity and firm mouth"),
        aliases=("马秀英", "孝慈高皇后"),
    ),
    "guo_zixing": role_spec(
        "郭子兴",
        3,
        "broad weathered face, thick beard, quick suspicious eyes and a heavy pugnacious jaw",
        "red rebel commander's coat, simple lamellar armor and a dark cloth head wrap",
        "fractious rebel patron, courageous, jealous and politically volatile",
        stage("元帅", "late 40s", "late 40s, thick dark beard, proud suspicious stare, seasoned rebel commander"),
    ),
    "xu_da": role_spec(
        "徐达",
        4,
        "long calm face with strong cheekbones, level brows, clear disciplined eyes and a neat black beard",
        "dark steel Ming field armor over deep red robe, plain helmet and commander's sword",
        "supreme disciplined general, calm, exacting and incorruptibly loyal",
        stage("统帅", "late 30s", "late 30s, neat black beard, serene strategic gaze, upright armored commander"),
        aliases=("徐天德",),
    ),
    "chang_yuchun": role_spec(
        "常遇春",
        5,
        "square aggressive face with heavy brows, glaring eyes, broad nose and a thick black beard",
        "black iron assault armor, red sash and a heavy broadsword",
        "ferocious shock commander, fearless, impatient and devastating in attack",
        stage("先锋", "early 30s", "early 30s, thick black beard, eager predatory stare, massive charging stance"),
        aliases=("常十万",),
    ),
    "li_shanzhang": role_spec(
        "李善长",
        3,
        "long refined official face with narrow observant eyes, thin moustache and a controlled mouth",
        "black Ming gauze cap and dark crimson grand-secretary robe with a jade belt",
        "administrative architect, meticulous, ambitious and quietly dangerous",
        stage("首辅", "late 40s", "late 40s, thin black moustache, patient calculating gaze, polished founding minister"),
    ),
    "liu_ji": role_spec(
        "刘基",
        7,
        "lean scholarly face with a high forehead, sharp brows, penetrating eyes and a thin pointed beard",
        "black scholar cap, dark blue strategist robe and a plain dark sash",
        "celebrated strategist, brilliant, sardonic and politically pessimistic",
        stage("军师", "late 40s", "late 40s, thin pointed beard, piercing appraising eyes, austere strategist bearing"),
        aliases=("刘伯温", "刘青田"),
    ),
    "hu_weiyong": role_spec(
        "胡惟庸",
        35,
        "narrow handsome face with arched brows, restless ambitious eyes and a neat black moustache",
        "black gauze cap and dark purple prime-minister robe with ornate gold trim",
        "overreaching chief minister, smooth, conspiratorial and intoxicated by power",
        stage("丞相", "mid 40s", "mid 40s, neat moustache, veiled triumphant smile, overconfident minister stance"),
    ),
    "yang_xian": role_spec(
        "杨宪",
        45,
        "sharp narrow face with quick suspicious eyes, high brows and a thin tense mouth",
        "black censor's cap and dark blue official robe with a narrow belt",
        "abrasive political investigator, clever, harsh and self-destructive",
        stage("御史", "late 30s", "late 30s, thin moustache, aggressive suspicious gaze, rigid censor bearing"),
    ),
    "zhu_biao": role_spec(
        "朱标",
        39,
        "gentle broad face with mild eyes, high forehead and a restrained thoughtful mouth",
        "imperial yellow crown-prince robe with dark trim and a simple black cap",
        "humane heir, scholarly, conciliatory and burdened by expectations",
        stage("太子", "mid 20s", "mid 20s, clean-shaven gentle face, patient humane gaze, composed crown-prince stance"),
        aliases=("懿文太子",),
    ),
    "zhu_wenzheng": role_spec(
        "朱文正",
        17,
        "bold square young face, heavy brows, fearless eyes and a short black beard",
        "dark red Ming commander armor, black cloak and a practical iron helmet",
        "gifted defensive commander, proud, daring and dangerously resentful",
        stage("大都督", "late 20s", "late 20s, short black beard, defiant defensive gaze, battle-worn commander"),
    ),
    "zhu_liangzu": role_spec(
        "朱亮祖",
        28,
        "broad scarred face, fierce brows, hard eyes and a coarse black beard",
        "dark iron field armor over red military robe and a battered helmet",
        "violent frontier general, brave, arrogant and lawless",
        stage("悍将", "early 40s", "early 40s, coarse black beard, contemptuous fierce gaze, heavy armored stance"),
    ),
    "lan_yu": role_spec(
        "蓝玉",
        55,
        "long arrogant face with sharp brows, bright aggressive eyes and a thick black moustache",
        "ornate dark-steel cavalry armor, crimson cloak and a plumed commander helmet",
        "brilliant arrogant general, audacious, cruel and politically reckless",
        stage("大将军", "mid 40s", "mid 40s, thick moustache, swaggering victorious gaze, flamboyant commander armor"),
    ),
    "fu_youde": role_spec(
        "傅友德",
        28,
        "weathered rectangular face, level brows, calm eyes and a dense grey-black beard",
        "dark indigo field armor over red robe and a plain iron helmet",
        "reliable veteran commander, stoic, methodical and tireless",
        stage("宿将", "late 40s", "late 40s, dense grey-black beard, calm veteran stare, disciplined armored stance"),
    ),
    "feng_sheng": role_spec(
        "冯胜",
        35,
        "broad square face, heavy brows, confident eyes and a full black beard",
        "dark red marshal armor, black cloak and a ceremonial commander helmet",
        "proud conquering marshal, bold, capable and politically careless",
        stage("宋国公", "late 40s", "late 40s, full black beard, imperious campaign gaze, heavyweight marshal bearing"),
    ),
    "xu_shouhui": role_spec(
        "徐寿辉",
        5,
        "handsome round face with soft brows, bright eyes and a short tidy beard",
        "red rebel king's robe over light armor, gold headband and a broad sash",
        "charismatic rebel ruler, amiable, vain and manipulated by stronger men",
        stage("天完帝", "late 30s", "late 30s, short beard, trusting bright gaze, decorative rebel-king bearing"),
    ),
    "chen_youliang": role_spec(
        "陈友谅",
        7,
        "long hard face with high cheekbones, heavy brows, narrow ruthless eyes and a strong jaw",
        "dark iron river-fleet armor, black cloak and a heavy commander sword",
        "ruthless river warlord, ambitious, patient and willing to destroy any obstacle",
        stage("汉王", "late 30s", "late 30s, dark beard, predatory river-command gaze, imposing fleet commander armor"),
        aliases=("陈友谅", "汉王"),
    ),
    "zhang_shicheng": role_spec(
        "张士诚",
        6,
        "round fleshy face with mild brows, cautious eyes, broad nose and a short neat beard",
        "rich dark blue salt-merchant robe over light armor and a decorated commander cap",
        "cautious merchant-warlord, comfortable, proud and strategically defensive",
        stage("吴王", "late 30s", "late 30s, short neat beard, guarded comfortable gaze, wealthy warlord bearing"),
    ),
    "wang_baobao": role_spec(
        "王保保",
        28,
        "long Mongol warrior face with high cheekbones, narrow fierce eyes, broad nose and a thin black moustache",
        "Mongol lamellar cavalry armor, fur-trimmed helmet and dark blue campaign coat",
        "formidable Yuan cavalry commander, disciplined, elusive and personally brave",
        stage("名将", "late 30s", "late 30s, thin moustache, cold cavalry stare, ready mounted-command bearing"),
        aliases=("扩廓帖木儿",),
    ),
    "zhang_dingbian": role_spec(
        "张定边",
        22,
        "broad ferocious face, heavy brows, wide intense eyes and a thick black moustache",
        "dark red fleet armor, black head wrap and a heavy polearm",
        "legendary loyal warrior, fearless, relentless and physically dominant",
        stage("猛将", "early 40s", "early 40s, thick moustache, battlefield fury, powerful naval warrior stance"),
    ),
    "han_lin_er": role_spec(
        "韩林儿",
        3,
        "soft young round face with weak brows, uncertain eyes and a small mouth",
        "red rebel imperial robe with gold trim and a tall symbolic crown",
        "figurehead rebel emperor, passive, sheltered and politically weightless",
        stage("小明王", "late teens", "late teens, faint moustache, anxious passive gaze, ceremonial rebel-emperor robe"),
        aliases=("小明王",),
    ),
    "kang_maocai": role_spec(
        "康茂才",
        17,
        "lean alert face with narrow eyes, thin moustache and a controlled expression",
        "dark blue field armor over red robe and a simple helmet",
        "resourceful double-agent commander, patient, persuasive and daring",
        stage("守将", "late 30s", "late 30s, thin moustache, discreet calculating gaze, light commander armor"),
    ),
    "yuan_shundi": role_spec(
        "元顺帝",
        3,
        "long pale Mongol imperial face with tired eyes, thin brows and a sparse moustache",
        "Mongol imperial dark-gold robe, fur-trimmed hat and heavy ceremonial collar",
        "exhausted late-Yuan emperor, fatalistic, detached and politically overwhelmed",
        stage("元帝", "early 40s", "early 40s, sparse moustache, weary distant gaze, burdened Mongol imperial bearing"),
        aliases=("妥懽帖睦尔", "元惠宗"),
    ),

    # 75-190: Jianwen, Yongle, Hongxi, Xuande, Zheng He's voyages.
    "zhu_yunwen": role_spec(
        "朱允炆",
        75,
        "soft oval face with a high forehead, gentle brows, worried eyes and a hesitant mouth",
        "imperial pale-yellow robe with dark trim and a formal black crown",
        "idealistic young emperor, humane, indecisive and fatally trusting",
        stage("建文", "early 20s", "early 20s, clean-shaven gentle face, anxious conscience, formal young-emperor stance"),
        aliases=("建文帝", "朱允炆"),
    ),
    "fang_xiaoru": role_spec(
        "方孝孺",
        75,
        "long austere scholar face with high forehead, severe brows, clear eyes and a thin black beard",
        "black scholar cap, plain dark blue Confucian robe and a white inner collar",
        "unyielding Confucian moralist, learned, rigid and fearless before death",
        stage("大儒", "late 40s", "late 40s, thin black beard, unbreakable severe gaze, ascetic scholar stance"),
    ),
    "huang_zicheng": role_spec(
        "黄子澄",
        75,
        "narrow scholarly face with arched brows, bright cautious eyes and a thin moustache",
        "black gauze cap and dark green scholar-official robe",
        "idealistic political strategist, loyal, clever and disastrously unrealistic",
        stage("翰林", "late 30s", "late 30s, thin moustache, nervous intellectual gaze, dutiful courtier stance"),
    ),
    "qi_tai": role_spec(
        "齐泰",
        75,
        "square pale face, straight heavy brows, clear eyes and a compact black beard",
        "black Ming gauze cap and dark blue senior-official robe",
        "principled centralizer, loyal, direct and tactically rigid",
        stage("兵部尚书", "early 40s", "early 40s, compact beard, severe loyal gaze, disciplined minister posture"),
    ),
    "tie_xuan": role_spec(
        "铁铉",
        104,
        "broad defiant face with heavy brows, hot eyes, broad nose and a thick black beard",
        "dark iron defensive armor over red official robe and a plain helmet",
        "implacable loyalist commander, ingenious, defiant and impossible to intimidate",
        stage("守城", "early 40s", "early 40s, thick black beard, burning defiant stare, unyielding defensive posture"),
    ),
    "sheng_yong": role_spec(
        "盛庸",
        104,
        "long weathered face with level brows, steady eyes and a compact black beard",
        "dark red field armor over blue military robe and a plain commander helmet",
        "steady loyalist general, patient, organized and dangerous on defense",
        stage("平燕将军", "mid 40s", "mid 40s, compact beard, sober tactical gaze, disciplined defensive commander"),
    ),
    "zhu_di": role_spec(
        "朱棣",
        75,
        "long hard imperial face with high cheekbones, heavy brows, piercing eyes and a strong jaw",
        "northern prince armor, black imperial robe, or yellow dragon robe according to the stage",
        "ruthless visionary usurper, energetic, strategic and incapable of accepting second place",
        stage("燕王", "late 30s", "late 30s, short black beard, northern commander stare, dark red prince armor", stage_id="prince"),
        stage("永乐", "early 40s", "early 40s, dense black beard, triumphant imperial severity, yellow dragon robe", stage_id="emperor"),
        stage("晚年", "mid 60s", "mid 60s, grey beard, harsh tired eyes, heavy aging emperor bearing", stage_id="elder"),
        aliases=("燕王", "永乐帝", "明成祖"),
    ),
    "zhu_gaochi": role_spec(
        "朱高炽",
        75,
        "round heavy face with mild intelligent eyes, soft brows and a short black moustache",
        "imperial pale-yellow robe with dark trim and a formal black cap",
        "humane administrative emperor, patient, cautious and underestimated",
        stage("仁宗", "mid 40s", "mid 40s, short moustache, thoughtful mild gaze, heavy restrained imperial posture"),
        aliases=("明仁宗",),
    ),
    "zhu_gaoxu": role_spec(
        "朱高煦",
        77,
        "square aggressive face with heavy brows, glaring eyes, broad nose and a thick black beard",
        "ornate red prince armor, black cloak and a plumed helmet",
        "violent ambitious prince, brave, entitled and politically clumsy",
        stage("汉王", "mid 30s", "mid 30s, thick black beard, arrogant martial glare, heavy armored prince stance", stage_id="prince"),
        stage("叛王", "late 40s", "late 40s, grey-streaked beard, cornered fury and disheveled rebel armor", stage_id="rebel"),
    ),
    "xie_jin": role_spec(
        "解缙",
        75,
        "bright wide face with animated brows, quick eyes and a short neat beard",
        "black scholar cap and pale blue-green literary official robe",
        "brilliant impulsive scholar, witty, ambitious and dangerously tactless",
        stage("翰林学士", "mid 30s", "mid 30s, neat black beard, lively overconfident gaze, animated scholar-official stance"),
    ),
    "yao_guangxiao": role_spec(
        "姚广孝",
        75,
        "narrow ascetic monk's face with a high forehead, hooded calculating eyes and a thin goatee",
        "black Buddhist monk robe with dark ceremonial stole and prayer beads",
        "monk-strategist and political incendiary, calm, brilliant and morally detached",
        stage("道衍", "late 50s", "late 50s, thin grey goatee, serene conspiratorial gaze, austere monk bearing"),
        aliases=("道衍", "黑衣宰相"),
    ),
    "zhang_yu": role_spec(
        "张玉",
        75,
        "lean hard face with high cheekbones, fierce brows and a short black beard",
        "dark red Yan field armor over black campaign coat and a simple iron helmet",
        "elite Yan commander, loyal, decisive and relentlessly aggressive",
        stage("燕将", "mid 40s", "mid 40s, short black beard, cold assault gaze, disciplined veteran armor"),
    ),
    "zhu_neng": role_spec(
        "朱能",
        75,
        "broad young martial face, heavy brows, bold eyes and a short moustache",
        "dark red Yan assault armor, crimson sash and a plain helmet",
        "fearless Yan strike commander, loyal, direct and physically overwhelming",
        stage("燕将", "late 30s", "late 30s, short moustache, aggressive loyal stare, heavy assault stance"),
    ),
    "qiu_fu": role_spec(
        "丘福",
        75,
        "square weathered face with thick brows, hard eyes and a dense grey-black beard",
        "dark iron northern-campaign armor, heavy cloak and a commander helmet",
        "veteran cavalry commander, brave, blunt and overconfident in pursuit",
        stage("总兵", "late 40s", "late 40s, dense grey-black beard, hardened cavalry gaze, heavy campaign armor"),
    ),
    "ji_gang": role_spec(
        "纪纲",
        75,
        "long cruel face with narrow cold eyes, high brows and a thin moustache",
        "black Jinyiwei brocade uniform, dark embroidered cap and a narrow metal belt",
        "dreaded secret-police chief, elegant, watchful and sadistic",
        stage("锦衣卫", "late 30s", "late 30s, thin moustache, smiling predatory gaze, immaculate secret-police uniform"),
    ),
    "zheng_he": role_spec(
        "郑和",
        137,
        "broad calm face with high cheekbones, steady dark eyes, strong jaw and a compact black beard",
        "admiral's dark blue sea robe over light armor, gold belt and a formal eunuch-admiral cap",
        "commanding ocean diplomat, composed, curious and formidably organized",
        stage("正使", "early 40s", "early 40s, compact black beard, oceanic command gaze, ceremonial admiral bearing"),
        aliases=("马三保", "三宝太监"),
    ),
    "xia_yuanji": role_spec(
        "夏原吉",
        137,
        "long tired official face with high forehead, level brows, clear eyes and a thin grey beard",
        "black gauze cap and dark blue financial-minister robe with a plain belt",
        "indispensable fiscal administrator, sober, stubborn and incorruptible",
        stage("户部尚书", "late 40s", "late 40s, thin grey beard, weary exacting gaze, austere administrative bearing"),
    ),
    "chen_zuyi": role_spec(
        "陈祖义",
        160,
        "broad pirate face with sun-darkened cheeks, thick brows, hard eyes and a coarse black beard",
        "dark brown sea-raider coat over mismatched armor and a red head wrap",
        "predatory maritime warlord, bold, greedy and locally dominant",
        stage("海盗", "mid 40s", "mid 40s, coarse black beard, defiant sea-raider stare, weathered pirate captain gear"),
    ),
    "zhu_zhanji": role_spec(
        "朱瞻基",
        191,
        "handsome square imperial face with bold brows, bright alert eyes and a short black moustache",
        "red prince armor in youth and imperial yellow dragon robe after accession",
        "energetic warrior emperor, quick, decisive and politically shrewd",
        stage("皇太孙", "late teens", "late teens, faint moustache, confident martial gaze, red prince robe", stage_id="prince"),
        stage("宣德", "late 20s", "late 20s, short black moustache, sharp imperial confidence, yellow dragon robe", stage_id="emperor"),
        aliases=("明宣宗", "宣德帝"),
    ),
    "yang_shiqi": role_spec(
        "杨士奇",
        75,
        "long refined face with calm brows, patient eyes and a thin grey-black beard",
        "black gauze cap and dark blue grand-secretary robe with restrained silver trim",
        "patient political survivor, tactful, learned and institutionally shrewd",
        stage("内阁", "late 50s", "late 50s, thin grey-black beard, calm calculating gaze, senior cabinet bearing"),
    ),
    "yang_rong": role_spec(
        "杨荣",
        75,
        "lean sharp face with high brow, quick eyes and a compact black beard",
        "black gauze cap and dark crimson senior-official robe",
        "rapid strategic adviser, energetic, incisive and opportunistically loyal",
        stage("内阁", "mid 50s", "mid 50s, compact beard, alert strategic gaze, brisk cabinet posture"),
    ),
    "yang_pu": role_spec(
        "杨溥",
        75,
        "quiet broad face with mild brows, calm eyes and a thin grey beard",
        "black gauze cap and dark green grand-secretary robe",
        "principled patient minister, restrained, humane and politically durable",
        stage("内阁", "late 50s", "late 50s, thin grey beard, quiet moral gaze, composed cabinet stance"),
    ),
    "hu_guang": role_spec(
        "胡广",
        75,
        "long scholarly face with elegant brows, observant eyes and a thin moustache",
        "black scholar cap and pale blue literary-official robe",
        "cautious literary courtier, intelligent, adaptable and conflict-averse",
        stage("学士", "early 40s", "early 40s, thin moustache, guarded scholarly gaze, refined court posture"),
    ),
    "li_jinglong": role_spec(
        "李景隆",
        76,
        "handsome long face with soft brows, anxious eyes and a thin moustache",
        "ornate light cavalry armor, blue commander cloak and a decorated helmet",
        "privileged failed commander, polished, vain and easily shaken",
        stage("大将军", "mid 30s", "mid 30s, thin moustache, anxious aristocratic gaze, decorative commander armor"),
        aliases=("李景龙",),
    ),
    "xu_huizu": role_spec(
        "徐辉祖",
        76,
        "stern square face with heavy straight brows, loyal eyes and a dense black beard",
        "dark steel loyalist armor over crimson robe and a plain commander helmet",
        "unyielding hereditary general, loyal, disciplined and inflexible",
        stage("魏国公", "late 30s", "late 30s, dense black beard, severe loyal stare, disciplined armor"),
        aliases=("徐允恭",),
    ),
    "zhang_fu": role_spec(
        "张辅",
        194,
        "long aristocratic commander face with strong brows, calm eyes and a short black beard",
        "ornate dark-red marshal armor, black cloak and a formal helmet",
        "confident expeditionary general, competent, proud and politically seasoned",
        stage("英国公", "mid 40s", "mid 40s, short black beard, confident veteran gaze, ceremonial marshal armor"),
    ),

    # 191-338: Xuande aftermath, Tumu, Jingtai, restored Zhengtong.
    "sun_taihou": role_spec(
        "孙太后",
        212,
        "strong oval palace face with sharp brows, forceful eyes and a controlled mouth",
        "dark crimson Ming empress-dowager robe with gold phoenix embroidery and formal hairpins",
        "protective political matriarch, decisive, suspicious and dynastically ruthless",
        stage("太后", "late 40s", "late 40s, forceful guarded gaze, heavy palace authority, ornate dowager bearing"),
    ),
    "zhu_qizhen": role_spec(
        "朱祁镇",
        194,
        "long imperial face with mild brows, restless eyes and a thin moustache",
        "imperial yellow dragon robe; later plain captive robes and restored imperial dress",
        "impulsive emperor tempered by captivity, trusting, stubborn and resilient",
        stage("正统", "late teens", "late teens, faint moustache, eager immature imperial gaze, yellow dragon robe", stage_id="young_emperor"),
        stage("俘虏", "early 20s", "early 20s, unkempt short beard, exhausted wary eyes, plain Mongol-worn captive coat", stage_id="captive"),
        stage("天顺", "early 30s", "early 30s, short black beard, guarded restored gaze, imperial dragon robe", stage_id="restored"),
        aliases=("明英宗", "正统帝", "天顺帝"),
    ),
    "zhu_qiyu": role_spec(
        "朱祁钰",
        212,
        "narrow cautious imperial face with high forehead, worried brows and a thin moustache",
        "imperial yellow robe with restrained trim and formal black cap",
        "reluctant emergency emperor, anxious, defensive and increasingly isolated",
        stage("监国", "early 20s", "early 20s, faint moustache, nervous reluctant gaze, prince-regent robe", stage_id="regent"),
        stage("景泰", "mid 20s", "mid 20s, thin moustache, defensive imperial severity, yellow dragon robe", stage_id="emperor"),
        aliases=("景泰帝", "明代宗"),
    ),
    "wang_zhen": role_spec(
        "王振",
        194,
        "soft pale eunuch face with narrow eyes, plucked brows and a deceptively mild mouth",
        "black eunuch cap and dark purple embroidered ceremonial robe with gold trim",
        "vainglorious court eunuch, domineering, insecure and catastrophically ambitious",
        stage("司礼监", "mid 40s", "mid 40s, soft face, veiled contemptuous gaze, ornate chief-eunuch robe"),
    ),
    "yu_qian": role_spec(
        "于谦",
        204,
        "long severe face with high forehead, straight brows, clear eyes and a thin black beard",
        "plain dark blue minister's robe over defensive armor during the siege",
        "incorruptible crisis leader, decisive, austere and morally fearless",
        stage("兵部尚书", "late 40s", "late 40s, thin black beard, unwavering defensive gaze, austere minister-armor stance"),
    ),
    "yang_hong": role_spec(
        "杨洪",
        235,
        "weathered broad frontier face with heavy brows, calm eyes and a dense grey-black beard",
        "dark steel frontier armor, red commander cloak and a battered helmet",
        "veteran border defender, stoic, experienced and strategically dependable",
        stage("边将", "late 50s", "late 50s, dense grey-black beard, weathered calm gaze, veteran frontier armor"),
    ),
    "shi_heng": role_spec(
        "石亨",
        235,
        "broad brutal face with heavy brows, small ruthless eyes and a thick black beard",
        "ornate dark-red noble armor, black cloak and a plumed helmet",
        "opportunistic coup general, courageous, greedy and politically reckless",
        stage("武清侯", "late 40s", "late 40s, thick black beard, arrogant conspiratorial gaze, heavy noble armor"),
    ),
    "xu_youzhen": role_spec(
        "徐有贞",
        235,
        "long narrow face with arched brows, calculating eyes and a thin black goatee",
        "black scholar cap and dark blue senior-official robe",
        "brilliant resentful politician, astrologer, opportunist and coup strategist",
        stage("内阁", "late 40s", "late 40s, thin goatee, cold calculating gaze, tense scholar-minister stance"),
        aliases=("徐珵",),
    ),
    "cao_jixiang": role_spec(
        "曹吉祥",
        235,
        "round eunuch face with heavy brows, hard eyes and a thick black moustache",
        "black eunuch cap and dark red embroidered commander robe over light armor",
        "military eunuch conspirator, bold, greedy and dangerously overconfident",
        stage("司礼监", "late 40s", "late 40s, thick moustache, aggressive eunuch-general gaze, ornate armor-robe"),
    ),
    "wang_zhi_eunuch": role_spec(
        "汪直",
        319,
        "young narrow face with clever cold eyes, high brows and a faint moustache",
        "black eunuch cap and dark blue Western-Depot commander robe with metal trim",
        "young intelligence chief, charming, ruthless and intoxicated by secret power",
        stage("西厂", "early 30s", "early 30s, faint moustache, cold playful gaze, youthful secret-police eunuch gear"),
        aliases=("汪直", "西厂提督"),
    ),
    "shang_ming": role_spec(
        "尚铭",
        319,
        "smooth broad eunuch face with narrow eyes, soft brows and a thin moustache",
        "black eunuch cap and dark green embroidered palace robe",
        "patient palace operator, ingratiating, watchful and quietly vindictive",
        stage("东厂", "mid 40s", "mid 40s, thin moustache, bland watchful gaze, polished eunuch-administrator bearing"),
        aliases=("尚铭",),
    ),
    "wan_guifei": role_spec(
        "万贵妃",
        339,
        "handsome mature palace face with bold brows, possessive eyes and a small hard mouth",
        "lavish dark plum palace robe with gold embroidery, elaborate hairpins and a fur collar",
        "possessive imperial favorite, charismatic, insecure and politically dangerous",
        stage("贵妃", "late 30s", "late 30s, possessive sharp gaze, lavish mature beauty, heavily ornamented palace dress"),
        aliases=("万贞儿",),
    ),
    "zhu_jianshen": role_spec(
        "朱见深",
        339,
        "soft round imperial face with mild brows, cautious eyes and a short moustache",
        "imperial pale-yellow robe with dark trim and a formal black cap",
        "inward sensitive emperor, nostalgic, indulgent and politically inconsistent",
        stage("成化", "early 20s", "early 20s, faint moustache, hesitant gentle gaze, young imperial dragon robe", stage_id="emperor"),
        stage("晚年", "late 30s", "late 30s, short soft beard, tired withdrawn gaze, heavy imperial robe", stage_id="elder"),
        aliases=("明宪宗", "成化帝"),
    ),
    "ji_fei": role_spec(
        "纪妃",
        339,
        "quiet oval palace face with gentle brows, watchful eyes and a reserved mouth",
        "plain dark blue palace robe with minimal silver hairpins",
        "guarded palace mother, gentle, resourceful and forced into survival",
        stage("淑妃", "mid 20s", "mid 20s, quiet fearful intelligence, unadorned palace dress, protective stance"),
        aliases=("纪姑娘",),
    ),
    "huai_en": role_spec(
        "怀恩",
        339,
        "long grave eunuch face with calm brows, clear eyes and a thin grey beard",
        "black eunuch cap and plain dark blue palace robe",
        "principled senior eunuch, restrained, humane and courageously loyal",
        stage("司礼监", "late 50s", "late 50s, thin grey beard, grave moral gaze, austere senior-eunuch bearing"),
    ),
    "qian_huanghou": role_spec(
        "钱皇后",
        235,
        "gentle long palace face with soft brows, patient eyes and a composed mouth",
        "plain dark red palace robe with restrained gold embroidery",
        "loyal patient empress, steadfast, self-effacing and emotionally resolute",
        stage("皇后", "mid 20s", "mid 20s, patient loyal gaze, restrained palace dignity, simple red robe"),
    ),
    "yuan_bin": role_spec(
        "袁彬",
        235,
        "lean honest face with straight brows, steady eyes and a short black beard",
        "plain dark blue guard uniform and a worn travel cloak",
        "loyal bodyguard and companion, humble, practical and unshakable",
        stage("锦衣卫", "late 20s", "late 20s, short beard, plain loyal gaze, road-worn guard uniform"),
    ),
    "ye_xian": role_spec(
        "也先",
        235,
        "broad Mongol warrior face with high cheekbones, narrow calculating eyes and a thick moustache",
        "Mongol lamellar armor, dark blue khan's coat, fur-trimmed helmet and leather belt",
        "ambitious steppe warlord, bold, pragmatic and dangerously opportunistic",
        stage("瓦剌太师", "late 30s", "late 30s, thick moustache, calculating khan-like gaze, heavy Mongol campaign armor"),
        aliases=("也先太师",),
    ),
    "ma_shun": role_spec(
        "马顺",
        235,
        "narrow arrogant face with thin brows, small eyes and a sparse moustache",
        "black eunuch guard cap and dark brocade palace uniform",
        "abrasive eunuch enforcer, imperious, contemptuous and politically clumsy",
        stage("锦衣卫", "early 40s", "early 40s, sparse moustache, arrogant sneer, ornate palace guard uniform"),
    ),
    "zhang_min": role_spec(
        "张敏",
        339,
        "round cautious eunuch face with soft brows, worried eyes and a faint moustache",
        "black eunuch cap and plain dark green palace robe",
        "frightened palace secret-keeper, compassionate, cautious and morally burdened",
        stage("太监", "late 30s", "late 30s, worried quiet gaze, plain palace robe, guarded protective posture"),
    ),
    "li_xian": role_spec(
        "李贤",
        235,
        "long balanced official face with calm brows, clear eyes and a thin grey beard",
        "black gauze cap and dark blue grand-secretary robe",
        "pragmatic stabilizing minister, patient, discreet and institutionally skilled",
        stage("内阁", "late 40s", "late 40s, thin grey beard, calm pragmatic gaze, composed cabinet stance"),
    ),
    "shang_lu": role_spec(
        "商辂",
        235,
        "broad scholarly face with high forehead, level brows and a neat black beard",
        "black gauze cap and dark green senior-official robe",
        "principled scholar-minister, lucid, brave and institutionally loyal",
        stage("内阁", "mid 50s", "mid 50s, neat black beard, steady moral gaze, senior scholar-minister posture"),
    ),
    "han_yong": role_spec(
        "韩雍",
        235,
        "lean hard official-general face, sharp brows, clear eyes and a short black beard",
        "dark blue official robe over light field armor and a plain commander cap",
        "decisive civil-military administrator, exacting, bold and strategically harsh",
        stage("总督", "mid 40s", "mid 40s, short beard, incisive command gaze, disciplined official-general bearing"),
    ),
    "wang_yue": role_spec(
        "王岳",
        235,
        "upright narrow eunuch face with straight brows, honest eyes and a thin black beard",
        "black eunuch cap and austere dark blue palace robe",
        "honest senior eunuch, forthright, loyal and politically exposed",
        stage("司礼监", "late 40s", "late 40s, thin beard, severe honest gaze, austere eunuch-minister stance"),
    ),
    "liu_qiu": role_spec(
        "刘球",
        211,
        "narrow severe scholar face with high brow, sharp eyes and a thin black beard",
        "black censor's cap and dark blue censor robe",
        "fearless censorial critic, learned, exacting and morally inflexible",
        stage("侍讲", "early 40s", "early 40s, thin black beard, unyielding censorial stare, austere scholar stance"),
    ),
    "liang_fang": role_spec(
        "梁芳",
        339,
        "round soft eunuch face with narrow eyes, smooth brows and a thin moustache",
        "black eunuch cap and dark gold-trimmed palace robe",
        "acquisitive palace fixer, ingratiating, greedy and quietly manipulative",
        stage("太监", "mid 40s", "mid 40s, thin moustache, smooth calculating gaze, wealthy eunuch-administrator dress"),
    ),

    # 339-518: Chenghua, Hongzhi, Zhengde, Liu Jin, and Wang Yangming.
    "zhu_youtang": role_spec(
        "朱祐樘",
        364,
        "gentle oval imperial face with calm brows, thoughtful eyes and a thin moustache",
        "imperial pale-yellow dragon robe with restrained trim and a formal black cap",
        "conciliatory reform emperor, humane, disciplined and politically forgiving",
        stage("弘治", "mid 20s", "mid 20s, thin moustache, gentle conscientious gaze, restrained imperial dragon robe"),
        aliases=("明孝宗", "弘治帝"),
    ),
    "zhang_huanghou": role_spec(
        "张皇后",
        364,
        "handsome strong palace face with bold brows, direct eyes and a firm mouth",
        "dark red palace robe with gold phoenix embroidery and formal hairpins",
        "assertive empress and protective mother, proud, direct and politically forceful",
        stage("皇后", "mid 20s", "mid 20s, bold direct gaze, confident palace beauty, formal empress dress"),
    ),
    "liu_jin": role_spec(
        "刘瑾",
        374,
        "long pale eunuch face with narrow eyes, thin brows and a thin moustache",
        "black eunuch cap and dark purple embroidered chief-eunuch robe with heavy gold trim",
        "domineering court eunuch, audacious, acquisitive and intellectually underestimated",
        stage("司礼监", "mid 50s", "mid 50s, thin moustache, cold imperious gaze, lavish chief-eunuch dress"),
    ),
    "liu_jian_minister": role_spec(
        "刘健",
        364,
        "long senior scholar face with high brow, severe brows and a thin grey beard",
        "black gauze cap and dark green grand-secretary robe",
        "rigid senior statesman, learned, decisive and hostile to palace encroachment",
        stage("内阁", "late 60s", "late 60s, thin grey beard, unbending senior gaze, austere cabinet posture"),
        aliases=("刘健",),
    ),
    "zhang_yong": role_spec(
        "张永",
        374,
        "broad eunuch face with heavy brows, shrewd eyes and a thick black moustache",
        "black eunuch cap and dark red military-eunuch robe over light armor",
        "rival palace operator, bold, pragmatic and useful in a crisis",
        stage("御马监", "late 40s", "late 40s, thick moustache, calculating practical gaze, military eunuch bearing"),
    ),
    "yang_tinghe": role_spec(
        "杨廷和",
        369,
        "long severe official face with high forehead, direct brows and a thin black beard",
        "black gauze cap and dark crimson grand-secretary robe",
        "formidable institutional guardian, brilliant, unbending and politically dominant",
        stage("首辅", "late 40s", "late 40s, thin black beard, formidable institutional gaze, senior cabinet stance"),
    ),
    "li_dongyang": role_spec(
        "李东阳",
        364,
        "long sensitive literary face with thoughtful brows, observant eyes and a thin grey-black beard",
        "black gauze cap and dark blue grand-secretary robe",
        "subtle literary survivor, tactful, morally conflicted and quietly resilient",
        stage("内阁", "late 50s", "late 50s, thin grey-black beard, weary subtle gaze, refined cabinet posture"),
    ),
    "jiao_fang": role_spec(
        "焦芳",
        374,
        "narrow cunning official face with arched brows, shifty eyes and a thin moustache",
        "black gauze cap and dark purple grand-secretary robe with ornate trim",
        "eunuch-aligned political opportunist, jealous, smooth and vindictive",
        stage("内阁", "mid 50s", "mid 50s, thin moustache, ingratiating cunning gaze, ornate senior-official robe"),
    ),
    "zhang_cai": role_spec(
        "张彩",
        374,
        "handsome narrow face with smooth brows, calculating eyes and a neat moustache",
        "black gauze cap and dark red official robe with expensive trim",
        "ambitious administrative schemer, charming, corrupt and tactically intelligent",
        stage("吏部", "late 30s", "late 30s, neat moustache, charming calculating gaze, polished official bearing"),
    ),
    "zhu_houzhao": role_spec(
        "朱厚照",
        374,
        "long restless imperial face with bright mischievous eyes, high brows and a thin moustache",
        "imperial yellow robe, black travel armor, or flamboyant general's dress according to the stage",
        "restless anti-bureaucratic emperor, energetic, impulsive and theatrical",
        stage("正德", "late teens", "late teens, faint moustache, mischievous impatient gaze, informal imperial dress", stage_id="emperor"),
        stage("亲征", "mid 20s", "mid 20s, thin moustache, excited martial glare, black campaign armor", stage_id="general"),
        aliases=("明武宗", "正德帝"),
    ),
    "jiang_bin": role_spec(
        "江彬",
        374,
        "broad hard military face with fierce brows, bold eyes and a thick black moustache",
        "dark red frontier armor, black cloak and a practical helmet",
        "ruthless imperial favorite, brave, coercive and politically reckless",
        stage("边将", "late 30s", "late 30s, thick moustache, armored predatory gaze, forceful frontier commander stance"),
    ),
    "qian_ning": role_spec(
        "钱宁",
        374,
        "handsome soft face with narrow eyes, smooth brows and a thin moustache",
        "black Jinyiwei brocade uniform and an ornate embroidered cap",
        "sybaritic secret-police favorite, charming, corrupt and dangerously insecure",
        stage("锦衣卫", "late 30s", "late 30s, thin moustache, conceited half-smile, luxurious secret-police uniform"),
    ),
    "zhang_zhong": role_spec(
        "张忠",
        374,
        "square eunuch face with heavy brows, hard eyes and a thick moustache",
        "black eunuch cap and dark red military-eunuch robe",
        "thuggish palace enforcer, bold, greedy and eager for violence",
        stage("御马监", "mid 40s", "mid 40s, thick moustache, brutish command stare, heavy military-eunuch dress"),
    ),
    "gu_dayong": role_spec(
        "谷大用",
        374,
        "round humorous eunuch face with lively eyes, arched brows and a thin moustache",
        "black eunuch cap and dark blue embroidered palace robe",
        "playful palace fixer, energetic, corrupt and adaptable",
        stage("太监", "late 30s", "late 30s, thin moustache, lively scheming gaze, comfortable palace-eunuch dress"),
    ),
    "wang_qiong": role_spec(
        "王琼",
        412,
        "broad capable official face with heavy brows, decisive eyes and a dense black beard",
        "black gauze cap and dark red war-ministry robe with a broad belt",
        "bold talent-spotting minister, confident, practical and politically daring",
        stage("兵部", "late 50s", "late 50s, dense black beard, decisive command gaze, heavyweight minister stance"),
    ),
    "yang_yiqing": role_spec(
        "杨一清",
        384,
        "long frontier-official face with high cheekbones, sharp eyes and a thin grey beard",
        "black gauze cap and dark blue governor's robe over light travel armor",
        "strategic political operator, experienced, patient and ruthlessly effective",
        stage("总制", "late 50s", "late 50s, thin grey beard, frontier-strategist gaze, seasoned official bearing"),
    ),
    "wang_shouren": role_spec(
        "王守仁",
        384,
        "long intense scholar face with high forehead, firm brows, luminous eyes and a thin black beard",
        "black scholar cap, pale grey-blue literati robe, and light field armor during campaigns",
        "philosopher-general, original, calm and capable of astonishing improvisation",
        stage("悟道", "mid 30s", "mid 30s, thin black beard, serene penetrating gaze, travel-worn scholar robe", stage_id="philosopher"),
        stage("平叛", "late 40s", "late 40s, composed strategic stare, light armor over scholar robe", stage_id="general"),
        aliases=("王阳明", "阳明先生"),
    ),
    "tang_yin": role_spec(
        "唐寅",
        339,
        "handsome refined face with expressive brows, bright melancholy eyes and a thin moustache",
        "black scholar cap and pale blue literati robe with ink-stained sleeves",
        "brilliant wounded artist, proud, witty and self-destructive",
        stage("才子", "early 30s", "early 30s, thin moustache, proud melancholy gaze, elegant ink-stained scholar dress"),
        aliases=("唐伯虎", "唐寅"),
    ),
    "zhu_chenhao": role_spec(
        "朱宸濠",
        416,
        "broad arrogant prince face with heavy brows, restless eyes and a thick black moustache",
        "ornate red prince armor over dark noble robe and a plumed helmet",
        "entitled rebel prince, ambitious, theatrical and strategically mediocre",
        stage("宁王", "late 40s", "late 40s, thick moustache, arrogant rebel gaze, lavish prince armor"),
    ),
    "li_shishi": role_spec(
        "李士实",
        416,
        "long elderly scholar face with high brow, narrow eyes and a thin white beard",
        "black scholar cap and dark purple rebel-court official robe",
        "disillusioned rebel strategist, learned, resentful and fatalistic",
        stage("军师", "late 60s", "late 60s, thin white beard, weary calculating gaze, ornate rebel-court robe"),
    ),
    "liu_yangzheng": role_spec(
        "刘养正",
        416,
        "lean intense scholar face with arched brows, bright eyes and a thin black beard",
        "black scholar cap and dark red rebel adviser robe",
        "fervent rebel ideologue, clever, ambitious and convinced of his own prophecy",
        stage("谋士", "mid 40s", "mid 40s, thin black beard, intense prophetic gaze, tense rebel-adviser stance"),
    ),
    "sun_sui": role_spec(
        "孙燧",
        416,
        "long upright official face with high brow, firm eyes and a neat black beard",
        "black gauze cap and dark blue governor's robe",
        "fearless provincial loyalist, methodical, principled and prepared to die",
        stage("巡抚", "late 40s", "late 40s, neat black beard, unyielding loyal gaze, austere governor bearing"),
    ),
    "xu_tai": role_spec(
        "许泰",
        417,
        "broad aristocratic military face with bold brows, proud eyes and a thick moustache",
        "ornate dark-red noble armor, black cloak and a decorated helmet",
        "privileged imperial general, boastful, aggressive and politically protected",
        stage("总兵", "late 30s", "late 30s, thick moustache, arrogant martial stare, ornate noble commander armor"),
    ),
    "liu_daxia": role_spec(
        "刘大夏",
        364,
        "long weathered minister face with high brow, grave eyes and a thin grey beard",
        "black gauze cap and dark blue senior-official robe",
        "principled veteran administrator, cautious, loyal and deeply institutional",
        stage("兵部", "late 60s", "late 60s, thin grey beard, grave institutional gaze, austere senior-minister posture"),
    ),
    "xie_qian": role_spec(
        "谢迁",
        364,
        "broad scholarly face with high forehead, clear eyes and a neat grey-black beard",
        "black gauze cap and dark green grand-secretary robe",
        "senior scholar-minister, articulate, principled and politically combative",
        stage("内阁", "late 50s", "late 50s, neat grey-black beard, firm scholarly gaze, senior cabinet stance"),
    ),
    "li_menyang": role_spec(
        "李梦阳",
        364,
        "lean passionate scholar face with sharp brows, bright eyes and a thin black beard",
        "black censor's cap and dark blue literary-official robe",
        "impetuous literary critic, courageous, eloquent and politically reckless",
        stage("户部", "early 30s", "early 30s, thin black beard, fiery literary gaze, tense censorial stance"),
    ),
    "wang_hua": role_spec(
        "王华",
        385,
        "calm oval scholar face with high forehead, lucid eyes and a neat black beard",
        "black scholar cap and pale blue-green official robe",
        "disciplined scholar-official and father, exacting, honorable and reserved",
        stage("翰林", "late 40s", "late 40s, neat black beard, calm moral gaze, refined scholar-official posture"),
    ),
    "wang_ao": role_spec(
        "王翱",
        364,
        "broad stern official face with heavy brows, clear eyes and a dense grey beard",
        "black gauze cap and dark crimson senior-official robe",
        "incorruptible veteran minister, blunt, disciplined and unyielding",
        stage("吏部", "late 60s", "late 60s, dense grey beard, severe incorruptible gaze, heavyweight official stance"),
    ),

    # 519-608: Jiajing's accession, Great Rites, Yan Song, and the coming crisis.
    "xingxian_wang": role_spec(
        "兴献王",
        519,
        "soft aristocratic face with mild brows, reserved eyes and a short moustache",
        "dark red princely robe with restrained gold trim and a formal black cap",
        "minor prince and posthumous political catalyst, dignified, cautious and distant",
        stage("藩王", "late 30s", "late 30s, short moustache, reserved princely gaze, formal dark-red robe"),
        aliases=("朱祐杬",),
    ),
    "jiang_taihou": role_spec(
        "蒋太后",
        519,
        "strong oval palace face with arched brows, proud eyes and a firm mouth",
        "dark blue palace-dowager robe with silver phoenix embroidery and formal hairpins",
        "proud defensive dowager, status-conscious, tenacious and politically inconvenient",
        stage("太后", "late 40s", "late 40s, proud guarded gaze, formal dowager bearing, silver-embroidered blue robe"),
    ),
    "zhu_houcong": role_spec(
        "朱厚熜",
        519,
        "thin long imperial face with high forehead, sharp narrow eyes and a thin moustache",
        "imperial yellow dragon robe with dark trim and a formal black imperial cap",
        "aloof doctrinal autocrat, intelligent, suspicious and relentlessly self-certain",
        stage("入京", "mid teens", "mid teens, clean-shaven youthful face, wary brilliant gaze, plain prince travel robe", stage_id="young"),
        stage("嘉靖", "mid 20s", "mid 20s, thin moustache, cold doctrinal stare, formal yellow dragon robe", stage_id="emperor"),
        aliases=("嘉靖帝", "明世宗"),
    ),
    "zhang_cong": role_spec(
        "张璁",
        521,
        "long narrow scholar face with high forehead, sharp brows, intense eyes and a thin black moustache",
        "black gauze cap and dark blue senior-official robe",
        "doctrinal political climber, brilliant, combative and personally unpopular",
        stage("大礼议", "mid 40s", "mid 40s, thin black moustache, aggressive doctrinal gaze, austere scholar-minister stance"),
        aliases=("张孚敬", "张璁"),
    ),
    "gui_e": role_spec(
        "桂萼",
        521,
        "lean sharp official face with arched brows, hard eyes and a thin moustache",
        "black gauze cap and dark green official robe",
        "opportunistic doctrinal ally, clever, abrasive and politically fearless",
        stage("礼部", "late 40s", "late 40s, thin moustache, combative calculating gaze, austere official robe"),
    ),
    "xia_yan": role_spec(
        "夏言",
        548,
        "long dignified face with strong brow ridge, direct eyes, prominent nose and a trim grey beard",
        "black gauze cap and dark red grand-secretary robe",
        "austere senior minister, proud, capable and dangerously contemptuous of enemies",
        stage("首辅", "late 50s", "late 50s, trim grey beard, severe straight-backed dignity, senior cabinet robe"),
    ),
    "yan_song": role_spec(
        "严嵩",
        577,
        "very long narrow face with hollow temples, high thin brows, calculating eyes and a pointed jaw",
        "high black-and-gold ceremonial cap and cinnabar-red grand-secretary robe",
        "patient court predator, ceremonious, ingratiating and quietly menacing",
        stage("礼部", "mid 50s", "mid 50s, thin grey beard, cautious ingratiating gaze, formal ritual-official robe", stage_id="minister"),
        stage("首辅", "late 60s", "late 60s, sparse grey beard, commanding hostile gaze, high ceremonial cap and red robe", stage_id="elder"),
    ),
    "yan_shifan": role_spec(
        "严世蕃",
        598,
        "short-necked heavy body, broad fleshy face, one blind clouded eye and one narrow cunning eye",
        "black gauze cap, dark gold-trimmed robe and a jade belt",
        "brilliant pampered schemer, ruthless, overconfident and grotesquely indulgent",
        stage("侍郎", "early 40s", "early 40s, sparse moustache, one clouded eye, arrogant heavy-bodied minister stance"),
    ),
    "lu_bing": role_spec(
        "陆炳",
        600,
        "strong square face with heavy straight brows, watchful deep-set eyes and a severe jawline",
        "black embroidered guard cap and dark brocade Jinyiwei uniform with a narrow metal belt",
        "imperial secret-police commander, composed, pragmatic and dangerous",
        stage("锦衣卫", "early 40s", "early 40s, short black moustache, controlled menacing stare, dark brocade guard uniform"),
    ),
    "guo_xun": role_spec(
        "郭勋",
        533,
        "broad noble face with heavy brows, confident eyes and a thick black beard",
        "ornate dark-red noble armor over purple ceremonial robe and a decorated cap",
        "privileged military noble, bold, boastful and politically connected",
        stage("武定侯", "late 40s", "late 40s, thick black beard, confident noble gaze, ornate military-court dress"),
    ),
    "yang_shen": role_spec(
        "杨慎",
        529,
        "handsome long scholar face with high brow, brilliant eyes and a thin black moustache",
        "black scholar cap and pale blue-green literary robe",
        "brilliant uncompromising scholar, proud, eloquent and politically doomed",
        stage("翰林", "late 20s", "late 20s, thin moustache, brilliant defiant gaze, refined scholar-official stance"),
    ),
    "xu_jie": role_spec(
        "徐阶",
        579,
        "long pale oval face with high forehead, composed jaw, high arched brows and narrow hooded eyes",
        "black Ming gauze cap and deep blue-purple official robe with a plain round collar",
        "patient hidden strategist, outwardly mild and inwardly relentless",
        stage("礼部", "mid 40s", "mid 40s, temple grey, cautious courtly alertness, restrained blue-purple official robe", stage_id="prime"),
        stage("首辅", "late 50s", "late 50s, thin grey beard, unreadable senior gaze, deep blue-purple grand-secretary robe", stage_id="elder"),
    ),
    "huo_tao": role_spec(
        "霍韬",
        579,
        "square severe official face with heavy brows, hard eyes and a dense black beard",
        "black gauze cap and dark blue senior-official robe",
        "combative doctrinal official, learned, blunt and aggressively partisan",
        stage("礼部", "late 40s", "late 40s, dense black beard, combative rigid gaze, austere senior-official stance"),
    ),
    "xi_shu": role_spec(
        "席书",
        548,
        "long scholarly official face with high brow, calm eyes and a thin grey beard",
        "black gauze cap and dark green ritual-official robe",
        "cautious doctrinal administrator, learned, pragmatic and politically adaptable",
        stage("礼部", "late 50s", "late 50s, thin grey beard, calm adaptive gaze, formal ritual-minister posture"),
    ),
    "zhang_jing": role_spec(
        "张经",
        606,
        "long weathered rectangular face with heavy firm brows, deep-set decisive eyes and a grey-streaked moustache",
        "black Ming gauze cap and dark crimson governor's robe with a leather belt",
        "veteran frontier governor, patient, strategically stubborn and politically exposed",
        stage("总督", "late 50s", "late 50s, grey-streaked moustache, sun-lined severe gaze, veteran governor bearing"),
    ),
    "li_tianchong": role_spec(
        "李天宠",
        608,
        "oval cautious official face with oblique brows, bright wary eyes and a thin moustache",
        "black Ming gauze cap and blue-green governor's robe with restrained silver trim",
        "prudent provincial governor, proud, watchful and politically vulnerable",
        stage("巡抚", "late 40s", "late 40s, thin moustache, cautious dignified gaze, blue-green governor robe"),
    ),
    "zhao_wenhua": role_spec(
        "赵文华",
        597,
        "narrow pale face with pointed jaw, thin high brows and a shallow ingratiating smile",
        "black gauze cap and ornate red ritual-official robe with gold trim",
        "ambitious flatterer, theatrical, opportunistic and ultimately expendable",
        stage("祭海", "mid 40s", "mid 40s, sparse moustache, sycophantic smile, ornate ritual-official dress"),
    ),
    "hu_zongxian": role_spec(
        "胡宗宪",
        608,
        "narrow vertical face with high cheekbones, heavy-lidded appraising eyes and a pointed chin beard",
        "black Ming gauze cap, dark blue official or military robe and a leather field belt",
        "pragmatic crisis strategist, brilliant, compromised and endlessly resourceful",
        stage("总督", "early 40s", "early 40s, black moustache with grey roots, tired strategic gaze, field-ready governor dress"),
    ),
    "yang_jisheng": role_spec(
        "杨继盛",
        597,
        "broad full oval face with strong cheeks, thick arched brows and firm red lips",
        "black Ming gauze cap and red official robe with a dark embroidered collar",
        "unyielding moral courage, direct, solemn and indifferent to personal cost",
        stage("员外郎", "mid 30s", "mid 30s, dense blue-black moustache and full goatee, stern uncompromising gaze"),
    ),
    "shen_lian": role_spec(
        "沈炼",
        577,
        "angular lean face with broad brow, sunken cheeks, strong oblique brows and bright narrowed eyes",
        "black censor's gauze cap and dark censor robe",
        "fierce censorial integrity, proud, abrasive and fearless",
        stage("锦衣卫", "late 30s", "late 30s, short black moustache and pointed goatee, fierce accusatory stare"),
    ),
    "chou_luan": role_spec(
        "仇鸾",
        548,
        "broad square face with heavy jowls, thick aggressive brows and small smug eyes",
        "black gauze cap and dark red military-official robe with a broad leather belt",
        "arrogant military opportunist, boastful, cruel and strategically incompetent",
        stage("总兵", "mid 40s", "mid 40s, heavy black moustache, pompous contemptuous gaze, broad military-official dress"),
    ),
    "zeng_xian": role_spec(
        "曾铣",
        548,
        "lean rectangular face with straight stern brows, clear wide-set eyes and a firm mouth",
        "black gauze cap, dark blue official-military robe and a plain leather belt",
        "capable border strategist, disciplined, loyal and wrongly sacrificed",
        stage("总督", "late 30s", "late 30s, short black moustache and compact goatee, sun-weathered frontier command gaze"),
    ),
    "yang_bo": role_spec(
        "杨博",
        599,
        "angular broad face with thick straight brows, resolute eyes and a short black beard",
        "black gauze cap and dark blue senior-official robe",
        "capable frontier administrator, sturdily practical and politically durable",
        stage("兵部", "early 40s", "early 40s, short black beard, practical resolute gaze, seasoned minister bearing"),
    ),
    "li_shizhen": role_spec(
        "李时珍",
        519,
        "long observant face with a high forehead, calm curious eyes and a thin grey beard",
        "plain dark blue scholar's robe, black cloth cap and a travelling medicine satchel",
        "methodical physician and naturalist, patient, skeptical and quietly rebellious",
        stage("太医", "mid 40s", "mid 40s, thin grey beard, calm empirical gaze, travelling physician-scholar dress"),
    ),
}


def parse_srt_body(text: str) -> str:
    normalized = text.replace("\r\n", "\n")
    blocks = re.split(r"\n\n+", normalized.strip())
    body: list[str] = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        arrow_index = next(
            (index for index, line in enumerate(lines) if "-->" in line), None
        )
        if arrow_index is None:
            continue
        body.extend(lines[arrow_index + 1 :])
    return "".join(body)


def load_episode_texts(
    srt_dir: Path = SRT_DIR, *, max_episode: int = 608
) -> dict[int, str]:
    texts: dict[int, str] = {}
    for path in sorted(srt_dir.glob("*.srt")):
        match = re.match(r"第(\d+)集", path.name)
        if not match:
            continue
        episode = int(match.group(1))
        if 1 <= episode <= max_episode:
            texts[episode] = parse_srt_body(
                path.read_text(encoding="utf-8-sig")
            )
    return texts


def earliest_alias_episode(
    episode_texts: dict[int, str], aliases: Iterable[str]
) -> int | None:
    normalized_aliases = [alias.strip() for alias in aliases if alias.strip()]
    for episode in sorted(episode_texts):
        text = episode_texts[episode]
        if any(alias in text for alias in normalized_aliases):
            return episode
    return None


def historical_arc(episode: int) -> tuple[int, int]:
    for start, end in BATCH_RANGES:
        if start <= episode <= end:
            return start, end
    raise ValueError(f"episode outside 1-608: {episode}")


def discover_first_episode(
    srt_dir: Path, aliases: Iterable[str], *, fallback: int
) -> int:
    episode = earliest_alias_episode(load_episode_texts(srt_dir), aliases)
    return episode if episode is not None else fallback


def build_bible(
    *,
    source_bible: Path = DEFAULT_SOURCE_BIBLE,
    srt_dir: Path = SRT_DIR,
) -> dict[str, Any]:
    source = json.loads(source_bible.read_text(encoding="utf-8-sig"))
    episode_texts = load_episode_texts(srt_dir)
    roles: dict[str, dict[str, Any]] = {}
    for role_id, spec in ROLE_SPECS.items():
        role = json.loads(json.dumps(spec, ensure_ascii=False))
        aliases = (role["display_name"], *role.get("aliases", ()))
        start, end = historical_arc(role["first_episode"])
        arc_texts = {
            episode: text
            for episode, text in episode_texts.items()
            if start <= episode <= end
        }
        discovered = earliest_alias_episode(arc_texts, aliases)
        if discovered is not None:
            role["first_episode"] = discovered
        roles[role_id] = role
    bible = {
        "schema_version": 2,
        "batch": {
            "start_episode": 1,
            "end_episode": 608,
            "policy": (
                "named narrative roles with fixed identity DNA, alias discovery, "
                "and stage-specific grooming across 1-608"
            ),
        },
        "style": source["style"],
        "roles": roles,
    }
    validate_bible(bible, ROOT)
    return bible


def write_bible(bible: dict[str, Any], output: Path = DEFAULT_OUTPUT) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(bible, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the audited 1-608 Ming character bible."
    )
    parser.add_argument("--source-bible", type=Path, default=DEFAULT_SOURCE_BIBLE)
    parser.add_argument("--srt-dir", type=Path, default=SRT_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    bible = build_bible(source_bible=args.source_bible, srt_dir=args.srt_dir)
    if not args.check:
        write_bible(bible, args.output)
    stage_count = sum(len(role["stages"]) for role in bible["roles"].values())
    print(
        json.dumps(
            {
                "roles": len(bible["roles"]),
                "stages": stage_count,
                "first_episode": min(
                    role["first_episode"] for role in bible["roles"].values()
                ),
                "last_first_episode": max(
                    role["first_episode"] for role in bible["roles"].values()
                ),
                "bible": None if args.check else str(args.output),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
