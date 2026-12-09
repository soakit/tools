from __future__ import annotations

import argparse
import csv
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

STYLE_POSITIVE = (
    "整体采用的明代工笔漫画。二维手绘工笔漫画，细墨线勾勒，平涂与矿物色"
    "分层晕染，纸本设色质感，人物比例成人化，衣冠考究；全片统一二维绘制。"
)
STYLE_NEGATIVE = (
    "现代物件,3D渲染,实拍照片,塑料皮肤,三维CG,游戏建模,照片颗粒,童稚大眼,"
    "圆脸复制,重复人脸,畸形手,伪文字,乱码,字幕,水印,logo,边框,多余人物"
)
PROMPT_TAIL = "16:9横构图，前中后景清楚，眼睛与手不贴边，所有纸卷旗帜牌匾保持空白，绝对不生成文字或符号。"


@dataclass(frozen=True)
class Scene:
    scene_id: str
    title: str
    image_description: str
    motion: str
    local_motion: str
    priority_b: bool = False
    priority_c: bool = False

    @property
    def image_prompt(self) -> str:
        return STYLE_POSITIVE + self.image_description + PROMPT_TAIL


SCENES: tuple[Scene, ...] = (
    Scene("01", "三人密谋", "夜景密室内，瘦长阴沉的严嵩、肥胖且一眼浑浊的严世蕃、锦衣卫陆炳围坐，烛光切出明暗，桌面只放空白卷宗。低机位三人中景，各怀鬼胎。", "烛火轻晃，严世蕃缓缓转目冷笑，严嵩捻须，陆炳抬眼审视；镜头极缓推近。", "push", True, True),
    Scene("02", "密令指向", "一只戴玉扳指的手把密封诏令推向案边，朱砂匣与三人衣袖入画，不露全脸。俯视近景，压迫构图。", "手指压住封匣缓慢前推，烛烟横过画面；镜头轻微下压。", "down", True, False),
    Scene("03", "目标夏言", "夏言单人正面胸像，脸部占画面高度至少三成且无遮挡，严格保持清瘦长脸、灰黑长须、眼形、鼻梁、颧骨和年长神态；黑纱帽与暗红首辅袍完整，背后只留压近的宫门阴影。近景，权力压迫感。", "夏言只轻微抬眸，胡须与袖口微动；五官、脸型、眼距和下颌绝不漂移，镜头极缓推近。", "push", True, True),
    Scene("04", "春风得意", "夏言单人正面三分之二半身，站在春日宫院玉兰石阶前，脸朝向镜头且五官清楚，人物占画面高度至少四分之一；红墙与玉兰只在背景，侍从远远虚化，不出现其他官员抢脸。人物介绍中近景。", "夏言正面向镜头稳步走近，抬眸后露出春风得意的神情，衣摆轻扬；镜头稳定跟随人物。", "left", True, True),
    Scene("05", "夏曾同盟", "夏言与曾铣在值房对坐，二人服饰等级分明，桌上是空白地图与茶盏。双人中景，关系亲密但各守分寸。", "曾铣拱手，夏言点头回应，茶烟缓升；镜头从茶杯前景轻移到两人之间。", "right", True, False),
    Scene("06", "边关大将", "曾铣身穿深蓝官军袍与旧甲，站在城楼风口，瘦长方脸、短须，身后旗列与远山清晰。低机位英雄式中景。", "风掀披风与旗面，曾铣稳稳按住刀柄并眺望远方；镜头缓慢上扬。", "up", True, False),
    Scene("07", "陕西三边", "雪后边堡横贯群山，城墙、烽燧、马道和远山层层退远，曾铣与亲兵站在垛口。宏大建立镜头。", "雪粒横飞，远处烽烟升起，曾铣抬手示意；镜头缓慢横移展露边堡纵深。", "left", True, False),
    Scene("08", "年关松懈", "除夕边营内，士兵围火盆饮酒，红灯笼与兵器架同框，门口寒风卷雪。温暖与危险并置的中景。", "火盆火星升起，士兵笑谈，门帘被寒风掀动；镜头从火盆推向门外黑夜。", "push", True, True),
    Scene("09", "蒙古来袭", "开阔雪原上，蒙古骑兵队列沿画面横向疾驰，前景枯草与马蹄扬雪；城墙只作为极远处小比例背景，与所有马匹相隔至少半幅画面的纵深，任何马匹都不接触墙线。紧张远景。", "骑兵队列始终在雪原地面横向奔跑，马匹与城墙保持明显距离，绝不靠近、跨越或穿过城墙；镜头轻微侧向跟随。", "right", False, True),
    Scene("10", "全军出击", "曾铣在军营中央拔令旗下令，士兵从两侧迅速集结，灯笼、兵器和雪地形成强烈动势。低机位广角。", "曾铣挥下令旗，士兵转身奔向马厩，营门大开；镜头快速后拉扩大阵势。", "pull", True, True),
    Scene("11", "将士疑虑", "数名边军将领围在沙盘前皱眉，沙盘地形立体但无文字，曾铣站在中央。群像中景。", "将领们互相对视、摇头，曾铣以手指轻点沙盘；镜头绕人群缓慢侧移。", "right", True, False),
    Scene("12", "鸟群示警", "冬日枯树上喜鹊与乌鸦群起，远处雪尘像骑兵推进，曾铣抬头凝视鸟群。仰视中景。", "鸟群突然炸开飞散，羽毛与雪沫掠过镜头，曾铣目光追随鸟群。", "up", True, True),
    Scene("13", "雪夜伏击", "明军与蒙古骑兵在雪谷遭遇，长枪、马匹和飞雪形成清晰动线，前景曾铣冲锋。高速动作中景。", "双方骑兵迎面冲撞，长枪交错，雪雾爆开；镜头低角度快速前冲。", "push", False, True),
    Scene("14", "穷追猛打", "明军沿雪原追击溃退骑兵，旗帜与马蹄拖出长线，天色压暗，空间纵深强烈。高位远景。", "明军骑阵持续向前推进，败军向山口退去，旗帜猎猎；镜头高速横移。", "left", True, True),
    Scene("15", "得胜回营", "明军列队回营，鼓手与锣手在前，曾铣骑马居中，夕阳照亮雪地和朱红旗帜。庄严中远景。", "队伍缓步前进，鼓槌落下，旗面翻卷，马匹喷出白气；镜头正面慢推。", "push", True, True),
    Scene("16", "众人纳闷", "边军将领围着曾铣窃窃私语，表情疑惑，背景是刚回营的马队与篝火。双人前景、群像后景。", "将领们交换疑惑眼神，曾铣从容下马，披风落下；镜头从众人肩后前移。", "push", False, False),
    Scene("17", "飞鸟识敌", "近景中喜鹊与乌鸦盘旋在枯树和雪天上，曾铣在画面下方微笑，鸟羽细节清晰。象征性构图。", "乌鸦振翅盘旋，几片羽毛落到曾铣肩头，他嘴角缓慢上扬；镜头缓慢环绕。", "right", True, False),
    Scene("18", "得意之患", "曾铣半身特写，笑意刚起，背后鸟群和雪原形成不祥阴影，面部光影一半明亮一半阴沉。情绪近景。", "曾铣笑意扩大，眼神却过度自信，背景阴影缓慢吞没肩线；镜头轻推。", "push", True, True),
    Scene("19", "灯下写疏", "曾铣深夜在军帐中挥笔写奏疏，纸面完全空白，烛火、甲胄和砚台层次清晰。俯侧近景。", "毛笔快速落下，墨滴入砚，纸角被风吹动，烛光摇曳；镜头沿桌面滑向曾铣侧脸。", "right", True, False),
    Scene("20", "河套地图", "俯视巨大河套地形图，黄河弯道、贺兰山与长城以矿物色绘制，所有旗帜和标签完全空白，曾铣双手撑在图边。战略建立镜头。", "曾铣手指沿黄河弯道缓慢移动，烛光扫过地形，空白旗面轻动；镜头缓慢下降。", "down", True, False),
    Scene("21", "蒙古盘踞", "河套边境上蒙古骑手驱赶牲畜并携带战利品，远处是破败明军烽燧。风沙中景。", "骑手队列穿风沙而过，牲畜与马匹移动，烽燧残旗摇动；镜头横向跟随。", "left", True, False),
    Scene("22", "边地荒凉", "贫瘠河套荒原，枯草、风沙、废弃农舍与断墙延展到天际，远处少量牧民。沉静远景。", "风沙掠地，枯草伏倒，破门吱呀摆动，云影快速移动；镜头缓慢前移。", "push", True, False),
    Scene("23", "掠边之害", "蒙古骑兵冲入边地村镇，抢走粮袋与牲畜，村民躲避，构图不血腥但冲突明确。动作中远景。", "骑兵冲过巷口，粮袋被拖走，牲畜惊逃，尘土翻起；镜头手持跟随。", "right", False, True),
    Scene("24", "边民如贩", "边城集市被掀翻，摊贩护住货物，远处城墙缺口与来袭尘烟可见，人物表情清楚。社会苦难中景。", "摊架倾倒，货筐滚动，百姓低头躲避，尘烟逼近；镜头从摊位间穿行。", "push", False, True),
    Scene("25", "热血檄文", "曾铣在书案前奋笔疾书，纸卷堆叠且完全空白，窗外雪光映在脸上，身后甲胄肃立。坚定中近景。", "曾铣连续挥笔，手腕与衣袖快速运动，纸张层层摊开；镜头围绕书案缓慢推进。", "push", True, False),
    Scene("26", "一劳永逸", "曾铣展开一张超长空白奏疏，边关将领在两侧注视，卷轴延伸出画面，红烛排列。仪式感广角。", "卷轴在案上继续展开，将领们同时俯身观看，烛火成排晃动；镜头沿卷轴向前移动。", "right", False, False),
    Scene("27", "嘉靖炼丹", "嘉靖皇帝身着淡黄道袍坐在丹炉旁，烟雾缭绕，瘦长脸与冷眼清楚，宫廷器物华丽而幽暗。静态权力近景。", "丹炉烟雾盘旋，嘉靖缓慢抬眼，指尖捻动香灰，袍袖微动；镜头轻推。", "push", True, True),
    Scene("28", "朱批赞成", "嘉靖执朱笔在空白奏疏上落笔，手指与御案近景，朱砂鲜红，内阁印章与烛台虚化。决定瞬间。", "朱笔落下又抬起，朱砂光泽闪现，纸面微微回弹；镜头俯冲后停住。", "down", True, True),
    Scene("29", "内阁传阅", "明代内阁值房内，多名官员围案传阅空白奏疏，夏言与严嵩分处两端，空间关系紧张。群像全景。", "奏疏在众人手中传递，低语与衣袖动作交错，严嵩始终不动；镜头横移。", "left", False, False),
    Scene("30", "夏言拍案", "夏言一掌拍在奏疏旁，神情激赏，身体前倾，桌面茶盏震动。强烈情绪近景。", "夏言拍案，茶面荡开，纸张弹起又落回，他炯炯直视前方；镜头随动作轻震。", "push", True, True),
    Scene("31", "另写奏章", "夏言在值房另一侧独立挥笔，身旁无人，窗外宫墙投下长影。孤直中景。", "夏言快速落笔，空白纸页一张张翻动，窗外树影摇晃；镜头从侧面缓慢前移。", "push", True, False),
    Scene("32", "冷落严嵩", "夏言抱卷从严嵩面前走过却不看，严嵩坐着垂眼，二人一立一坐形成权力裂痕。双人构图。", "夏言快步经过，衣袖掠过桌角，严嵩眼皮不动；镜头定点，让人物穿过景框。", "still", True, False),
    Scene("33", "严嵩闭目", "严嵩独坐内阁暗处，双眼闭合，手指交叠，周围官员虚化成移动色块。静止威胁近景。", "周围人影缓动，严嵩纹丝不动后忽然微睁一眼，嘴角收紧；镜头极缓推近。", "push", True, False),
    Scene("34", "西苑急行", "夏言沿西苑长廊快步前行，朱柱、湖石与宫灯飞速后退，衣摆飞扬。侧向跟拍动作。", "夏言大步疾行，侍从几乎追赶不上，宫灯光影从脸上掠过；镜头快速侧跟。", "right", True, True),
    Scene("35", "暗处冷笑", "严嵩坐在阴影里，周围光斑移动，他半张脸渐露，嘴角出现极轻冷笑。情绪特写。", "光斑从眼下移到嘴角，严嵩缓缓露出冷笑，指尖敲了一下桌面；镜头静止。", "still", True, False),
    Scene("36", "误判君心", "夏言站在西苑门前忽然停步，背影与远处皇帝殿门重叠，天空压着冷云。迷失感远景。", "夏言停步抬头，殿门缓慢打开却不见人，云影越过庭院；镜头后拉。", "pull", True, True),
    Scene("37", "丹药长生", "嘉靖在香烟与丹炉间闭目，梦幻般的长生图景只在烟雾里闪烁，现实宫殿仍阴沉。象征性中景。", "烟雾形成短暂幻象又散开，嘉靖伸手触碰，丹药微微发亮；镜头绕炉缓慢移动。", "right", True, True),
    Scene("38", "败仗忧思", "皇帝案上摊着空白战报与粮册，画面叠化出雪地伤兵、运粮车和疲惫信使。多层叙事构图。", "战报纸页被风翻动，伤兵与粮车叠影缓慢浮现又淡去；镜头轻微后退。", "pull", True, False),
    Scene("39", "诏书骤降", "一名内侍将密封诏书放到严嵩面前，严嵩跪接，周围官员退开，烛影骤暗。权力转折中景。", "内侍双手递下诏书，严嵩先愣后迅速俯身接住，众人齐齐后退；镜头下压。", "down", True, True),
    Scene("40", "严嵩奔归", "严嵩抱着诏书在宫道疾跑，袍摆与长须飞扬，宫门在后方缩小，表情惊急又兴奋。速度感远景。", "严嵩提袍奔跑，诏书紧抱胸前，宫灯连续掠过；镜头低角度快速后退。", "pull", True, True),
    Scene("41", "父子夜谋", "严嵩与严世蕃在严府密室内对坐，烛台密集，窗外无月，空白书卷堆在桌上。幽暗双人中景。", "严嵩把诏书拍在桌上，严世蕃抚须前倾，烛火因动作同时摇晃；镜头轻推。", "push", True, False),
    Scene("42", "上书弹劾", "严世蕃站起身指向摊开的空白弹章，手势强势，严嵩在旁迟疑，屏风投下巨影。权力反转构图。", "严世蕃猛然起身指向弹章，严嵩后靠又停住，屏风影子扩大；镜头仰拍。", "up", True, False),
    Scene("43", "难以下手", "严嵩握着笔停在空白纸前，眉头紧锁，严世蕃在背景阴影中等待。犹豫情绪近景。", "笔尖悬停，墨滴将落未落，严嵩目光游移，背景严世蕃缓缓靠近；镜头微推。", "push", True, False),
    Scene("44", "一策定杀", "严世蕃俯身在父亲耳边低语，手指在桌面阴影中圈出一块空白，表情阴狠。极近双人构图。", "严世蕃贴近低语，手指缓慢画圈，严嵩眼神由迟疑转为狠厉；镜头缓慢下压。", "down", True, False),
    Scene("45", "同盟陆炳", "夜色中严世蕃与陆炳在锦衣卫值房门前相对而立，灯笼冷光，飞鱼服纹样与绣春刀清楚。对峙式双人中景。", "严世蕃递出密信，陆炳先不接，随后抬手压住信角；镜头侧向滑移。", "right", True, True),
    Scene("46", "一拍即合", "严世蕃与陆炳隔案握手，面上带笑但眼神互相戒备，案上空白密信与酒盏。阴谋同盟近景。", "两只手缓慢握紧，酒盏轻震，二人笑意加深；镜头绕桌面轻移。", "right", True, False),
    Scene("47", "不敢叫板", "陆炳与严世蕃坐在昏暗堂中，远处墙面投出夏言巨大阴影，两人身体后缩。心理压迫构图。", "墙面阴影逐渐扩大，二人同时沉默，陆炳按住刀柄又松开；镜头后拉。", "pull", True, False),
    Scene("48", "舌战旧影", "回忆式高对比画面，年轻些的夏言在朝堂中央挥袖陈词，张璁与群臣在两侧震动，朱柱庄严。历史闪回全景。", "夏言挥袖指向群臣，众人衣冠与烛火齐动，画面带纸灰闪烁；镜头快速横移。", "left", False, True),
    Scene("49", "记忆生寒", "现实中的陆炳与严世蕃回想起朝堂威压，额头冒汗，桌面烛火拉出细长影子。情绪近景。", "二人同时咽下口水，烛火猛烈一跳，影子缩回脚边；镜头轻震。", "still", True, True),
    Scene("50", "锁定曾铣", "河套地图与边关城楼在画面中交叠，一只手指向曾铣所在边地，所有标记保持空白图形。概念化战略镜头。", "手指缓慢落在边关位置，地图纹理与城楼叠影同时放大；镜头俯冲。", "down", True, False),
    Scene("51", "扳曾倒夏", "夏言与曾铣背靠背的象征构图，一条朱砂线从边关延伸到朝堂并收紧，环境保持具象宫殿与雪原。象征性远景。", "朱砂线从雪原向宫门收紧，两人仍背靠背站立，风与雪穿过画面；镜头环绕。", "right", True, False),
    Scene("52", "无隙可乘", "曾铣独自站在边关城墙，身姿端正，身后清简营帐与整肃士兵，没有任何奢华物件。坚定全景。", "曾铣巡城前行，士兵行礼，旗帜笔直，风沙不能使他动摇；镜头正面跟移。", "left", False, False),
    Scene("53", "陆炳转念", "陆炳在锦衣卫诏狱入口突然停步，眼睛向侧一转，背后铁门与火把形成冷硬纵深。灵感瞬间近景。", "陆炳眼珠转动，火把被风压低，他缓慢回头看向诏狱深处；镜头随视线推进。", "push", True, True),
    Scene("54", "狱中奇策", "陆炳推开诏狱厚重铁门，门内只剩一道囚徒剪影，火光从门缝切入，严世蕃在后方露出笑意。纵深构图。", "铁门缓慢开启，锁链震动，囚徒影子抬头，后方严世蕃笑容浮现；镜头穿门推进。", "push", True, False),
    Scene("55", "仇鸾登场", "仇鸾戴沉重镣铐坐在牢房草席上，方脸厚腮、怒眉、乱须，墙面斑驳，铁栏前景清晰。人物建立中景。", "仇鸾缓慢抬头，镣铐拖地，铁栏影子扫过面部；镜头从铁栏外推近。", "push", True, True),
    Scene("56", "旧怨由来", "分屏式构图左侧甘肃边塞曾铣上奏，右侧牢中仇鸾怒视，中间由空白军报连接，人物与场景保持二维漫画统一。叙事拼贴。", "左右画面中曾铣落笔、仇鸾挣扎，中间纸卷逐渐合拢；镜头轻推。", "push", False, False),
    Scene("57", "恨意咬牙", "仇鸾双手抓铁栏，额头青筋，牙关紧咬，牢房火光在眼中反射，表情仇恨而不夸张。情绪特写。", "仇鸾抓紧铁栏，锁链绷直，呼吸加重，火光在瞳孔跳动；镜头极缓推近。", "push", True, True),
    Scene("58", "收网布局", "严嵩、严世蕃、陆炳与牢中仇鸾以四个空间层次同时出现，朱砂线从四方汇成网，象征阴谋完成。宏大象征镜头。", "四条阴影缓慢汇合，人物依次抬眼，朱砂网线收紧；镜头从俯视抬高。", "up", False, True),
    Scene("59", "忠奸对照", "左侧曾铣在雪关迎风执旗，右侧三名权臣在暖阁围案，冷暖色彩对撞，中间留出清晰分割。结尾对照构图。", "左边旗帜与飞雪持续运动，右边烛火与衣袖缓慢晃动，两边同时定格；镜头后拉。", "pull", True, False),
    Scene("60", "下回悬念", "夜色宫道上，一封密封诏令被快马送向远方，夏言与曾铣的剪影在远处城墙下，乌云压城。章节悬念远景。", "快马从前景疾驰而出，诏令在鞍侧晃动，远处两人剪影被云影覆盖；镜头追随。", "left", True, True),
)


SEGMENT_SCENES: tuple[str, ...] = (
    "01", "01", "02", "03",
    "04", "05", "06", "07", "06", "08", "09", "10", "11", "12", "15",
    "16", "17", "17", "18", "18",
    "19", "20", "20", "21", "21", "22", "22", "23", "23", "24", "24",
    "25", "26", "27", "28",
    "29", "31", "32", "33", "33", "33",
    "34", "35", "36", "36", "27", "37", "38", "38", "35", "39",
    "39", "40", "41", "41", "42", "43", "43", "44", "45", "46",
    "47", "48", "50", "51", "52", "53", "54", "55", "56", "56",
    "57", "58", "59", "60",
)

PRIORITY_A: tuple[int, ...] = tuple(range(1, 76))
PRIORITY_B: tuple[int, ...] = (
    1, 2, 4, 6, 8, 10, 12, 14, 15, 17, 18, 19, 20, 21, 22, 23, 25, 27,
    28, 30, 33, 34, 36, 38, 40, 42, 43, 45, 49, 50, 53, 55, 57, 58, 60,
    63, 64, 67, 69, 72, 74, 75,
)
PRIORITY_C: tuple[int, ...] = (
    1, 3, 10, 12, 14, 15, 21, 23, 24, 28, 30, 34, 39, 40, 43, 45, 49, 53, 55, 57, 58, 60, 63, 72, 75,
)


@dataclass(frozen=True)
class SrtCue:
    start: float
    end: float
    text: str


def make_video_prompt(scene: Scene) -> str:
    return (
        "首帧严格锁定。"
        + scene.motion
        + "保持同一人物脸型、服饰、帽子和场景，镜头稳定，动作自然；"
        "不新增人物，不改变构图，不生成文字或水印。"
    )


def _srt_seconds(value: str) -> float:
    match = re.fullmatch(r"(\d+):(\d+):(\d+)(?:,(\d+))?", value.strip())
    if not match:
        raise ValueError(f"invalid SRT time: {value!r}")
    hours, minutes, seconds, millis = match.groups()
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis or "0") / 1000.0
    )


def parse_srt(path: Path) -> list[SrtCue]:
    content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    cues: list[SrtCue] = []
    for block in re.split(r"\n{2,}", content.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        start_value, end_value = [part.strip() for part in lines[1].split("-->", 1)]
        cues.append(SrtCue(_srt_seconds(start_value), _srt_seconds(end_value), "".join(lines[2:])))
    if not cues:
        raise ValueError(f"no cues found in {path}")
    return cues


def _normalized(value: str) -> str:
    return re.sub(r"[\s，。！？；：、“”‘’《》〈〉—…,.!?;:'\"()（）\-]", "", value)


def _segment_starts(segments: list[dict[str, Any]], cues: list[SrtCue]) -> list[float]:
    starts: list[float] = []
    cue_index = 0
    for segment_index, segment in enumerate(segments):
        target = _normalized(str(segment.get("text") or ""))
        if not target:
            raise ValueError(f"segment {segment_index + 1} has no text")
        collected = ""
        first_start: float | None = None
        while cue_index < len(cues) and len(collected) < len(target):
            if first_start is None:
                first_start = cues[cue_index].start
            collected += _normalized(cues[cue_index].text)
            cue_index += 1
        if first_start is None or not collected.startswith(target):
            raise ValueError(
                f"could not align segment {segment_index + 1}: target={target[:40]!r} "
                f"collected={collected[:80]!r}"
            )
        starts.append(first_start)
    return starts


def build_shot_plan(qa_path: Path, srt_path: Path, duration: float) -> list[dict[str, Any]]:
    qa = json.loads(qa_path.read_text(encoding="utf-8"))
    segments = qa.get("segments")
    if not isinstance(segments, int) or segments != len(qa.get("results", [])):
        raise ValueError(f"invalid QA segment count in {qa_path}")
    results = qa["results"]
    if len(results) != len(SEGMENT_SCENES):
        raise ValueError(
            f"episode QA has {len(results)} segments, expected {len(SEGMENT_SCENES)}"
        )
    starts = _segment_starts(results, parse_srt(srt_path))
    if starts[0] > 0.001:
        starts[0] = 0.0
    scene_lookup = {scene.scene_id: scene for scene in SCENES}
    shots: list[dict[str, Any]] = []
    for index, (segment, scene_id, start) in enumerate(
        zip(results, SEGMENT_SCENES, starts), 1
    ):
        end = starts[index] if index < len(starts) else duration
        if end <= start:
            raise ValueError(f"non-positive shot duration at shot {index}: {start} -> {end}")
        scene = scene_lookup[scene_id]
        shots.append(
            {
                "shot": index,
                "shot_id": f"609_s{index:03d}",
                "start_sec": round(start, 3),
                "end_sec": round(end, 3),
                "duration_sec": round(end - start, 3),
                "scene_id": scene_id,
                "scene_title": scene.title,
                "asset": f"keyframes/{scene_id}_{scene.title}.png",
                "segment_text": str(segment.get("text") or ""),
                "motion": scene.motion,
                "local_motion": scene.local_motion,
            }
        )
    shots[-1]["end_sec"] = round(duration, 3)
    shots[-1]["duration_sec"] = round(duration - shots[-1]["start_sec"], 3)
    return shots


def requested_api_duration(seconds: float) -> int:
    if seconds <= 5.25:
        return 5
    if seconds <= 10.75:
        return 10
    if seconds <= 15.25:
        return 15
    if seconds <= 20.25:
        return 20
    return 30


def _write_csv(path: Path, rows: Iterable[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_production(root: Path, shots: list[dict[str, Any]]) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    scene_lookup = {scene.scene_id: scene for scene in SCENES}
    image_rows = []
    for scene in SCENES:
        image_rows.append(
            {
                "name": f"{scene.scene_id}_{scene.title}",
                "prompt": scene.image_prompt,
                "size": "1920*1080",
                "negative_prompt": STYLE_NEGATIVE,
            }
        )
    _write_csv(root / "keyframes.csv", image_rows, ["name", "prompt", "size", "negative_prompt"])

    shot_rows = []
    for shot in shots:
        scene = scene_lookup[shot["scene_id"]]
        shot_rows.append(
            {
                **shot,
                "video_prompt": make_video_prompt(scene),
                "duration_api": requested_api_duration(shot["duration_sec"]),
            }
        )
    _write_csv(root / "shots.csv", shot_rows, list(shot_rows[0]))

    priorities = {
        "A": set(PRIORITY_A),
        "B": set(PRIORITY_B),
        "C": set(PRIORITY_C),
    }
    counts: dict[str, int] = {}
    for version, selected in priorities.items():
        rows = []
        for shot in shot_rows:
            if shot["shot"] not in selected:
                continue
            rows.append(
                {
                    "name": shot["shot_id"],
                    "prompt": shot["video_prompt"],
                    "duration": shot["duration_api"],
                    "size": "1920x1080",
                    "ref_image": shot["asset"],
                }
            )
        _write_csv(
            root / f"video_{version}.csv",
            rows,
            ["name", "prompt", "duration", "size", "ref_image"],
        )
        counts[version] = len(rows)

    report = {
        "episode": 609,
        "duration": round(sum(shot["duration_sec"] for shot in shots), 3),
        "shots": len(shots),
        "keyframes": len(SCENES),
        "video_jobs": counts,
        "priority_b": list(PRIORITY_B),
        "priority_c": list(PRIORITY_C),
        "prompt_limits": {"image": 500, "negative": 200, "video": 500},
    }
    (root / "_plan_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the shared 609 quality production plan.")
    parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v1"))
    parser.add_argument("--qa", type=Path, default=Path("srts_continued_audio/qa/第609集_夏言的死穴.json"))
    parser.add_argument("--srt", type=Path, default=Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"))
    parser.add_argument("--duration", type=float, default=460.18)
    args = parser.parse_args()
    shots = build_shot_plan(args.qa, args.srt, args.duration)
    report = write_production(args.root, shots)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
