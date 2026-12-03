from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from .config import AppConfig
from .models import Clause, Issue, Level, Measurement, Report
from .text_anomaly import find_text_anomalies
from .text_processor import VALID_NUMBER, extract_measurements, normalize_gender, normalize_side, split_clauses


RULE_NAMES = {
    "M001": "缺少指导医生", "M002": "检查所见为空", "M003": "诊断印象为空",
    "M004": "性别缺失或无法识别", "M005": "姓名为空", "M006": "检查医生为空",
    "F001": "连续词语重复", "F002": "复合尺寸缺少单位", "F003": "单位前缺少数值",
    "F004": "数值格式损坏", "F005": "乱码或无意义字符", "F006": "诊断子句缺少声像",
    "F008": "模板占位符残留", "F009": "固定医学措辞错误",
    "F010": "医学模板语法冲突",
    "T001": "超出参考上限", "T002": "低于参考下限", "T003": "不在参考范围内",
    "T004": "数值疑似录入错误", "L001": "性别与器官不一致",
    "L002": "左右侧别相反", "L003": "阳性所见与正常诊断矛盾",
    "L004": "报告内部自相矛盾", "L005": "数量不一致",
    "S001": "肝外胆管扩张未在诊断报告",
    "S002": "膀胱尿少但诊断膀胱正常", "S003": "女性尿少缺少盆腔受限描述",
    "S004": "男性尿少缺少前列腺受限描述", "S005": "显示不清又写未见异常",
    "S006": "宫颈异常但诊断写子宫正常", "S007": "脾长径增大未在诊断报告",
    "S008": "脂肪肝诊断缺少所见依据", "S009": "卵巢阳性所见与双侧正常模板冲突",
    "S010": "前列腺强回声与内部回声均匀矛盾",
    "S011": "前列腺回声欠均匀又写其内未见异常",
    "S012": "乳腺诊断缺少 BI-RADS 分级",
    "S013": "单侧卵巢正常结论遗漏",
    "S014": "肝多发囊肿与否定所见矛盾",
    "S015": "前列腺钙化诊断与正常所见矛盾",
    "S016": "诊断内同一器官阳性与整体正常矛盾",
    "S017": "甲状腺囊肿数量不一致",
    "S018": "甲状腺回声不均又写叶内未见异常",
    "S019": "甲状腺所见均匀与诊断不均矛盾",
    "S020": "已检查器官缺少诊断结论",
    "S021": "前列腺正常所见与增生诊断矛盾",
    "S022": "阳性所见未在诊断覆盖",
    "S023": "诊断遗漏多发属性",
    "S024": "器官已切除却诊断正常",
}

MALFORMED_NUMBER_RE = re.compile(r"(?<!\d)\.\d+|\d+\.\.\d+|[×xX]\s*\.\d+")
DAMAGED_COMPOSITE_RE = re.compile(
    r"(?P<value>(?:大小|范围)\s*(?:约\s*)?"
    r"\d+(?:\.\d+)?(?:\s*[，,、]\s*\d+(?:\.\d+)?){1,2}(?:\s*整)?)"
    r"(?!\s*(?:cm|mm|[×xX]|\d))",
    re.IGNORECASE,
)
DAMAGED_LENGTH_RE = re.compile(
    rf"(?<![\d.])(?P<value>{VALID_NUMBER}\s*(?:"
    rf"[×xX]\s*c\s*{VALID_NUMBER}\s*(?:cm|mm|m)"
    rf"|m(?:\s*[×xX]\s*{VALID_NUMBER}\s*(?:cm|mm)){{1,2}}))(?![a-z])",
    re.IGNORECASE,
)
BARE_LENGTH_UNIT_RE = re.compile(
    r"(?:厚度?|内径|直径|长径|宽径|深度?|距离|大小)\s*[:：]?\s*(?:约|为)?\s*"
    rf"(?P<value>{VALID_NUMBER}\s*m)(?=\s*(?:[，,、。；;）)]|$))",
    re.IGNORECASE,
)
INCOMPLETE_COMPOSITE_RE = re.compile(
    r"(?:大小|范围|厚度?|长径|内径)\s*[:：]?\s*(?:约|为)?\s*"
    rf"(?P<value>[×xX]\s*(?:{VALID_NUMBER}\s*)?(?:cm|mm))(?![A-Za-z])",
    re.IGNORECASE,
)
F002_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?(?:\s*[×xX]\s*\d+(?:\.\d+)?){1,2})"
    r"(?!\s*(?:cm|mm|[×xX\d.]))",
    re.IGNORECASE,
)
S005_PREDICATE_RE = re.compile(r"显示不清|未见(?:明显)?异常|正常")
UNIT_TOKEN_RE = re.compile(r"(?<![A-Za-z])(cm|mm)(?![A-Za-z])", re.IGNORECASE)
REPEATED_PUNCTUATION_RE = re.compile(
    r"(?:[，,]{2,}|[。．]{2,}|(?<![\d.])\.\.(?![\d.])|[；;]{2,}|[：:]{2,}|、{2,}|[！？!?]{2,})"
)
CLOCK_ORDER_RE = re.compile(r"点钟\s*([0-9０-９]{1,2})\s*方向")
BLADDER_WALL_RE = re.compile(
    r"膀胱(?!壁)((?:毛糙|增厚)(?:\s*[、，,和及]\s*(?:毛糙|增厚))*)"
)
THYROID_SIDE_ORDER_RE = re.compile(r"甲状腺侧(?P<side>[左右])叶")
GALLBLADDER_PLURAL_SIZE_RE = re.compile(
    r"胆囊[^。；;\r\n]{0,100}?(?P<verb>探及|可见|见)"
    r"[^。；;\r\n]{0,20}?(?:多个|多发|数个|多枚)"
    r"[^。；;\r\n]{0,30}?(?:强回声(?:光)?团|结石|息肉)"
    r"[^。；;\r\n]{0,30}?(?P<size>(?<!较)大小约)"
)
GALLBLADDER_EXPLICIT_SINGLE_RE = re.compile(
    r"(?:其中(?:的)?(?:一|1)(?:个|枚|处)|最大(?:者|的)?)"
    r"[^，,。；;\r\n]{0,8}$"
)
COMPLETED_SURGERY_GRAMMAR_RE = re.compile(
    r"(?P<wrong>已(?:行)?(?:切除|摘除|切开|修补|置换|消融)术)(?!后)"
)
MODAL_NEGATION_GRAMMAR_RE = re.compile(
    r"(?P<wrong>可未(?:见)?(?P<state>扩张|增宽|显示|探及|发现))"
)
MALE_ORGAN_CONTEXT_RE = re.compile(r"前列腺|精囊(?:腺)?|睾丸|附睾")
FEMALE_CYCLE_TERM_RE = re.compile(r"月经|经期|绝经")
FATTY_LIVER_SUPPORT_RE = re.compile(
    r"(?:"
    r"肝(?!外胆管|内胆管)[^。；;\r\n]{0,45}回声[^。；;\r\n]{0,12}"
    r"(?:增强|增高|增密|细密|较密|密集|增粗|粗强|稍强|较强)"
    r"|肝肾[^。；;\r\n]{0,15}(?:反差|对比)[^。；;\r\n]{0,8}(?:增强|增大|明显)"
    r"|肝(?!外胆管|内胆管)[^。；;\r\n]{0,45}(?:深部|远场|后场)"
    r"(?:回声)?[^。；;\r\n]{0,8}(?:衰减|减弱)"
    r"|肝(?!外胆管|内胆管)[^。；;\r\n]{0,55}"
    r"(?:血管纹理|肝内血管|管道结构)[^。；;\r\n]{0,10}(?:欠清|不清)"
    r"|明亮肝"
    r")"
)
FATTY_LIVER_NORMAL_RE = re.compile(
    r"(?:"
    r"肝(?!外胆管|内胆管)[^。；;\r\n]{0,45}(?:实质)?"
    r"回声[^。；;\r\n]{0,6}(?:均匀|均质|正常)"
    r"|肝(?!外胆管|内胆管)[^。；;\r\n]{0,100}未见(?:明显)?异常回声"
    r"|肝(?:脏)?(?:整体)?未见(?:明显)?异常"
    r")"
)
LIVER_LIMITED_RE = re.compile(
    r"(?:检查受限|观察受限|肝[^。；;\r\n]{0,20}(?:显示不清|切面不清|切面显示不清))"
)
OVARY_POSITIVE_RE = re.compile(
    r"(?P<side>左|右)侧?卵巢"
    r"(?:(?![左右双]侧?卵巢)[^。；;\r\n]){0,50}?"
    r"(?P<verb>探及|可见|见)"
    r"(?:(?![左右双]侧?卵巢)[^。；;\r\n]){0,25}?"
    r"(?:无回声|低回声|高回声|混合回声|囊肿|结节|包块|肿块|占位)"
)
BILATERAL_OVARY_NORMAL_RE = re.compile(
    r"双侧卵巢[^。；;\r\n]{0,16}"
    r"(?:大小[^。；;\r\n]{0,4}形态|形态[^。；;\r\n]{0,4}大小)"
    r"[^。；;\r\n]{0,5}正常"
)
OVARY_PHYSIOLOGIC_TERMS = ("卵泡", "优势卵泡", "黄体")
OVARY_SIDE_NORMAL_RE = re.compile(
    r"(?P<side>左|右)侧?卵巢"
    r"(?:(?![左右双]侧?卵巢)[^。；;\r\n]){0,35}?"
    r"(?:大小[^。；;\r\n]{0,8}形态|形态[^。；;\r\n]{0,8}大小)"
    r"[^。；;\r\n]{0,10}正常"
    r"(?:(?![左右双]侧?卵巢)[^。；;\r\n]){0,30}?"
    r"(?:内部结构|其内|内)[^。；;\r\n]{0,10}未见(?:明显)?异常"
)
OVARY_DIAG_POSITIVE_RE = re.compile(
    r"(?P<side>左|右)侧?卵巢"
    r"(?:(?![左右双]侧?卵巢)[^。；;\r\n]){0,35}?"
    r"(?P<lesion>囊肿|结节|包块|肿块|占位|低回声|无回声|高回声|混合回声)"
)
SIDE_LOBE_RE = re.compile(r"(?P<wrong>(?P<side>左|右)侧叶)(?!(?:间|段|状|支|动脉|静脉))")
KIDNEY_SUBJECTS = {"双肾", "肾脏", "左肾", "右肾", "肾"}
ADDITIONAL_SCOPE_TERMS = (
    "双肾", "左肾", "右肾", "肾脏", "肾上腺", "乳腺", "乳房", "左乳", "右乳", "双乳",
    "精囊腺", "精囊", "阴囊", "睾丸", "附睾", "输尿管", "宫腔", "子宫体", "阴道",
)
PROSTATE_UNIFORM_RE = re.compile(r"内部回声均匀")
PROSTATE_UNEVEN_RE = re.compile(r"内部回声(?:欠均匀|不均匀)")
PROSTATE_STRONG_ECHO_RE = re.compile(
    r"(?:其内|前列腺内)[^。；;\r\n]{0,18}"
    r"(?P<verb>探及|可见|见)[^。；;\r\n]{0,16}强回声(?:斑|灶|点|团)?"
)
PROSTATE_NO_ABNORMAL_ECHO_RE = re.compile(
    r"(?:其内|前列腺内)未见(?:明显)?异常回声"
    r"(?!区|灶|结节|占位|斑|团)"
)
PROSTATE_UNIFORM_EXCEPTION_RE = re.compile(
    r"除[^。；;\r\n]{0,30}强回声[^。；;\r\n]{0,12}(?:之?外)"
    r"[^。；;\r\n]{0,20}(?:其余|余下)?(?:内部)?回声均匀"
)
PROSTATE_RATIO_NORMAL_RE = re.compile(r"内外腺比例正常")
PROSTATE_CALCIFICATION_DIAG_RE = re.compile(
    r"前列腺[^。；;\r\n]{0,35}?(?P<lesion>钙化(?:斑|灶)?)"
)
PROSTATE_CALCIFICATION_SUPPORT_RE = re.compile(
    r"前列腺[^。；;\r\n]{0,45}?(?P<verb>探及|可见|见)"
    r"[^。；;\r\n]{0,18}(?:强回声(?:斑|灶|点|团)?|钙化(?:斑|灶)?)"
)
PROSTATE_GRADE_ONE_HYPERPLASIA_RE = re.compile(
    r"前列腺[^。；;\r\n]{0,20}(?:I|Ⅰ|1|一)\s*[°º度]?\s*增生",
    re.IGNORECASE,
)
PROSTATE_ENLARGEMENT_SUPPORT_RE = re.compile(
    r"(?:前列腺[^。；;\r\n]{0,90}(?:体积|大小)?(?:增大|增生)|"
    r"内外腺比例(?:失常|异常))"
)
LIVER_NEGATED_MULTIPLE_CYST_RE = re.compile(
    r"肝内\s*未\s*(?:探及|可见|见|发现)\s*"
    r"(?:多个|多发|数个)\s*(?:无回声|囊性(?:回声|结构)?)"
)
LIVER_MULTIPLE_CYST_DIAG_RE = re.compile(
    r"(?:"
    r"肝(?:脏|内)?[^。；;\r\n]{0,16}(?:多发|多个|数个)[^。；;\r\n]{0,8}囊肿"
    r"|肝(?:脏|内)?[^。；;\r\n]{0,8}囊肿[^。；;\r\n]{0,8}(?:多发|多个|数个)"
    r")"
)
KIDNEY_CYST_DIAG_RE = re.compile(
    r"(?P<side>左|右)肾"
    r"(?:(?![左右双]肾)[^。；;\r\n]){0,30}?"
    r"(?P<lesion>囊肿)"
)
DIAGNOSIS_POSITIVE_SUBJECT_RE = re.compile(
    r"(?P<subject>"
    r"左肾|右肾|双肾|两肾|肾脏|"
    r"肝脏|肝|胆囊|胆|胰腺|胰|(?<!副)脾脏|(?<!副)脾|"
    r"膀胱|前列腺|子宫|"
    r"左侧卵巢|右侧卵巢|双侧卵巢|左卵巢|右卵巢|双卵巢|"
    r"甲状腺|双侧乳腺|左侧乳腺|右侧乳腺|乳腺"
    r")"
    r"(?P<body>[^。；;\r\n]{0,55})"
)
DIAGNOSIS_POSITIVE_TERM_RE = re.compile(
    r"囊肿|结石|钙化(?:斑|灶)?|结节|包块|肿块|占位|"
    r"(?:稍高|较高|稍低|较低|强|低|高|混合)回声(?:斑|灶|团|结节|区)?|"
    r"导管(?:扩张|增宽)|扩张|增宽|增生|肥大|体积偏小|回声不均"
)
BREAST_DUCT_DILATION_RE = re.compile(
    r"(?:乳腺|乳房|左乳|右乳|双乳)[^。；;\r\n]{0,30}"
    r"导管[^。；;\r\n]{0,8}(?P<state>扩张|增宽)"
)
BREAST_MULTIPLE_CYSTIC_FINDING_RE = re.compile(
    r"(?:乳腺|乳房|左乳|右乳|双乳)[^。；;\r\n]{0,35}"
    r"(?P<quantity>多个|多发|数个|多枚)"
    r"[^。；;\r\n]{0,15}(?:囊性回声(?:结节)?|无回声|囊肿|囊性结构)"
)
BREAST_CYSTIC_DIAG_RE = re.compile(
    r"(?:乳腺|乳房|左乳|右乳|双乳)[^。；;\r\n]{0,45}"
    r"(?:囊性回声(?:结节)?|无回声|囊肿|囊性结构)"
)
MULTIPLE_TERM_RE = re.compile(r"多个|多发|数个|多枚")
RESECTED_ORGAN_RE = re.compile(
    r"(?P<subject>"
    r"双侧附件(?:区)?|左侧附件(?:区)?|右侧附件(?:区)?|"
    r"双侧卵巢|左侧卵巢|右侧卵巢|左卵巢|右卵巢|"
    r"左肾|右肾|双肾|胆囊|脾脏|脾|子宫|前列腺|甲状腺"
    r")"
    r"(?P<between>[^，,。；;\r\n]{0,12}?)"
    r"(?P<state>切除术后|摘除术后|已切除|已摘除|缺如|切除术|摘除术)"
)
THYROID_CYST_FINDING_RE = re.compile(
    r"甲状腺(?P<side>左|右)侧?叶"
    r"(?:(?!甲状腺[左右]侧?叶)[^。；;\r\n]){0,45}?"
    r"(?P<verb>探及|可见|见)\s*"
    r"(?P<quantity>一(?:个)?|单个|单发|多个|多发|数个)"
    r"[^。；;\r\n]{0,8}(?:无回声|囊肿)"
)
THYROID_CYST_DIAG_RE = re.compile(
    r"甲状腺(?P<side>左|右)侧?叶"
    r"(?:(?!甲状腺[左右]侧?叶)[^。；;\r\n]){0,18}?"
    r"(?P<quantity>一个|单个|单发|一枚|多个|多发|数个)"
    r"[^。；;\r\n]{0,10}(?:胶质)?囊肿"
)
THYROID_UNIFORM_RE = re.compile(r"(?:内部|实质)?回声(?:细小)?均匀")
THYROID_UNEVEN_RE = re.compile(r"(?:内部|实质)?回声(?:欠均匀|不均匀|不均)")
THYROID_LOBE_NO_ABNORMAL_RE = re.compile(
    r"(?P<side>左|右)侧?叶未见(?:明显)?异常回声"
    r"(?!区|灶|结节|占位|斑|团)"
)
THYROID_UNEVEN_DIAG_RE = re.compile(
    r"甲状腺[^。；;\r\n]{0,50}(?:内部|实质)?回声(?:欠均匀|不均匀|不均)"
)
NORMAL_DIAGNOSIS_RE = re.compile(
    r"未见(?:明显)?异常(?:声像|回声|改变)?|正常声像"
)
DIAGNOSIS_NUMBER_PREFIX_RE = re.compile(r"^(?:[（(]\d+[）)]|\d+[、.])\s*")
NORMAL_GROUP_ALIASES = {
    "肝": {"肝"},
    "肝脏": {"肝"},
    "胆": {"胆囊"},
    "胆囊": {"胆囊"},
    "胰": {"胰"},
    "胰腺": {"胰"},
    "脾": {"脾"},
    "脾脏": {"脾"},
    "副脾": {"副脾"},
    "左肾": {"左肾"},
    "右肾": {"右肾"},
    "双肾": {"左肾", "右肾"},
    "两肾": {"左肾", "右肾"},
    "左输尿管": {"左输尿管"},
    "右输尿管": {"右输尿管"},
    "左侧输尿管": {"左输尿管"},
    "右侧输尿管": {"右输尿管"},
    "双侧输尿管": {"左输尿管", "右输尿管"},
    "膀胱": {"膀胱"},
    "子宫": {"子宫"},
    "宫颈": {"宫颈"},
    "左侧卵巢": {"左卵巢"},
    "左卵巢": {"左卵巢"},
    "右侧卵巢": {"右卵巢"},
    "右卵巢": {"右卵巢"},
    "双侧卵巢": {"左卵巢", "右卵巢"},
    "双卵巢": {"左卵巢", "右卵巢"},
    "左侧附件区": {"左卵巢"},
    "左侧附件": {"左卵巢"},
    "右侧附件区": {"右卵巢"},
    "右侧附件": {"右卵巢"},
    "双侧附件区": {"左卵巢", "右卵巢"},
    "双侧附件": {"左卵巢", "右卵巢"},
    "前列腺": {"前列腺"},
    "甲状腺": {"甲状腺"},
    "乳腺": {"乳腺"},
    "双侧乳腺": {"乳腺"},
    "双乳": {"乳腺"},
}
REQUIRED_CONCLUSION_ALIASES = {
    "肝": (r"肝(?:脏)?",),
    "胆囊": (r"胆囊", r"(?<!肝内)(?<!肝外)胆(?!管)"),
    "脾": (r"(?<!副)脾(?:脏)?",),
    "胰": (r"胰(?:腺)?",),
    "肾": (r"(?:双|两|左|右)?肾(?:脏)?",),
    "膀胱": (r"膀胱",),
    "前列腺": (r"前列腺",),
    "子宫": (r"子宫", r"宫颈", r"宫腔", r"宫内"),
    "卵巢": (r"(?:双|左|右)?侧?卵巢", r"(?:双|左|右)侧?附件(?:区)?"),
    "乳腺": (r"(?:双|两|左|右)?侧?乳腺", r"(?:双|两|左|右)乳(?:房)?"),
    "甲状腺": (r"甲状腺",),
}
ORGAN_ASSESSMENT_RE = re.compile(
    r"(?P<limited>"
    r"盆腔可见膀胱及肠管回声|其内可见导尿管球囊回声|显示可探及|"
    r"显示不清|显示欠清|探查不清|探查不满意|观察受限|检查受限|"
    r"未能?显示|无法显示|不能显示|(?:未能?|无法|不能)探及(?=\s*(?:[，,。；;、]|$))|"
    r"充盈欠佳|充盈不佳|欠充盈|尿少|无尿"
    r")"
    r"|(?P<evaluable>"
    r"大小|形态|轮廓|位置|厚度|长径|内径|体积|回声|结构|包膜|边界|"
    r"走行|血流|CDFI|探及|可见|未见|切面|实质|腺体|"
    r"壁(?:薄|厚|增厚|毛糙|连续|光滑)|光滑|毛糙|"
    r"充盈良好|充盈尚可|正常|异常|增大|增厚|囊肿|结节|结石|积液"
    r")"
)
DIAGNOSIS_ASSERTION_RE = re.compile(
    r"声像|未见|正常|异常|囊肿|结石|结节|钙化|扩张|增宽|增生|"
    r"肥大|增大|稍大|偏大|缩小|稍小|偏小|萎缩|(?:增|稍)厚|回声|"
    r"显示不清|观察受限|检查受限|充盈欠佳|切除|术后|妊娠|早孕|表现|改变|"
    r"病变|病灶|息肉|积液|肌瘤|结晶|[欠不]均匀|毛糙|[欠不]光滑|透声欠佳|光点增粗"
)
NAMED_ORGAN_CONCLUSIONS = {
    "肝": re.compile(r"脂肪肝|肝硬化|肝(?:脏|内)?血管瘤"),
    "肾": re.compile(r"融合肾|马蹄形?肾"),
    "子宫": re.compile(r"绝经(?:期|后)子宫|节育器(?:位置(?:正常|异常|偏低)|移位|下移)"),
}
DEPARTMENT_FINDING_HEADER_RE = re.compile(r"(?:^|[\r\n。；;|])\s*[（(]\d+[）)]\s*([^：:。；;\r\n]{1,18})[:：]")
DEPARTMENT_NORMAL_FINDINGS = {
    "肝": r"肝脏切面形态轮廓清晰，实质光点分布均匀，肝内管系走行清晰，门静脉不宽",
    "胆囊": r"胆囊大小形态正常，囊壁光整，囊腔内透声好，胆总管无扩张",
    "脾": r"脾不厚，其内未见(?:明显)?异常回声",
    "肾": r"[左右]肾切面形态轮廓清晰，大小正常，实质光点分布均匀，集合系光点群未见分离，内未见(?:明显)?异常回声",
    "膀胱": r"膀胱充盈，壁光滑，内透声好，未见明显占位性病变",
    "卵巢": r"双侧附件区未见(?:明显)?异常回声",
}
NECK_NODE_SIDE_RE = re.compile(
    r"颈部\s*(?P<side>[左右双两])侧\s*(?P<region>[IVXⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)\s*区"
    r"[^，,。；;：:]{0,35}?(?P<lesion>低回声光团)",
    re.IGNORECASE,
)
AXILLARY_BREAST_SIDE_RE = re.compile(
    r"(?P<side>[左右双两])侧腋窝[^，,。；;：:]{0,28}?(?P<lesion>类似乳腺组织区|乳腺样组织|副乳)"
)
THYROID_SIDE_SUBJECT = (
    r"甲状腺(?P<side>[左右双两])侧?叶(?:[上中下]{1,2}[极级])?"
    r"(?:[、及和与](?:甲状腺)?(?P<paired_side>[左右])侧?叶)?"
)
THYROID_FINDING_VERB = THYROID_SIDE_SUBJECT + r"[^，,。；;]{0,13}?(?P<verb>探及|可见|见)"
THYROID_DIAGNOSIS_SIDE = THYROID_SIDE_SUBJECT + r"[^，,。；;]{0,10}?"
BREAST_FINDING_SIDE = (
    r"(?P<side>[左右双两])侧(?:乳腺|腺体)[^，,。；;]{0,34}?(?P<verb>探及|可见|见)"
    r"[^，,。；;]{0,33}?"
)
BREAST_DIAGNOSIS_SIDE = r"(?P<side>[左右双两])侧乳腺[^，,。；;]{0,10}?"
DEPARTMENT_SIDE_CHECKS = (
    ("甲状腺", "囊实性结节",
     re.compile(THYROID_FINDING_VERB + r"(?:(?!(?:甲状腺)?[左右双两]侧?叶)[^。；;]){0,90}?(?P<lesion>囊实性(?:混合回声)?结节)"),
     re.compile(THYROID_DIAGNOSIS_SIDE + r"(?P<lesion>囊实性结节)")),
    ("甲状腺", "囊性结节",
     re.compile(THYROID_FINDING_VERB + r"(?:(?!囊实性|(?:甲状腺)?[左右双两]侧?叶)[^。；;]){0,90}?(?P<lesion>无回声(?!晕|为主))"),
     re.compile(THYROID_DIAGNOSIS_SIDE + r"(?P<lesion>囊性结节)")),
    ("乳腺", "低回声结节", re.compile(BREAST_FINDING_SIDE + r"(?P<lesion>低回声(?!晕))"),
     re.compile(BREAST_DIAGNOSIS_SIDE + r"(?P<lesion>实性结节)")),
    ("乳腺", "囊性结节", re.compile(BREAST_FINDING_SIDE + r"(?P<lesion>无回声(?!晕))"),
     re.compile(BREAST_DIAGNOSIS_SIDE + r"(?P<lesion>囊性结节)")),
    ("附件区", "无回声区",
     re.compile(r"(?P<side>[左右双两])侧附件区(?P<verb>探及|可见|见)[^，,。；;]{0,35}?(?P<lesion>无回声区)"),
     re.compile(r"(?P<side>[左右双两])侧附件区[^，,。；;]{0,8}?(?P<lesion>无回声区)")),
)
DEPARTMENT_POSITIVE_OMISSIONS = (
    ("子宫", "子宫壁低回声光团",
     re.compile(r"(?:子宫(?:前|后)?壁|肌壁间|[左右]?[前后]壁)(?:约)?(?P<verb>探及|可见|见)[^，,。；;]{0,45}?低回声(?:光团|结节)"),
     re.compile(r"(?:子宫|宫壁|肌壁)[^。；;]{0,30}?(?P<lesion>肌瘤|腺肌瘤|低回声(?:光团|结节)|占位)")),
    ("肝", "肝内无回声区",
     re.compile(r"肝内(?P<verb>探及|可见|见)[^，,。；;]{0,20}?无回声区"),
     re.compile(r"肝(?:脏|内)?[^。；;]{0,20}?(?P<lesion>囊肿|囊性(?:病灶|结构)|无回声区)")),
    ("心脏", "室间隔增厚",
     re.compile(r"室间隔(?:略|稍|轻度|明显)?增厚"),
     re.compile(r"室间隔(?:略|稍|轻度|明显)?增厚")),
)
DEPARTMENT_POSITIVE_NORMAL_CONFLICTS = (
    ("肝", "肝实质分布不均且回声增强",
     re.compile(r"肝(?:脏)?[^。；;]{0,22}?实质(?:光点)?分布[欠不]均匀[^。；;]{0,22}?回声增强")),
    ("胆囊", "胆囊内有附壁回声光斑",
     re.compile(r"胆囊[^。；;]{0,25}?囊内(?P<verb>探及|可见|见)[^。；;]{0,50}?光斑附着")),
)
ADVICE_ONLY_RE = re.compile(r"^(?:建议|请|必要时|结合|复查|随访|定期)")
UTERINE_RELATED_DIAGNOSIS_RE = re.compile(
    r"宫颈|宫腔|(?:子宫)?内膜|子宫体|子宫肌壁|子宫肌层"
)
CERVIX_NAMED_ABNORMAL_RE = re.compile(
    r"宫颈(?:多发)?(?:纳氏囊肿|囊肿|肥大|增大|回声不均)"
)
CERVIX_DETECTED_LESION_RE = re.compile(
    r"宫颈(?:(?!(?:子宫|卵巢|附件|阴道|膀胱|宫颈))[^。；;\r\n]){0,45}?"
    r"(?P<verb>探及|可见|见)"
    r"(?:(?!(?:子宫|卵巢|附件|阴道|膀胱|宫颈))[^。；;\r\n]){0,20}?"
    r"(?:无回声|低回声|高回声|混合回声|囊肿|结节|包块|肿块|占位)"
)
UTERUS_NORMAL_RE = re.compile(
    r"子宫(?!体)(?:(?!(?:宫颈|卵巢|附件|膀胱))[^。；;\r\n]){0,20}?"
    r"(?P<normal>未见(?:明显)?异常(?:声像|回声|改变)?|正常(?:声像)?)"
)
UTERUS_COMPOUND_NORMAL_RE = re.compile(
    r"子宫\s*[、及和与]\s*(?:(?:双|左|右)侧)?(?:卵巢|附件)"
    r"[^。；;\r\n]{0,12}(?P<normal>未见(?:明显)?异常(?:声像|回声|改变)?|正常(?:声像)?)"
)
CERVIX_EXCLUSION_RE = re.compile(
    r"(?:除宫颈[^，,。；;\r\n]{0,20}(?:之)?外|"
    r"[（(]宫颈(?:(?!(?:待|需|须|不能|不|疑似|可能|应|拟|考虑))[^）)。；;\r\n]){0,20}除外[）)])"
)
UTERUS_LOCAL_SUFFIX_RE = re.compile(
    r"(?:位置|大小|形态|血流|内膜|肌层|肌壁|宫腔|内部|回声|结构|包膜|边界|走行|厚度|长径|信号|区|灶|结节|占位)"
)
BIRADS_RE = re.compile(
    r"BI\s*[-‐‑‒–—―]?\s*RADS\s*(?:分级|分类)?\s*[:：]?\s*"
    r"(?:[0-3]|4(?:\s*[ABCabc])?|[5-6]|VI|IV(?:\s*[ABCabc])?|V|III|II|I)"
    r"(?![A-Za-z0-9.])(?:\s*(?:类|级)(?![A-Za-z0-9])|(?=\s*(?:[）)\]】，,。；;、]|$)))",
    re.IGNORECASE,
)
BREAST_DIAGNOSTIC_ASSERTION_RE = re.compile(
    r"未见(?:明显)?异常|正常|增生|腺病|囊肿|结节|肿块|包块|占位|"
    r"导管(?:扩张|增宽)|钙化|炎|癌|肿瘤|病变|异常声像|低回声|无回声|高回声|"
    r"结构紊乱|副乳|男性乳腺发育|纤维(?:腺)?瘤|乳头状瘤|脓肿|术后|假体"
)
BREAST_JOINT_SUBJECT_RE = re.compile(r"^\s*(?:(?:[、,/／]|及|和|与|以及|或)\s*)*$")
BREAST_ADVICE_FILLER_RE = re.compile(
    r"建议|请|必要时|必要|结合|随访|复查|定期|进一步|完善|"
    r"进行|检查|超声|彩超|自查|影像|钼靶|MRI|MR|门诊|专科|乳腺科|外科|"
    r"就诊|复诊|观察|酌情|择期|随诊|一次|即可|至|行"
)


class RuleEngine:
    def __init__(self, config: AppConfig):
        self.config = config

    def check(self, report: Report) -> list[Issue]:
        findings = split_clauses(report.findings, "FINDINGS") if report.findings else []
        diagnosis = split_clauses(report.diagnosis, "DIAGNOSIS") if report.diagnosis else []
        issues: list[Issue] = []
        issues.extend(self._missing(report))
        if report.findings:
            issues.extend(self._raw_format(report.findings, "FINDINGS"))
            issues.extend(self._format(findings, department_summary=report.department_summary))
            issues.extend(self._thresholds(findings))
            issues.extend(self._findings_consistency(findings))
        if report.diagnosis:
            issues.extend(self._raw_format(report.diagnosis, "DIAGNOSIS"))
            issues.extend(self._format(diagnosis, department_summary=report.department_summary))
            issues.extend(self._diagnosis_completeness(diagnosis, department_summary=report.department_summary))
        issues.extend(self._gender_organs(report, findings + diagnosis))
        if report.findings and report.diagnosis:
            issues.extend(self._special(report, findings, diagnosis))
            if report.department_summary:
                issues.extend(self._department_checks(findings, diagnosis))
        return self._dedupe(report, issues)

    def _issue(
        self, rule_id: str, message: str, *, section: str = "METADATA",
        clause: Clause | None = None, finding_evidence: str = "",
        diagnosis_evidence: str = "", organ: str = "", side: str = "",
        level: Level | None = None, clause_id: str = "",
    ) -> Issue:
        if clause:
            section = clause.section
            if section == "FINDINGS":
                finding_evidence = clause.text
            else:
                diagnosis_evidence = clause.text
        category = rule_id[0]
        return Issue(
            rule_id=rule_id, rule_name=RULE_NAMES.get(rule_id, rule_id), category=category,
            level=level or self.config.level(rule_id), message=message, section=section,
            finding_evidence=finding_evidence, diagnosis_evidence=diagnosis_evidence,
            clause_id=clause.id if clause else clause_id, organ=organ, side=side,
        )

    def _raw_format(self, text: str, section: str) -> Iterable[Issue]:
        prefix = "F" if section == "FINDINGS" else "D"
        if self.config.enabled("F005"):
            for match in REPEATED_PUNCTUATION_RE.finditer(text):
                clause = Clause(f"{prefix}_RAW_{match.start()}", match.group(0), section)
                yield self._issue(
                    "F005",
                    f"发现连续重复标点：{match.group(0)}",
                    clause=clause,
                )
        if self.config.enabled("F010"):
            for match in COMPLETED_SURGERY_GRAMMAR_RE.finditer(text):
                original = match.group("wrong")
                clause = Clause(f"{prefix}_RAW_{match.start()}", original, section)
                yield self._issue(
                    "F010",
                    f"“{original}”把完成状态和手术名称错误拼接；"
                    "建议按原意改为“已切除”或“切除术后”",
                    clause=clause,
                )
            for match in MODAL_NEGATION_GRAMMAR_RE.finditer(text):
                original = match.group("wrong")
                replacement = f"未见{match.group('state')}"
                clause = Clause(f"{prefix}_RAW_{match.start()}", original, section)
                yield self._issue(
                    "F010",
                    f"“{original}”同时使用观察情态词和否定词，语法冲突；"
                    f"建议按原意改为“{replacement}”或肯定式“可见{match.group('state')}”",
                    clause=clause,
                )
        if not self.config.enabled("F009"):
            return
        for match in CLOCK_ORDER_RE.finditer(text):
            original = match.group(0)
            replacement = f"{match.group(1)}点钟方向"
            clause = Clause(f"{prefix}_RAW_{match.start()}", original, section)
            yield self._issue(
                "F009",
                f"钟点方位词序错误：建议将“{original}”改为“{replacement}”",
                clause=clause,
            )
        for match in BLADDER_WALL_RE.finditer(text):
            original = match.group(0)
            replacement = f"膀胱壁{match.group(1)}"
            clause = Clause(f"{prefix}_RAW_{match.start()}", original, section)
            yield self._issue(
                "F009",
                f"膀胱描述缺少“壁”：建议将“{original}”改为“{replacement}”",
                clause=clause,
                organ="膀胱",
            )
        for match in THYROID_SIDE_ORDER_RE.finditer(text):
            original = match.group(0)
            replacement = f"甲状腺{match.group('side')}侧叶"
            clause = Clause(f"{prefix}_RAW_{match.start()}", original, section)
            yield self._issue(
                "F009",
                f"甲状腺侧叶词序错误：建议将“{original}”改为“{replacement}”",
                clause=clause,
                organ="甲状腺",
                side="LEFT" if match.group("side") == "左" else "RIGHT",
            )
        if section == "FINDINGS":
            for match in GALLBLADDER_PLURAL_SIZE_RE.finditer(text):
                if _is_negated_at(text, match.start("verb")):
                    continue
                if _is_uncertain_at(text, match.start("verb")):
                    continue
                before_size = match.group(0)[:match.start("size") - match.start()]
                if GALLBLADDER_EXPLICIT_SINGLE_RE.search(before_size):
                    continue
                clause = Clause(f"{prefix}_RAW_{match.start('size')}", match.group(0), section)
                yield self._issue(
                    "F009",
                    "胆囊内有多个病灶时，应以“较大约”描述代表性尺寸；建议将“大小约”改为“较大约”",
                    clause=clause,
                    organ="胆囊",
                )

    def _missing(self, report: Report) -> Iterable[Issue]:
        checks = [
            ("M001", report.supervisor_name, "指导医生为空或输入表缺少指导医生列"),
            ("M002", report.findings, "检查所见为空"),
            ("M003", report.diagnosis, "诊断印象为空"),
            ("M005", report.patient_name, "姓名为空"),
            ("M006", report.doctor_name, "检查医生为空"),
        ]
        for rule_id, value, message in checks:
            if self.config.enabled(rule_id) and not value:
                yield self._issue(rule_id, message)
        if self.config.enabled("M004") and normalize_gender(report.gender) == "未知":
            yield self._issue("M004", "性别为空或无法识别")

    def _format(self, clauses: list[Clause], *, department_summary: bool = False) -> Iterable[Issue]:
        f001 = self.config.rule("F001")
        exemptions = set(f001.get("exemptions", []))
        optional_fields = ()
        if department_summary:
            exemptions.update(f001.get("department_exemptions", []))
            optional_fields = tuple(self.config.rule("F003").get("department_optional_fields", []))
        for clause in clauses:
            text = clause.text
            malformed_matches = list(MALFORMED_NUMBER_RE.finditer(text))
            damaged_sizes = [
                *DAMAGED_COMPOSITE_RE.finditer(text),
                *DAMAGED_LENGTH_RE.finditer(text),
                *BARE_LENGTH_UNIT_RE.finditer(text),
            ]
            incomplete = list(INCOMPLETE_COMPOSITE_RE.finditer(text)) if department_summary else []
            if self.config.enabled("F004"):
                damaged_sizes.extend(incomplete)
            malformed_regions = [
                _numeric_fragment_region(text, match.start(), match.end())
                for match in malformed_matches
            ]
            malformed_regions.extend(match.span("value") for match in damaged_sizes)
            if self.config.enabled("F004"):
                for match in malformed_matches:
                    yield self._issue("F004", f"数值格式损坏：{match.group(0)}", clause=clause)
                for match in damaged_sizes:
                    value = match.group("value")
                    message = (
                        f"复合尺寸“{value}”缺少数值，请核对乘号两侧"
                        if match.re is INCOMPLETE_COMPOSITE_RE
                        else f"尺寸“{value}”的乘号或单位疑似有误，请核对“×”及 cm/mm"
                    )
                    yield self._issue(
                        "F004", message, clause=clause,
                    )
            if self.config.enabled("F002"):
                for match in F002_RE.finditer(text):
                    if any(_overlaps(match.span(1), region) for region in malformed_regions):
                        continue
                    yield self._issue("F002", f"复合尺寸缺少单位：{match.group(1)}", clause=clause)
            if self.config.enabled("F003"):
                measurements = extract_measurements(text)
                for match in UNIT_TOKEN_RE.finditer(text):
                    if any(
                        measurement.start <= match.start() and match.end() <= measurement.end
                        for measurement in measurements
                    ):
                        continue
                    if self.config.enabled("F004") and any(_overlaps(match.span(), size.span("value")) for size in incomplete):
                        continue
                    prefix = text[:match.start()].rstrip("约:： \t")
                    if clause.section == "FINDINGS" and optional_fields and prefix.endswith(optional_fields):
                        continue
                    yield self._issue("F003", f"单位 {match.group(1)} 前缺少数值", clause=clause)
            if self.config.enabled("F001"):
                for match in re.finditer(r"([\u4e00-\u9fff]{2,6})\1|见见", text):
                    if match.group(0) not in exemptions:
                        yield self._issue("F001", f"发现连续重复词语：{match.group(0)}", clause=clause)
            if self.config.enabled("F005"):
                if "�" in text or re.search(r"[□■]{2,}|[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
                    yield self._issue("F005", "发现明确乱码或非法控制字符", clause=clause)
                f005 = self.config.rule("F005")
                abbreviations = f005.get("abbreviations", [])
                suspect = re.search(r"([A-Za-z])\1{4,}", text)
                if suspect and suspect.group(0).upper() not in abbreviations:
                    yield self._issue("F005", f"发现疑似无意义字符：{suspect.group(0)}", clause=clause, level=Level.REVIEW)
                for anomaly in find_text_anomalies(
                    text,
                    suspicious_words=f005.get("suspicious_words", []),
                    allowed_abbreviations=abbreviations,
                ):
                    yield self._issue(
                        "F005",
                        f"发现疑似异常文本：{anomaly.fragment}（{anomaly.reason}）",
                        clause=clause,
                        level=Level.REVIEW,
                    )
                for cycle_match in FEMALE_CYCLE_TERM_RE.finditer(text):
                    subject, subject_end = _nearest_subject_before(
                        text,
                        cycle_match.start(),
                        ("前列腺", "精囊腺", "精囊", "睾丸", "附睾"),
                    )
                    if (
                        subject
                        and MALE_ORGAN_CONTEXT_RE.fullmatch(subject)
                        and cycle_match.start() - subject_end <= 80
                    ):
                        yield self._issue(
                            "F005",
                            f"“{cycle_match.group(0)}”与当前男性器官“{subject}”语境不相容，"
                            "疑似误粘贴或输入法串词，请人工复核原文",
                            clause=clause,
                            organ=subject,
                            level=Level.ERROR,
                        )
            if self.config.enabled("F008"):
                keywords = self.config.rule("F008").get("keywords", [])
                hit = next((word for word in keywords if word.lower() in text.lower()), "")
                if hit or re.search(r"_{3,}", text):
                    yield self._issue("F008", f"发现模板占位符：{hit or '连续下划线'}", clause=clause)
            if self.config.enabled("F009"):
                scope_terms = (
                    *self.config.data.get("organs", []),
                    *ADDITIONAL_SCOPE_TERMS,
                )
                for match in SIDE_LOBE_RE.finditer(text):
                    subject, subject_end = _nearest_subject_before(text, match.start(), scope_terms)
                    if subject not in KIDNEY_SUBJECTS or match.start() - subject_end > 40:
                        continue
                    wrong = match.group("wrong")
                    replacement = f"{match.group('side')}侧"
                    yield self._issue(
                        "F009",
                        f"肾脏没有“{wrong}”这一侧别结构，建议改为“{replacement}”",
                        clause=clause,
                        organ="肾",
                        side="LEFT" if match.group("side") == "左" else "RIGHT",
                    )
            if clause.section == "DIAGNOSIS" and self.config.enabled("F006"):
                rule = self.config.rule("F006")
                required = rule.get("required_word", "声像")
                exempt = any(word in text for word in rule.get("exemptions", []))
                if required not in text and not exempt:
                    yield self._issue("F006", f"诊断子句缺少“{required}”", clause=clause)

    def _thresholds(self, clauses: list[Clause]) -> Iterable[Issue]:
        for clause in clauses:
            for threshold in self.config.thresholds:
                if not threshold.get("enabled", True):
                    continue
                aliases = threshold.get("aliases", [threshold["field"]])
                positions = [(clause.text.find(alias), alias) for alias in aliases if alias in clause.text]
                if not positions:
                    continue
                field_pos, alias = min(positions, key=lambda pair: pair[0])
                tail_start = field_pos + len(alias)
                tail = self._measurement_tail(clause.text, tail_start)
                measurements = _valid_measurements(clause.text, tail, tail_start)
                accepted_units = set(threshold.get("accepted_units", ("cm", "mm")))
                measurement = next(
                    (
                        m for m in measurements
                        if m.unit in accepted_units and (len(m.values) == 1 or m.is_range)
                    ),
                    None,
                )
                if not measurement:
                    continue
                values = measurement.values_in(threshold["unit"])
                minimum, maximum = threshold.get("min"), threshold.get("max")
                rule_id = ""
                if maximum is not None and all(value > maximum for value in values):
                    rule_id = "T001" if minimum is None else "T003"
                elif minimum is not None and all(value < minimum for value in values):
                    rule_id = "T002" if maximum is None else "T003"
                if rule_id and self.config.enabled(rule_id):
                    bounds = _bounds_text(minimum, maximum, threshold["unit"])
                    yield self._issue(
                        rule_id,
                        f"{threshold['field']}测量值 {measurement.text} 不在参考范围 {bounds}",
                        clause=clause,
                        level=Level(threshold.get("level", self.config.level(rule_id).value)),
                    )

    def _gender_organs(self, report: Report, clauses: list[Clause]) -> Iterable[Issue]:
        if not self.config.enabled("L001"):
            return
        gender = normalize_gender(report.gender)
        if gender == "未知":
            return
        settings = self.config.data.get("gender_organs", {})
        forbidden = settings.get("male_forbidden" if gender == "男" else "female_forbidden", [])
        exemptions = settings.get("exemptions", [])
        for clause in clauses:
            if any(exemption in clause.text for exemption in exemptions):
                continue
            for organ in forbidden:
                if organ in clause.text:
                    yield self._issue(
                        "L001", f"{gender}性报告中出现器官“{organ}”，请结合实际情况复核",
                        clause=clause, organ=organ, side=normalize_side(clause.text),
                    )

    def _findings_consistency(self, findings: list[Clause]) -> Iterable[Issue]:
        scope_terms = (
            *self.config.data.get("organs", []),
            *ADDITIONAL_SCOPE_TERMS,
        )
        if self.config.enabled("S010"):
            for clause in findings:
                if "前列腺" not in clause.text:
                    continue
                uniform_matches = [
                    match
                    for match in PROSTATE_UNIFORM_RE.finditer(clause.text)
                    if _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "前列腺"
                    and not _is_lesion_attribute(clause.text, match.start())
                ]
                strong_matches = [
                    match
                    for match in PROSTATE_STRONG_ECHO_RE.finditer(clause.text)
                    if _nearest_subject_before(clause.text, match.start("verb"), scope_terms)[0] == "前列腺"
                    and _strong_echo_is_asserted(clause.text, match)
                ]
                if not uniform_matches or not strong_matches:
                    continue
                if PROSTATE_UNIFORM_EXCEPTION_RE.search(clause.text):
                    continue
                yield self._issue(
                    "S010",
                    "前列腺内探及强回声时，内部回声不应同时描述为均匀，建议复核为欠均匀",
                    clause=clause,
                    organ="前列腺",
                )

        if self.config.enabled("S011"):
            for clause in findings:
                if "前列腺" not in clause.text:
                    continue
                uneven = next(
                    (
                        match for match in PROSTATE_UNEVEN_RE.finditer(clause.text)
                        if _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "前列腺"
                        and not _is_negated_at(clause.text, match.start())
                        and not _is_uncertain_at(clause.text, match.start())
                    ),
                    None,
                )
                no_abnormal = next(
                    (
                        match for match in PROSTATE_NO_ABNORMAL_ECHO_RE.finditer(clause.text)
                        if _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "前列腺"
                    ),
                    None,
                )
                if not uneven or not no_abnormal:
                    continue
                yield self._issue(
                    "S011",
                    "前列腺内部回声欠均匀，却又写其内未见异常回声，前后描述矛盾",
                    clause=clause,
                    organ="前列腺",
                )

        if self.config.enabled("S018"):
            for clause in findings:
                if "甲状腺" not in clause.text:
                    continue
                uneven = next(
                    (
                        match for match in THYROID_UNEVEN_RE.finditer(clause.text)
                        if _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "甲状腺"
                        and not _is_lesion_attribute(clause.text, match.start())
                        and not _is_negated_at(clause.text, match.start())
                        and not _is_uncertain_at(clause.text, match.start())
                    ),
                    None,
                )
                no_abnormal = next(
                    (
                        match for match in THYROID_LOBE_NO_ABNORMAL_RE.finditer(clause.text)
                        if _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "甲状腺"
                    ),
                    None,
                )
                if not uneven or not no_abnormal:
                    continue
                side = no_abnormal.group("side")
                yield self._issue(
                    "S018",
                    f"甲状腺内部回声欠均匀，却又写{side}侧叶未见异常回声，前后描述矛盾",
                    clause=clause,
                    organ="甲状腺",
                    side="LEFT" if side == "左" else "RIGHT",
                )

    def _diagnosis_completeness(
        self, diagnosis: list[Clause], *, department_summary: bool = False
    ) -> Iterable[Issue]:
        if self.config.enabled("S012"):
            rule = self.config.rule("S012")
            organ_terms = rule.get("organ_terms", [
                "乳腺", "乳房", "左侧乳腺", "右侧乳腺", "双侧乳腺", "两侧乳腺",
                "左乳腺", "右乳腺", "双乳腺", "两乳腺", "左侧乳房", "右侧乳房", "双侧乳房", "两侧乳房",
                "左乳房", "右乳房", "双乳房", "两乳房", "左乳", "右乳", "双乳", "两乳",
            ])
            exemption_prefixes = tuple(rule.get("exemption_prefixes", []))
            for clause in diagnosis:
                units = _breast_diagnosis_units(clause.text, organ_terms)
                for index, unit in enumerate(units, 1):
                    if department_summary:
                        text = DIAGNOSIS_NUMBER_PREFIX_RE.sub("", unit)
                        axilla = AXILLARY_BREAST_SIDE_RE.match(text)
                        if axilla and not any(term in text[axilla.end():] for term in organ_terms):
                            continue
                    if _is_advice_only_breast_clause(unit, exemption_prefixes, organ_terms):
                        continue
                    normalized = unicodedata.normalize("NFKC", unit)
                    if BIRADS_RE.search(normalized):
                        continue
                    unit_clause = Clause(f"{clause.id}_B{index}", unit, clause.section)
                    yield self._issue(
                        "S012",
                        "该乳腺诊断缺少 BI-RADS 分级；每个独立乳腺诊断都应单独标注分级",
                        clause=unit_clause,
                        organ="乳腺",
                    )

        if self.config.enabled("S016"):
            positives: list[tuple[str, str, Clause]] = []
            normal_subjects: dict[str, Clause] = {}
            for clause in diagnosis:
                positives.extend(_positive_diagnosis_facts(clause))
                for subject in _normal_diagnosis_subjects(clause.text, department_summary=department_summary):
                    normal_subjects.setdefault(subject, clause)
            for subject, label, positive_clause in positives:
                normal_clause = normal_subjects.get(subject)
                if not normal_clause:
                    continue
                side = (
                    "LEFT" if subject.startswith("左")
                    else "RIGHT" if subject.startswith("右")
                    else ""
                )
                organ = _base_organ(subject)
                yield self._issue(
                    "S016",
                    f"诊断已写“{label}”这一阳性结论，却又将{subject}整体列为未见异常，"
                    "结论自相矛盾",
                    section="DIAGNOSIS",
                    diagnosis_evidence="；".join(dict.fromkeys((
                        positive_clause.text,
                        normal_clause.text,
                    ))),
                    clause_id=f"{positive_clause.id}+{normal_clause.id}",
                    organ=organ,
                    side=side,
                )

    def _department_checks(self, findings: list[Clause], diagnosis: list[Clause]) -> Iterable[Issue]:
        if self.config.enabled("L002"):
            for organ, lesion, finding_pattern, diagnosis_pattern in DEPARTMENT_SIDE_CHECKS:
                finding_sides = _side_evidence(findings, finding_pattern).get("", {})
                diagnosis_sides = _side_evidence(diagnosis, diagnosis_pattern).get("", {})
                if not finding_sides or not diagnosis_sides or finding_sides.keys() == diagnosis_sides.keys():
                    continue
                finding_clauses = tuple(dict.fromkeys(finding_sides.values()))
                diagnosis_clauses = tuple(dict.fromkeys(diagnosis_sides.values()))
                finding_scope = "双侧" if len(finding_sides) == 2 else f"{next(iter(finding_sides))}侧"
                diagnosis_scope = "双侧" if len(diagnosis_sides) == 2 else f"{next(iter(diagnosis_sides))}侧"
                yield self._issue(
                    "L002",
                    f"{organ}{lesion}在所见为{finding_scope}，小结为{diagnosis_scope}，请核对范围",
                    section="BOTH", organ=organ,
                    finding_evidence="；".join(clause.text for clause in finding_clauses),
                    diagnosis_evidence="；".join(clause.text for clause in diagnosis_clauses),
                    clause_id="+".join(clause.id for clause in finding_clauses + diagnosis_clauses),
                )

        if self.config.enabled("L003"):
            for organ, feature, finding_pattern in DEPARTMENT_POSITIVE_NORMAL_CONFLICTS:
                finding = next((clause for clause, _ in _asserted_matches(findings, finding_pattern)), None)
                conclusion = next(
                    (clause for clause in diagnosis if organ in _normal_diagnosis_subjects(clause.text, department_summary=True)),
                    None,
                )
                if finding and conclusion:
                    yield self._issue(
                        "L003", f"所见记录{feature}，小结却将{organ}列为未见异常，请核对",
                        section="BOTH", organ=organ,
                        finding_evidence=finding.text, diagnosis_evidence=conclusion.text,
                        clause_id=f"{finding.id}+{conclusion.id}",
                    )

        if self.config.enabled("S022"):
            for organ, feature, finding_pattern, diagnosis_pattern in DEPARTMENT_POSITIVE_OMISSIONS:
                finding = next(
                    (clause for clause, _ in _asserted_matches(findings, finding_pattern)
                     if organ != "子宫" or re.search(r"子宫|宫壁", clause.text)),
                    None,
                )
                if finding and next(_asserted_matches(diagnosis, diagnosis_pattern), None) is None:
                    yield self._issue(
                        "S022", f"所见记录了{feature}，科室小结未覆盖这项异常",
                        section="BOTH", organ=organ, finding_evidence=finding.text,
                        diagnosis_evidence="；".join(clause.text for clause in diagnosis),
                        clause_id=finding.id,
                    )

    def _special(self, report: Report, findings: list[Clause], diagnosis: list[Clause]) -> Iterable[Issue]:
        if self.config.enabled("L002"):
            neck_findings = _side_evidence(findings, NECK_NODE_SIDE_RE)
            neck_diagnosis = _side_evidence(diagnosis, NECK_NODE_SIDE_RE)
            for region in sorted(neck_findings.keys() & neck_diagnosis.keys()):
                finding_sides = neck_findings[region]
                diagnosis_sides = neck_diagnosis[region]
                if len(finding_sides) != 1 or len(diagnosis_sides) != 1 or finding_sides.keys() == diagnosis_sides.keys():
                    continue
                finding_side, finding_clause = next(iter(finding_sides.items()))
                diagnosis_side, diagnosis_clause = next(iter(diagnosis_sides.items()))
                yield self._issue(
                    "L002",
                    f"颈部 {region} 区低回声光团在所见写{finding_side}侧，诊断写{diagnosis_side}侧，请核对侧别",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{finding_clause.id}+{diagnosis_clause.id}",
                    organ="颈部",
                )

        if self.config.enabled("S001"):
            rule = self.config.rule("S001")
            aliases = rule.get("aliases", ["肝外胆管内径", "胆总管内径"])
            maximum = float(rule.get("max_cm", 0.8))
            covered = _diagnosis_has_subject_state(
                diagnosis,
                ("肝外胆管", "胆总管"),
                rule.get("diagnosis_terms", ["扩张", "增宽"]),
            )
            for clause in findings:
                result = self._measurement_for_aliases(clause, aliases)
                if not result:
                    continue
                alias, measurement = result
                if measurement.values_in("cm")[0] > maximum and not covered:
                    yield self._issue(
                        "S001",
                        f"{alias} {measurement.text} 超过 {maximum:g}cm，但诊断未描述扩张或增宽",
                        section="BOTH",
                        finding_evidence=clause.text,
                        clause_id=clause.id,
                        organ="肝外胆管",
                    )
        urine_phrases = ("膀胱尿少", "膀胱无尿", "膀胱充盈欠佳", "膀胱充盈不佳", "膀胱欠充盈")
        urine_clause = next((c for c in findings if any(p in c.text for p in urine_phrases)), None)
        bladder_normal = next((c for c in diagnosis if "膀胱" in c.text and re.search(r"未见(?:明显)?异常|正常", c.text)), None)
        if urine_clause and bladder_normal and self.config.enabled("S002"):
            yield self._issue(
                "S002", "所见提示膀胱尿少或充盈欠佳，但诊断写膀胱正常",
                section="BOTH", finding_evidence=urine_clause.text,
                diagnosis_evidence=bladder_normal.text, organ="膀胱",
            )
        if urine_clause and self.config.enabled("S003") and normalize_gender(report.gender) == "女":
            uterus_limited = re.search(r"子宫.*(?:显示不清|观察受限)", report.findings)
            adnexa_limited = re.search(r"(?:双侧附件|附件区|双侧卵巢).*(?:显示不清|观察受限)", report.findings)
            if not (uterus_limited and adnexa_limited):
                yield self._issue("S003", "膀胱尿少时缺少子宫及附件受限描述", clause=urine_clause)
        if urine_clause and self.config.enabled("S004") and normalize_gender(report.gender) == "男":
            if not re.search(r"前列腺.*(?:显示不清|观察受限)", report.findings):
                yield self._issue("S004", "膀胱尿少时缺少前列腺受限描述", clause=urine_clause)
        if self.config.enabled("S005"):
            organs = self.config.data.get("organs", [])
            for clause in findings + diagnosis:
                if "显示不清" not in clause.text or not re.search(r"未见(?:明显)?异常|正常", clause.text):
                    continue
                conflicts = _s005_conflicting_organs(clause.text, organs)
                if conflicts:
                    organ = conflicts[0]
                    yield self._issue(
                        "S005", f"同一器官“{organ}”既显示不清又写正常或未见异常",
                        clause=clause, organ=organ,
                    )
        if self.config.enabled("S006"):
            cervical = _first_cervix_positive(findings)
            uterus_normal = _first_uterus_normal(diagnosis)
            if cervical and uterus_normal:
                yield self._issue(
                    "S006", "所见存在宫颈阳性表现，但诊断写子宫未见异常或正常",
                    section="BOTH", finding_evidence=cervical.text,
                    diagnosis_evidence=uterus_normal.text,
                    clause_id=f"{cervical.id}+{uterus_normal.id}",
                    organ="宫颈",
                )

        if self.config.enabled("S007"):
            rule = self.config.rule("S007")
            maximum = float(rule.get("max_cm", 12.0))
            diagnosis_terms = rule.get("diagnosis_terms", ["脾大"])
            covered = _first_clause_with_affirmed_term(diagnosis, diagnosis_terms)
            for clause in findings:
                if "脾" not in clause.text:
                    continue
                result = self._measurement_for_aliases(
                    clause,
                    rule.get("aliases", ["脾脏长径", "脾长径", "脾长", "长径"]),
                    bare_long_axis_for="脾",
                )
                if not result:
                    continue
                _, measurement = result
                if measurement.values_in("cm")[0] > maximum and not covered:
                    yield self._issue(
                        "S007",
                        f"脾脏长径 {measurement.text} 超过 {maximum:g}cm，诊断未说明脾大",
                        section="BOTH",
                        finding_evidence=clause.text,
                        clause_id=clause.id,
                        organ="脾",
                    )

        if self.config.enabled("S008"):
            rule = self.config.rule("S008")
            diagnosis_clause = _first_clause_with_asserted_term(
                diagnosis,
                rule.get("diagnosis_terms", ["脂肪肝"]),
            )
            support_clause = next(
                (clause for clause in findings if FATTY_LIVER_SUPPORT_RE.search(clause.text)),
                None,
            )
            normal_clause = next(
                (clause for clause in findings if FATTY_LIVER_NORMAL_RE.search(clause.text)),
                None,
            )
            limited = any(LIVER_LIMITED_RE.search(clause.text) for clause in findings)
            if diagnosis_clause and normal_clause and not support_clause and not limited:
                clause_ids = [normal_clause.id, diagnosis_clause.id]
                yield self._issue(
                    "S008",
                    "诊断含脂肪肝，但所见明确描述肝实质回声均匀或未见异常，缺少脂肪肝图像依据",
                    section="BOTH",
                    finding_evidence=normal_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id="+".join(clause_ids),
                    organ="肝",
                )

        if self.config.enabled("S009"):
            positive: list[tuple[int, str, Clause]] = []
            for index, clause in enumerate(findings):
                if any(term in clause.text for term in OVARY_PHYSIOLOGIC_TERMS):
                    continue
                for match in OVARY_POSITIVE_RE.finditer(clause.text):
                    if _is_negated_at(clause.text, match.start("verb")):
                        continue
                    positive.append((index, match.group("side"), clause))
            positive_sides = {side for _, side, _ in positive}
            if len(positive_sides) == 1:
                positive_index, positive_side, positive_clause = positive[0]
                normal_side = "右" if positive_side == "左" else "左"
                opposite_normal_re = re.compile(
                    rf"{normal_side}侧?卵巢[^。；;\r\n]{{0,20}}"
                    rf"(?:内部结构|内)[^。；;\r\n]{{0,10}}未见(?:明显)?异常"
                )
                normal_entry = next(
                    (
                        (index, clause)
                        for index, clause in enumerate(findings)
                        if index > positive_index
                        and BILATERAL_OVARY_NORMAL_RE.search(clause.text)
                        and opposite_normal_re.search(clause.text)
                    ),
                    None,
                )
                if normal_entry:
                    _, normal_clause = normal_entry
                    yield self._issue(
                        "S009",
                        f"{positive_side}侧卵巢已有阳性所见，后文不应再写“双侧卵巢大小、形态正常”；建议仅描述{normal_side}侧卵巢",
                        section="FINDINGS",
                        finding_evidence="；".join((positive_clause.text, normal_clause.text)),
                        clause_id=f"{positive_clause.id}+{normal_clause.id}",
                        organ="卵巢",
                        side="LEFT" if positive_side == "左" else "RIGHT",
                    )

        if self.config.enabled("S013"):
            normal_ovaries: list[tuple[str, Clause]] = []
            positive_diagnoses: dict[str, Clause] = {}
            for clause in findings:
                for match in OVARY_SIDE_NORMAL_RE.finditer(clause.text):
                    normal_ovaries.append((match.group("side"), clause))
            for clause in diagnosis:
                for match in OVARY_DIAG_POSITIVE_RE.finditer(clause.text):
                    if _is_negated_at(clause.text, match.start("lesion")):
                        continue
                    if _is_uncertain_at(clause.text, match.start("lesion")):
                        continue
                    positive_diagnoses.setdefault(match.group("side"), clause)
            for normal_side, finding_clause in normal_ovaries:
                positive_side = "右" if normal_side == "左" else "左"
                positive_clause = positive_diagnoses.get(positive_side)
                if not positive_clause:
                    continue
                if _diagnosis_covers_ovary_side(diagnosis, normal_side):
                    continue
                yield self._issue(
                    "S013",
                    f"所见明确描述{normal_side}侧卵巢正常，诊断已报告{positive_side}侧卵巢病变，"
                    f"却遗漏{normal_side}侧卵巢或附件区结论",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=positive_clause.text,
                    clause_id=f"{finding_clause.id}+{positive_clause.id}",
                    organ="卵巢",
                    side="LEFT" if normal_side == "左" else "RIGHT",
                )

        if self.config.enabled("S014"):
            finding_entry = next(
                (
                    (clause, match)
                    for clause in findings
                    for match in LIVER_NEGATED_MULTIPLE_CYST_RE.finditer(clause.text)
                ),
                None,
            )
            diagnosis_entry = next(
                (
                    (clause, match)
                    for clause in diagnosis
                    for match in LIVER_MULTIPLE_CYST_DIAG_RE.finditer(clause.text)
                    if not _is_negated_at(clause.text, match.start())
                    and not _is_uncertain_at(clause.text, match.start())
                ),
                None,
            )
            if finding_entry and diagnosis_entry:
                finding_clause, _ = finding_entry
                diagnosis_clause, _ = diagnosis_entry
                yield self._issue(
                    "S014",
                    "所见写“肝内未探及多个无回声”，但诊断写肝多发囊肿；"
                    "若诊断正确，所见中的“未”应删除",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{finding_clause.id}+{diagnosis_clause.id}",
                    organ="肝",
                )

        if self.config.enabled("S015"):
            normal_clause = next(
                (
                    clause for clause in findings
                    if "前列腺" in clause.text
                    and PROSTATE_UNIFORM_RE.search(clause.text)
                    and PROSTATE_RATIO_NORMAL_RE.search(clause.text)
                    and PROSTATE_NO_ABNORMAL_ECHO_RE.search(clause.text)
                ),
                None,
            )
            support_clause = next(
                (
                    clause
                    for clause in findings
                    for match in PROSTATE_CALCIFICATION_SUPPORT_RE.finditer(clause.text)
                    if not _is_negated_at(clause.text, match.start("verb"))
                    and not _is_uncertain_at(clause.text, match.start("verb"))
                ),
                None,
            )
            diagnosis_clause = next(
                (
                    clause
                    for clause in diagnosis
                    for match in PROSTATE_CALCIFICATION_DIAG_RE.finditer(clause.text)
                    if not _is_negated_at(clause.text, match.start("lesion"))
                    and not _is_uncertain_at(clause.text, match.start("lesion"))
                ),
                None,
            )
            if normal_clause and diagnosis_clause and not support_clause:
                yield self._issue(
                    "S015",
                    "所见明确写前列腺内部回声均匀、比例正常且其内未见异常回声，"
                    "但诊断写前列腺钙化，缺少对应所见依据",
                    section="BOTH",
                    finding_evidence=normal_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{normal_clause.id}+{diagnosis_clause.id}",
                    organ="前列腺",
                )

        if self.config.enabled("S017"):
            finding_quantities: dict[str, tuple[str, Clause]] = {}
            diagnosis_quantities: dict[str, tuple[str, Clause]] = {}
            for clause in findings:
                for match in THYROID_CYST_FINDING_RE.finditer(clause.text):
                    if _is_negated_at(clause.text, match.start("verb")):
                        continue
                    if _is_uncertain_at(clause.text, match.start("verb")):
                        continue
                    finding_quantities.setdefault(
                        match.group("side"),
                        (_quantity_kind(match.group("quantity")), clause),
                    )
            for clause in diagnosis:
                for match in THYROID_CYST_DIAG_RE.finditer(clause.text):
                    if _is_negated_at(clause.text, match.start("quantity")):
                        continue
                    if _is_uncertain_at(clause.text, match.start("quantity")):
                        continue
                    diagnosis_quantities.setdefault(
                        match.group("side"),
                        (_quantity_kind(match.group("quantity")), clause),
                    )
            for side in sorted(set(finding_quantities) & set(diagnosis_quantities)):
                finding_quantity, finding_clause = finding_quantities[side]
                diagnosis_quantity, diagnosis_clause = diagnosis_quantities[side]
                if finding_quantity == diagnosis_quantity:
                    continue
                yield self._issue(
                    "S017",
                    f"甲状腺{side}侧叶囊性病灶在所见中为"
                    f"{'单发' if finding_quantity == 'SINGLE' else '多发'}，"
                    f"诊断却写为{'单发' if diagnosis_quantity == 'SINGLE' else '多发'}，"
                    "请复核左右侧叶或数量是否写反",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{finding_clause.id}+{diagnosis_clause.id}",
                    organ="甲状腺",
                    side="LEFT" if side == "左" else "RIGHT",
                )

        if self.config.enabled("S019"):
            scope_terms = (
                *self.config.data.get("organs", []),
                *ADDITIONAL_SCOPE_TERMS,
            )
            uneven_finding = next(
                (
                    clause
                    for clause in findings
                    for match in THYROID_UNEVEN_RE.finditer(clause.text)
                    if "甲状腺" in clause.text
                    and _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "甲状腺"
                    and not _is_lesion_attribute(clause.text, match.start())
                    and not _is_negated_at(clause.text, match.start())
                    and not _is_uncertain_at(clause.text, match.start())
                ),
                None,
            )
            uniform_clause = next(
                (
                    clause
                    for clause in findings
                    for match in THYROID_UNIFORM_RE.finditer(clause.text)
                    if "甲状腺" in clause.text
                    and _nearest_subject_before(clause.text, match.start(), scope_terms)[0] == "甲状腺"
                    and not _is_lesion_attribute(clause.text, match.start())
                    and not _is_negated_at(clause.text, match.start())
                ),
                None,
            )
            uneven_diagnosis = next(
                (
                    clause
                    for clause in diagnosis
                    for outer in THYROID_UNEVEN_DIAG_RE.finditer(clause.text)
                    for match in THYROID_UNEVEN_RE.finditer(
                        clause.text,
                        outer.start(),
                        outer.end(),
                    )
                    if not _is_negated_at(clause.text, match.start())
                    and not _is_uncertain_at(clause.text, match.start())
                ),
                None,
            )
            if uniform_clause and uneven_diagnosis and not uneven_finding:
                yield self._issue(
                    "S019",
                    "所见明确写甲状腺内部回声均匀，诊断却写甲状腺回声不均，前后矛盾",
                    section="BOTH",
                    finding_evidence=uniform_clause.text,
                    diagnosis_evidence=uneven_diagnosis.text,
                    clause_id=f"{uniform_clause.id}+{uneven_diagnosis.id}",
                    organ="甲状腺",
                )

        settings = self.config.rule("S020")
        if self.config.enabled("S020") and (
            not report.department_summary or settings.get("department_require_all_organs", True)
        ):
            configured = settings.get(
                "required_organs",
                list(REQUIRED_CONCLUSION_ALIASES),
            )
            gender = normalize_gender(report.gender)
            applicable = set(configured)
            if gender != "男":
                applicable.discard("前列腺")
            if gender != "女":
                applicable.discard("子宫")
                applicable.discard("卵巢")
            examined = _examined_required_organs(findings, applicable)
            covered = _diagnosed_required_organs(diagnosis, applicable)
            missing = examined.keys() - covered.keys()
            normal_level = settings.get("department_normal_level")
            normal_organs = set()
            if missing and covered and report.department_summary and normal_level is not None:
                normal_organs = _department_normal_organs(report.findings, missing)
            for organ in sorted(missing):
                finding_clause = examined[organ]
                accessory_clause = next(
                    (clause for clause in diagnosis if organ == "脾" and "副脾" in clause.text),
                    None,
                )
                message = f"所见已检查{organ}，但诊断缺少{organ}结论"
                level = Level(normal_level) if organ in normal_organs else None
                if level is not None and level != Level.ERROR:
                    message = f"所见中{organ}使用正常描述模板，科室小结未单列该项，请按书写要求复核"
                if accessory_clause:
                    message += "；副脾是独立结构，不能代替脾脏结论"
                yield self._issue(
                    "S020",
                    message,
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=accessory_clause.text if accessory_clause else "",
                    clause_id="+".join(
                        entry for entry in (
                            finding_clause.id,
                            accessory_clause.id if accessory_clause else "",
                        )
                        if entry
                    ),
                    organ=organ,
                    level=level,
                )

        if self.config.enabled("S021"):
            normal_clause = next(
                (
                    clause for clause in findings
                    if "前列腺" in clause.text
                    and PROSTATE_UNIFORM_RE.search(clause.text)
                    and PROSTATE_RATIO_NORMAL_RE.search(clause.text)
                    and PROSTATE_NO_ABNORMAL_ECHO_RE.search(clause.text)
                ),
                None,
            )
            enlargement_support = any(
                PROSTATE_ENLARGEMENT_SUPPORT_RE.search(clause.text)
                for clause in findings
            )
            diagnosis_clause = next(
                (
                    clause
                    for clause in diagnosis
                    for match in PROSTATE_GRADE_ONE_HYPERPLASIA_RE.finditer(clause.text)
                    if not _is_negated_at(
                        clause.text,
                        match.start() + match.group(0).rfind("增生"),
                    )
                    and not _is_uncertain_at(
                        clause.text,
                        match.start() + match.group(0).rfind("增生"),
                    )
                ),
                None,
            )
            if normal_clause and diagnosis_clause and not enlargement_support:
                yield self._issue(
                    "S021",
                    "所见明确写前列腺内部回声均匀、内外腺比例正常且其内未见异常，"
                    "但诊断写 I° 增生，前后矛盾",
                    section="BOTH",
                    finding_evidence=normal_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{normal_clause.id}+{diagnosis_clause.id}",
                    organ="前列腺",
                )

        if self.config.enabled("S022"):
            finding_clause = _first_breast_duct_dilation(findings)
            diagnosis_clause = _first_breast_duct_dilation(diagnosis)
            if finding_clause and not diagnosis_clause:
                yield self._issue(
                    "S022",
                    "所见明确记录乳腺导管扩张/增宽，但诊断没有覆盖该阳性事实；"
                    "“未见占位”只是否定占位，不能代替导管扩张结论",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence="；".join(clause.text for clause in diagnosis),
                    clause_id=finding_clause.id,
                    organ="乳腺",
                )
            axillary_findings = _side_evidence(findings, AXILLARY_BREAST_SIDE_RE).get("", {})
            axillary_diagnosis = _side_evidence(diagnosis, AXILLARY_BREAST_SIDE_RE).get("", {})
            if len(axillary_findings) == 2 and len(axillary_diagnosis) == 1:
                missing_side = next(iter(axillary_findings.keys() - axillary_diagnosis.keys()))
                finding = axillary_findings[missing_side]
                conclusion = next(iter(axillary_diagnosis.values()))
                yield self._issue(
                    "S022",
                    f"所见双侧腋窝均记录类似乳腺组织，诊断遗漏{missing_side}侧腋窝结论",
                    section="BOTH",
                    finding_evidence=finding.text,
                    diagnosis_evidence=conclusion.text,
                    clause_id=f"{finding.id}+{conclusion.id}",
                    organ="腋窝",
                    side=normalize_side(missing_side),
                )

        if self.config.enabled("S023"):
            finding_clause = next(
                (
                    clause
                    for clause in findings
                    if BREAST_MULTIPLE_CYSTIC_FINDING_RE.search(clause.text)
                ),
                None,
            )
            diagnosis_clause = next(
                (
                    clause
                    for clause in diagnosis
                    if BREAST_CYSTIC_DIAG_RE.search(clause.text)
                ),
                None,
            )
            if (
                finding_clause
                and diagnosis_clause
                and not MULTIPLE_TERM_RE.search(diagnosis_clause.text)
            ):
                yield self._issue(
                    "S023",
                    "所见明确为多个/多发乳腺囊性病灶，诊断已覆盖病灶类型，"
                    "但遗漏了“多发”数量属性",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{finding_clause.id}+{diagnosis_clause.id}",
                    organ="乳腺",
                )

        if self.config.enabled("S024"):
            resected: list[tuple[str, Clause]] = [
                fact
                for clause in findings
                for fact in _resected_organ_facts(clause)
            ]
            normal_subjects: dict[str, Clause] = {}
            for clause in diagnosis:
                for subject in _normal_diagnosis_subjects(clause.text):
                    normal_subjects.setdefault(subject, clause)
            for subject, finding_clause in resected:
                diagnosis_clause = normal_subjects.get(subject)
                if not diagnosis_clause:
                    continue
                side = (
                    "LEFT" if subject.startswith("左")
                    else "RIGHT" if subject.startswith("右")
                    else ""
                )
                organ = _base_organ(subject)
                yield self._issue(
                    "S024",
                    f"所见表明{subject}已经切除、摘除或缺如，诊断却将其写为未见异常，"
                    "器官存在状态矛盾；应按实际情况描述术后状态",
                    section="BOTH",
                    finding_evidence=finding_clause.text,
                    diagnosis_evidence=diagnosis_clause.text,
                    clause_id=f"{finding_clause.id}+{diagnosis_clause.id}",
                    organ=organ,
                    side=side,
                )

    def _measurement_for_aliases(
        self,
        clause: Clause,
        aliases: Iterable[str],
        *,
        bare_long_axis_for: str = "",
    ) -> tuple[str, Measurement] | None:
        candidates = sorted(
            (
                (match.start(), -len(alias), alias)
                for alias in aliases
                if isinstance(alias, str) and alias
                for match in re.finditer(re.escape(alias), clause.text)
            ),
            key=lambda item: (item[0], item[1]),
        )
        for position, _, alias in candidates:
            if alias == "长径" and bare_long_axis_for:
                nearest = _nearest_organ_before(
                    clause.text,
                    position,
                    self.config.data.get("organs", []),
                )
                if nearest != bare_long_axis_for:
                    continue
            tail_start = position + len(alias)
            tail = self._measurement_tail(clause.text, tail_start)
            if bare_long_axis_for:
                tail = re.split(r"[，,。；;\r\n]", tail, maxsplit=1)[0]
            measurement = next(
                (
                    item
                    for item in _valid_measurements(clause.text, tail, tail_start)
                    if len(item.values) == 1
                ),
                None,
            )
            if measurement:
                return alias, measurement
        return None

    def _measurement_tail(self, text: str, start: int) -> str:
        """Stop a field lookup before a later organ or configured field can lend its value."""
        tail = text[start:]
        tokens = {
            str(organ)
            for organ in self.config.data.get("organs", [])
            if isinstance(organ, str) and organ
        }
        tokens.update(
            str(alias)
            for threshold in self.config.thresholds
            for alias in threshold.get("aliases", [threshold.get("field", "")])
            if isinstance(alias, str) and alias
        )
        if not tokens:
            return tail
        token_pattern = "|".join(re.escape(token) for token in sorted(tokens, key=len, reverse=True))
        next_subject = re.search(rf"[，,、]\s*(?:{token_pattern})", tail)
        return tail[:next_subject.start()] if next_subject else tail

    @staticmethod
    def _dedupe(report: Report, issues: list[Issue]) -> list[Issue]:
        seen: set[tuple[object, ...]] = set()
        result: list[Issue] = []
        for issue in issues:
            key = issue.dedupe_key(report.report_id)
            if key not in seen:
                seen.add(key)
                result.append(issue)
        order = {Level.ERROR: 0, Level.WARNING: 1, Level.REVIEW: 2}
        return sorted(result, key=lambda i: (order[i.level], i.rule_id, i.clause_id))


def _quantity_kind(text: str) -> str:
    return "MULTIPLE" if text in {"多个", "多发", "数个"} else "SINGLE"


def _asserted_matches(
    clauses: Iterable[Clause], pattern: re.Pattern[str]
) -> Iterable[tuple[Clause, re.Match[str]]]:
    anchor = "verb" if "verb" in pattern.groupindex else "lesion" if "lesion" in pattern.groupindex else 0
    for clause in clauses:
        text = DIAGNOSIS_NUMBER_PREFIX_RE.sub("", clause.text)
        if ADVICE_ONLY_RE.match(text):
            continue
        for match in pattern.finditer(text):
            if not _is_negated_at(text, match.start(anchor)):
                yield clause, match


def _side_evidence(clauses: Iterable[Clause], pattern: re.Pattern[str]) -> dict[str, dict[str, Clause]]:
    by_region: dict[str, dict[str, Clause]] = {}
    for clause, match in _asserted_matches(clauses, pattern):
        region = unicodedata.normalize("NFKC", match.groupdict().get("region", "")).upper()
        paired_side = match.groupdict().get("paired_side") or ""
        sides = "左右" if match["side"] in "双两" else match["side"] + paired_side
        evidence = by_region.setdefault(region, {})
        for side in sides:
            evidence.setdefault(side, clause)
    return by_region


def _normal_diagnosis_subjects(text: str, *, department_summary: bool = False) -> set[str]:
    """Return subjects covered by an explicit whole-organ normal conclusion."""
    text = DIAGNOSIS_NUMBER_PREFIX_RE.sub("", text)
    subjects: set[str] = set()
    for match in NORMAL_DIAGNOSIS_RE.finditer(text):
        if department_summary and text[match.end():].lstrip().startswith(("区", "灶", "团", "斑", "占位", "结节", "肿块")):
            continue
        prefix = text[:match.start()].strip(" \t，,、；;。:：()（）")
        if not prefix:
            continue
        candidates = [prefix]
        boundary = max(prefix.rfind(mark) for mark in "；;。")
        if boundary >= 0:
            candidates.append(prefix[boundary + 1:].strip())
        comma_boundary = max(prefix.rfind(mark) for mark in "，,")
        if comma_boundary >= 0:
            candidates.append(prefix[comma_boundary + 1:].strip())
        for candidate in candidates:
            candidate = re.sub(r"^(?:余|其余)\s*", "", candidate)
            if department_summary:
                candidate = candidate.removesuffix("声像图").rstrip()
                if candidate == "肝胆脾":
                    subjects.update(("肝", "胆囊", "脾"))
                    continue
            tokens = [
                token.strip(" \t()（）:：")
                for token in re.split(r"\s*(?:、|，|,|及|和|与)\s*", candidate)
                if token.strip(" \t()（）:：")
            ]
            if not tokens or any(token not in NORMAL_GROUP_ALIASES for token in tokens):
                continue
            for token in tokens:
                subjects.update(NORMAL_GROUP_ALIASES[token])
    return subjects


def _positive_diagnosis_facts(clause: Clause) -> list[tuple[str, str, Clause]]:
    """Extract high-confidence positive organ facts used only for hard conflicts."""
    facts: list[tuple[str, str, Clause]] = []
    for subject_match in DIAGNOSIS_POSITIVE_SUBJECT_RE.finditer(clause.text):
        body = subject_match.group("body")
        if subject_match.group("subject") in {"肝", "肝脏"} and body.startswith(
            ("外胆管", "内胆管")
        ):
            continue
        for term_match in DIAGNOSIS_POSITIVE_TERM_RE.finditer(body):
            absolute_start = subject_match.start("body") + term_match.start()
            if _is_negated_at(clause.text, absolute_start):
                continue
            if _is_uncertain_at(clause.text, absolute_start):
                continue
            subject = _canonical_diagnosis_subject(subject_match.group("subject"))
            if not subject:
                continue
            label = f"{subject_match.group('subject')}{term_match.group(0)}"
            facts.append((subject, label, clause))
            break
    return facts


def _resected_organ_facts(clause: Clause) -> list[tuple[str, Clause]]:
    """Return whole-organ absence facts; partial or lobe resections are excluded."""
    facts: list[tuple[str, Clause]] = []
    for match in RESECTED_ORGAN_RE.finditer(clause.text):
        if re.search(r"部分|局部|侧叶|左叶|右叶|峡部", match.group("between")):
            continue
        descriptor = match.group("subject") + match.group("between")
        subjects = {_canonical_diagnosis_subject(match.group("subject"))}
        if "子宫" in descriptor:
            subjects.add("子宫")
        if re.search(r"双侧?(?:卵巢|附件)", descriptor):
            subjects.add("双卵巢")
        if re.search(r"左侧?(?:卵巢|附件)", descriptor):
            subjects.add("左卵巢")
        if re.search(r"右侧?(?:卵巢|附件)", descriptor):
            subjects.add("右卵巢")
        for subject in subjects - {""}:
            if subject == "双肾":
                facts.extend((side, clause) for side in ("左肾", "右肾"))
            elif subject == "双卵巢":
                facts.extend((side, clause) for side in ("左卵巢", "右卵巢"))
            else:
                facts.append((subject, clause))
    return facts


def _canonical_diagnosis_subject(subject: str) -> str:
    aliases = {
        "肝脏": "肝", "肝": "肝",
        "胆囊": "胆囊", "胆": "胆囊",
        "胰腺": "胰", "胰": "胰",
        "脾脏": "脾", "脾": "脾",
        "肾脏": "肾", "双肾": "双肾", "两肾": "双肾",
        "左肾": "左肾", "右肾": "右肾",
        "膀胱": "膀胱", "前列腺": "前列腺", "子宫": "子宫",
        "左侧卵巢": "左卵巢", "左卵巢": "左卵巢",
        "右侧卵巢": "右卵巢", "右卵巢": "右卵巢",
        "双侧卵巢": "双卵巢", "双卵巢": "双卵巢",
        "左侧附件": "左卵巢", "左侧附件区": "左卵巢",
        "右侧附件": "右卵巢", "右侧附件区": "右卵巢",
        "双侧附件": "双卵巢", "双侧附件区": "双卵巢",
        "甲状腺": "甲状腺",
        "乳腺": "乳腺", "双侧乳腺": "乳腺",
        "左侧乳腺": "乳腺", "右侧乳腺": "乳腺",
    }
    return aliases.get(subject, "")


def _base_organ(subject: str) -> str:
    if subject.endswith("肾"):
        return "肾"
    if subject.endswith("卵巢"):
        return "卵巢"
    return subject


def _compiled_required_aliases(organ: str) -> tuple[re.Pattern[str], ...]:
    return tuple(
        re.compile(pattern)
        for pattern in REQUIRED_CONCLUSION_ALIASES.get(organ, ())
    )


def _is_primary_required_mention(organ: str, text: str, match: re.Match[str]) -> bool:
    prefix = text[max(0, match.start() - 3):match.start()]
    suffix = text[match.end():match.end() + 3]
    if organ == "肝" and (
        suffix.startswith(("内胆管", "外胆管", "门", "静脉", "动脉"))
        or prefix.endswith("血")
    ):
        return False
    if organ == "脾" and (
        suffix.startswith(("门", "静脉", "动脉", "曲"))
        or prefix.endswith(("副", "结肠"))
    ):
        return False
    if organ == "肾" and suffix.startswith(("上腺", "动脉", "静脉")):
        return False
    return True


def _examined_required_organs(
    clauses: Iterable[Clause],
    applicable: set[str],
) -> dict[str, Clause]:
    clause_list = list(clauses)
    absent_organs = {
        _base_organ(subject)
        for clause in clause_list
        for subject, _ in _resected_organ_facts(clause)
    }
    examined: dict[str, Clause] = {}
    for clause in clause_list:
        states = _required_organ_assessment_states(clause.text, applicable)
        for organ, organ_states in states.items():
            if organ in examined or organ in absent_organs:
                continue
            if organ != "子宫" and re.search(r"胎儿|胎盘|羊水|脐带", clause.text):
                continue
            if "evaluable" in organ_states:
                examined[organ] = clause
    return examined


def _required_organ_assessment_states(
    text: str,
    applicable: set[str],
) -> dict[str, set[str]]:
    """Bind limited/evaluable predicates to explicit or inherited organ subjects."""
    candidates = [
        (match.start(), match.end(), organ)
        for organ in applicable
        for pattern in _compiled_required_aliases(organ)
        for match in pattern.finditer(text)
        if _is_primary_required_mention(organ, text, match)
    ]
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))
    mentions: list[tuple[int, int, str]] = []
    for candidate in candidates:
        if any(
            _overlaps(candidate[:2], existing[:2])
            and candidate[2] == existing[2]
            for existing in mentions
        ):
            continue
        mentions.append(candidate)

    states: dict[str, set[str]] = {}
    inherited_subjects: set[str] = set()
    cursor = 0
    for predicate in ORGAN_ASSESSMENT_RE.finditer(text):
        explicit_subjects = {
            organ
            for start, end, organ in mentions
            if start >= cursor and end <= predicate.start()
        }
        subjects = explicit_subjects or inherited_subjects
        state = "limited" if predicate.group("limited") else "evaluable"
        for organ in subjects:
            states.setdefault(organ, set()).add(state)
        if explicit_subjects:
            inherited_subjects = explicit_subjects
        cursor = predicate.end()
    return states


def _diagnosed_required_organs(
    clauses: Iterable[Clause],
    applicable: set[str],
) -> dict[str, Clause]:
    covered: dict[str, Clause] = {}
    for clause in clauses:
        text = DIAGNOSIS_NUMBER_PREFIX_RE.sub("", clause.text.strip())
        if ADVICE_ONLY_RE.match(text):
            continue
        has_assertion = DIAGNOSIS_ASSERTION_RE.search(text) is not None
        for organ in applicable - covered.keys():
            named_conclusion = NAMED_ORGAN_CONCLUSIONS.get(organ)
            if named_conclusion is not None and named_conclusion.search(text):
                covered[organ] = clause
                continue
            if not has_assertion:
                continue
            if (organ == "子宫" and UTERINE_RELATED_DIAGNOSIS_RE.search(text)) or any(
                _is_primary_required_mention(organ, text, match)
                for pattern in _compiled_required_aliases(organ)
                for match in pattern.finditer(text)
            ):
                covered[organ] = clause
    return covered


def _department_normal_organs(text: str, missing: set[str]) -> set[str]:
    headers = list(DEPARTMENT_FINDING_HEADER_RE.finditer(text))
    if not headers or text[:headers[0].start()].strip():
        return set()
    blocks = []
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        label = re.sub(r"[（(][^）)]*[）)]", "", header.group(1)).strip()
        body = re.sub(r"\s+", "", text[header.end():end]).replace(",", "，").strip("。；;|")
        blocks.append((label, body))

    normal = set()
    for organ in missing & DEPARTMENT_NORMAL_FINDINGS.keys():
        aliases = _compiled_required_aliases(organ)
        bodies = [body for label, body in blocks if any(alias.fullmatch(label) for alias in aliases)]
        # 同一器官可能有左右两段，只在每一段都吻合模板时降低级别。
        if bodies and all(re.fullmatch(DEPARTMENT_NORMAL_FINDINGS[organ], body) for body in bodies):
            normal.add(organ)
    return normal


def _first_breast_duct_dilation(clauses: Iterable[Clause]) -> Clause | None:
    for clause in clauses:
        for match in BREAST_DUCT_DILATION_RE.finditer(clause.text):
            state_start = match.start("state")
            if _is_negated_at(clause.text, state_start):
                continue
            if _is_uncertain_at(clause.text, state_start):
                continue
            return clause
    return None


def _diagnosis_covers_ovary_side(diagnosis: Iterable[Clause], side: str) -> bool:
    canonical = f"{side}卵巢"
    bilateral_re = re.compile(r"(?:双侧卵巢|双卵巢|双侧附件(?:区)?)")
    limited_re = re.compile(
        rf"(?:{side}侧?卵巢|{side}侧?附件(?:区)?|"
        rf"双侧卵巢|双卵巢|双侧附件(?:区)?)"
        rf"[^。；;\r\n]{{0,20}}(?:显示不清|检查受限|观察受限|切除术后)"
    )
    for clause in diagnosis:
        if canonical in _normal_diagnosis_subjects(clause.text):
            return True
        if limited_re.search(clause.text):
            return True
        for match in OVARY_DIAG_POSITIVE_RE.finditer(clause.text):
            if match.group("side") != side:
                continue
            if _is_negated_at(clause.text, match.start("lesion")):
                continue
            if _is_uncertain_at(clause.text, match.start("lesion")):
                continue
            return True
        if bilateral_re.search(clause.text) and re.search(
            r"囊肿|结节|包块|肿块|占位|未见(?:明显)?异常|正常声像|显示不清|检查受限",
            clause.text,
        ):
            return True
    return False


def _first_primary_spleen_assessment(clauses: Iterable[Clause]) -> Clause | None:
    mention_re = re.compile(r"(?<!副)脾(?:脏)?")
    assessment_re = re.compile(
        r"厚度|长径|大小|形态|实质|回声|探及|可见|未见(?:明显)?异常"
    )
    next_subject_re = re.compile(
        r"[，,、]\s*(?:"
        r"肝(?:脏)?|胆(?:囊)?|胰(?:腺)?|脾(?:脏)?|"
        r"(?:左|右|双|两)?肾(?:脏)?|膀胱|子宫|宫颈|"
        r"(?:左|右|双)侧?(?:卵巢|附件)|前列腺|甲状腺|乳腺|乳房"
        r")"
    )
    for clause in clauses:
        for match in mention_re.finditer(clause.text):
            if clause.text[match.end():match.end() + 2].startswith(("门", "静脉", "动脉", "曲")):
                continue
            if clause.text[max(0, match.start() - 2):match.start()].endswith("结肠"):
                continue
            tail = clause.text[match.end():]
            boundary = next_subject_re.search(tail)
            scoped = tail[:boundary.start()] if boundary else tail
            if assessment_re.search(scoped):
                return clause
    return None


def _has_primary_spleen_mention(text: str) -> bool:
    for match in re.finditer(r"(?<!副)脾(?:脏)?", text):
        suffix = text[match.end():match.end() + 2]
        prefix = text[max(0, match.start() - 2):match.start()]
        if suffix.startswith(("门", "静脉", "动脉", "曲")):
            continue
        if prefix.endswith("结肠") and suffix.startswith("曲"):
            continue
        return True
    return False


def _bounds_text(minimum: float | None, maximum: float | None, unit: str) -> str:
    if minimum is not None and maximum is not None:
        return f"{minimum}～{maximum}{unit}"
    if minimum is not None:
        return f"≥{minimum}{unit}"
    return f"≤{maximum}{unit}"


def _numeric_fragment_region(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand a malformed number to its surrounding composite-size fragment."""
    allowed = set("0123456789.×xX ")
    while start > 0 and text[start - 1] in allowed:
        start -= 1
    while end < len(text) and text[end] in allowed:
        end += 1
    return start, end


def _valid_measurements(text: str, tail: str, tail_start: int) -> list[Measurement]:
    malformed_regions = [
        _numeric_fragment_region(text, match.start(), match.end())
        for match in MALFORMED_NUMBER_RE.finditer(text)
    ]
    malformed_regions.extend(match.span() for match in DAMAGED_LENGTH_RE.finditer(text))
    return [
        measurement
        for measurement in extract_measurements(tail)
        if not any(
            _overlaps(
                (tail_start + measurement.start, tail_start + measurement.end),
                region,
            )
            for region in malformed_regions
        )
    ]


def _overlaps(left: tuple[int, int], right: tuple[int, int]) -> bool:
    return left[0] < right[1] and left[1] > right[0]


def _s005_conflicting_organs(text: str, organs: list[str]) -> list[str]:
    """Bind S005 predicates to their nearest explicit or inherited subjects."""
    mentions = _organ_mentions(text, organs)
    states: dict[str, set[str]] = {"unclear": set(), "normal": set()}
    inherited_subjects: set[str] = set()
    cursor = 0

    for predicate in S005_PREDICATE_RE.finditer(text):
        explicit_subjects = {
            organ for start, end, organ in mentions
            if start >= cursor and end <= predicate.start()
        }
        subjects = explicit_subjects or inherited_subjects
        if predicate.group(0) == "显示不清":
            if not _is_partial_visibility(text, predicate.start()):
                states["unclear"].update(subjects)
        elif predicate.group(0) != "正常" or not _is_attribute_normal(text, predicate.start()):
            states["normal"].update(subjects)
        if explicit_subjects:
            inherited_subjects = explicit_subjects
        cursor = predicate.end()

    conflicts = states["unclear"] & states["normal"]
    first_position: dict[str, int] = {}
    for start, _, organ in mentions:
        first_position.setdefault(organ, start)
    return sorted(conflicts, key=lambda organ: (first_position.get(organ, len(text)), -len(organ), organ))


def _organ_mentions(text: str, organs: list[str]) -> list[tuple[int, int, str]]:
    candidates = [
        (match.start(), match.end(), organ)
        for organ in set(organs)
        if isinstance(organ, str) and organ
        for match in re.finditer(re.escape(organ), text)
    ]
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))
    selected: list[tuple[int, int, str]] = []
    for candidate in candidates:
        if any(_overlaps(candidate[:2], existing[:2]) for existing in selected):
            continue
        selected.append(candidate)
    return sorted(selected, key=lambda item: item[0])


def _is_partial_visibility(text: str, predicate_start: int) -> bool:
    boundary = max(
        (text.rfind(mark, 0, predicate_start) for mark in "，,。；;\r\n"),
        default=-1,
    )
    prefix = text[max(boundary + 1, predicate_start - 24):predicate_start]
    return bool(re.search(r"(?:部分|局部|可显示部分|受检部分)[^，,。；;\r\n]{0,16}$", prefix))


def _is_attribute_normal(text: str, predicate_start: int) -> bool:
    boundary = max(
        (text.rfind(mark, 0, predicate_start) for mark in "，,。；;\r\n"),
        default=-1,
    )
    prefix = text[max(boundary + 1, predicate_start - 20):predicate_start]
    return bool(re.search(
        r"(?:大小|形态|轮廓|位置|血流(?:信号)?|内径|厚度|长径|回声|结构|包膜|边界|走行)"
        r"(?:均|基本)?\s*$",
        prefix,
    ))


def _diagnosis_has_subject_state(
    clauses: Iterable[Clause],
    subjects: Iterable[str],
    state_terms: Iterable[str],
) -> bool:
    subject_pattern = "|".join(
        re.escape(subject)
        for subject in sorted(set(subjects), key=len, reverse=True)
        if isinstance(subject, str) and subject
    )
    state_pattern = "|".join(
        re.escape(term)
        for term in sorted(set(state_terms), key=len, reverse=True)
        if isinstance(term, str) and term
    )
    if not subject_pattern or not state_pattern:
        return False
    pattern = re.compile(
        rf"(?P<subject>{subject_pattern})[^，,。；;\r\n]{{0,16}}(?P<state>{state_pattern})"
    )
    return any(
        not _is_negated_at(clause.text, match.start("state"))
        for clause in clauses
        for match in pattern.finditer(clause.text)
    )


def _first_clause_with_affirmed_term(
    clauses: Iterable[Clause],
    terms: Iterable[str],
) -> Clause | None:
    for clause in clauses:
        for term in terms:
            if not isinstance(term, str) or not term:
                continue
            for match in re.finditer(re.escape(term), clause.text):
                if not _is_negated_at(clause.text, match.start()):
                    return clause
    return None


def _first_clause_with_asserted_term(
    clauses: Iterable[Clause],
    terms: Iterable[str],
) -> Clause | None:
    """Find a current affirmative conclusion, excluding history and uncertainty."""
    uncertain = re.compile(
        r"(?:疑似|拟诊|倾向|可能|不除外|不能排除|待排|待查|待除外|除外|考虑|排除|病史|既往|[？?])"
    )
    for clause in clauses:
        for term in terms:
            if not isinstance(term, str) or not term:
                continue
            for match in re.finditer(re.escape(term), clause.text):
                if _is_negated_at(clause.text, match.start()):
                    continue
                context = clause.text[max(0, match.start() - 10):match.end() + 6]
                if uncertain.search(context):
                    continue
                return clause
    return None


def _first_cervix_positive(clauses: Iterable[Clause]) -> Clause | None:
    for clause in clauses:
        named = CERVIX_NAMED_ABNORMAL_RE.search(clause.text)
        if named and not _is_negated_at(clause.text, named.start() + len("宫颈")):
            return clause
        for match in CERVIX_DETECTED_LESION_RE.finditer(clause.text):
            if not _is_negated_at(clause.text, match.start("verb")):
                return clause
    return None


def _first_uterus_normal(clauses: Iterable[Clause]) -> Clause | None:
    for clause in clauses:
        for pattern in (UTERUS_NORMAL_RE, UTERUS_COMPOUND_NORMAL_RE):
            for match in pattern.finditer(clause.text):
                if CERVIX_EXCLUSION_RE.search(clause.text):
                    continue
                if pattern is UTERUS_NORMAL_RE and not _is_whole_uterus_normal(clause.text, match):
                    continue
                normal = match.group("normal")
                if normal.startswith("正常") and _is_attribute_normal(clause.text, match.start("normal")):
                    continue
                return clause
    return None


def _is_negated_at(text: str, start: int) -> bool:
    prefix = text[max(0, start - 12):start]
    return bool(re.search(r"(?:未见(?:明显)?|未发现|未|无|不|否认)[^，,。；;\r\n]{0,4}$", prefix))


def _is_uncertain_at(text: str, start: int) -> bool:
    prefix = text[max(0, start - 16):start]
    return bool(re.search(
        r"(?:疑似|可能|不除外|不能排除|考虑|倾向|待排|待查|待除外)"
        r"[^，,。；;\r\n]{0,6}$",
        prefix,
    ))


def _strong_echo_is_asserted(text: str, match: re.Match[str]) -> bool:
    if _is_negated_at(text, match.start("verb")) or _is_uncertain_at(text, match.start("verb")):
        return False
    return not re.search(
        r"疑似|可能|不除外|不能排除|倾向|待排|待查|待除外",
        match.group(0),
    )


def _is_lesion_attribute(text: str, predicate_start: int) -> bool:
    boundary = max(
        (text.rfind(mark, 0, predicate_start) for mark in "，,。；;\r\n"),
        default=-1,
    )
    prefix = text[max(boundary + 1, predicate_start - 18):predicate_start]
    return bool(re.search(
        r"(?:结节|囊肿|病灶|肿块|肿物|包块|团块|回声斑|回声灶|囊性结构|实性结构)(?:的)?\s*$",
        prefix,
    ))


def _is_whole_uterus_normal(text: str, match: re.Match[str]) -> bool:
    if match.start() > 0 and text[max(0, match.start() - 2):match.start()].endswith(("余", "其余")):
        return False
    scope = text[match.start():match.start("normal")]
    tail = scope[len("子宫"):].strip(" ，,、")
    if tail not in {"", "整体", "总体", "声像", "超声"}:
        return False
    suffix = text[match.end("normal"):match.end("normal") + 8].lstrip()
    suffix = re.sub(r"^的\s*", "", suffix)
    return not UTERUS_LOCAL_SUFFIX_RE.match(suffix)


def _is_advice_only_breast_clause(
    text: str,
    prefixes: Iterable[str],
    organ_terms: Iterable[str],
) -> bool:
    valid_prefixes = tuple(prefix for prefix in prefixes if isinstance(prefix, str) and prefix)
    if not valid_prefixes or not any(prefix in text for prefix in valid_prefixes):
        return False
    if BREAST_DIAGNOSTIC_ASSERTION_RE.search(text):
        return False
    residual = BREAST_ADVICE_FILLER_RE.sub("", text)
    for organ in sorted(set(organ_terms), key=len, reverse=True):
        if isinstance(organ, str) and organ:
            residual = residual.replace(organ, "")
    residual = re.sub(r"(?:双侧|两侧|左侧|右侧)", "", residual)
    residual = re.sub(
        r"(?:每(?:周|月|年)|(?:每)?(?:(?:[0-9一二两三四五六七八九十]+(?:个)?(?:周|月|年))|半年))(?:后)?",
        "",
        residual,
    )
    residual = re.sub(r"[\s，,。；;、：:()（）\[\]【】]+", "", residual)
    return not residual


def _breast_diagnosis_units(text: str, organ_terms: Iterable[str]) -> list[str]:
    candidates = sorted(
        (
            (match.start(), match.end(), term)
            for term in set(organ_terms)
            if isinstance(term, str) and term
            for match in re.finditer(re.escape(term), text)
        ),
        key=lambda item: (item[0], -(item[1] - item[0]), item[2]),
    )
    mentions: list[tuple[int, int, str]] = []
    for candidate in candidates:
        if any(_overlaps(candidate[:2], selected[:2]) for selected in mentions):
            continue
        mentions.append(candidate)
    if not mentions:
        return []

    starts = [0]
    previous = mentions[0]
    for current in mentions[1:]:
        between = text[previous[1]:current[0]]
        if not BREAST_JOINT_SUBJECT_RE.fullmatch(between):
            separator = max(
                (text.rfind(mark, starts[-1], current[0]) for mark in "，,、"),
                default=-1,
            )
            starts.append(separator + 1 if separator >= starts[-1] else current[0])
        previous = current

    boundaries = [*starts, len(text)]
    return [
        text[start:end].strip(" ，,、")
        for start, end in zip(boundaries, boundaries[1:])
        if text[start:end].strip(" ，,、")
    ]


def _nearest_organ_before(text: str, position: int, organs: Iterable[str]) -> str:
    return _nearest_subject_before(text, position, organs)[0]


def _nearest_subject_before(
    text: str,
    position: int,
    subjects: Iterable[str],
) -> tuple[str, int]:
    mentions = [
        (match.start(), match.end(), organ)
        for organ in set(subjects)
        if isinstance(organ, str) and organ
        for match in re.finditer(re.escape(organ), text[:position])
    ]
    if not mentions:
        return "", -1
    mentions.sort(key=lambda item: (item[1], len(item[2])), reverse=True)
    return mentions[0][2], mentions[0][1]
