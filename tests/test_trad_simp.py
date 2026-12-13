"""Tests for trad_simp.convert_text (OpenCC t2s + guardrails).

The guardrails exist because character-level trad→simp cannot resolve two
morpheme splits on its own:

  * 乾 = gān "dry" → 干, but 乾 = qián (trigram) stays 乾.
  * 著 = aspect particle → 着, but 著 = zhù "notable/author" stays 著.

Regression guard: the converter used to be OpenCC ``tw2sp``, whose Taiwan
vocabulary layer corrupted mainland text (什么→什幺, 核心→内核, 位元婴→比特婴).
"""
import pytest

opencc = pytest.importorskip("opencc")

from trad_simp import convert_text


@pytest.mark.parametrize("src,expected", [
    # Plain traditional → simplified.
    ("崎嶇通道", "崎岖通道"),
    ("龍鬚掛麵", "龙须挂面"),
    ("崑崙城", "昆仑城"),
    ("錕鋙山", "锟铻山"),
    ("考核指標", "考核指标"),
    ("模擬各种动物", "模拟各种动物"),
])
def test_basic_conversion(src, expected):
    assert convert_text(src) == expected


@pytest.mark.parametrize("src", [
    # tw2sp regressions: mainland vocabulary must survive untouched.
    "什么", "怎么", "那么",
    "陆阳抬头",
    "核心弟子",
    "那位元婴老怪",   # 位元 must not be read as the computing term "bit"
    "智慧、灵根",
    "程序化",
    "水火不相容",
    "建立了问道宗",
    "物件上不使用钉子",
    "本月新增教徒",
    "宣告这间仓库",
])
def test_mainland_vocabulary_untouched(src):
    assert convert_text(src) == src


@pytest.mark.parametrize("src,expected", [
    # 乾 as gān "dry" → 干.
    ("乾净", "干净"),
    ("乾脆", "干脆"),
    ("一乾二净", "一干二净"),
    ("口乾舌燥", "口干舌燥"),
    ("乾燥", "干燥"),
    # 乾 as qián (trigram) stays 乾.
    ("大乾王朝", "大乾王朝"),
    ("大乾时期", "大乾时期"),
    ("乾坤袋", "乾坤袋"),
    # Proper nouns OpenCC's phrase dictionary does not cover. The masking runs
    # before OpenCC, so partially-converted mirrors (乾清宫, simplified 宫) and
    # fully traditional raws (乾清宮) both have to match.
    ("乾清宫里传来", "乾清宫里传来"),
    ("乾清宮裡傳來", "乾清宫里传来"),
    ("落到了下方的乾清園中", "落到了下方的乾清园中"),
    ("乾清郡到了", "乾清郡到了"),
    ("乾清門外", "乾清门外"),
    ("乾天古道。", "乾天古道。"),
    ("弘曆住在乾西二所", "弘历住在乾西二所"),
    ("搬出乾東五所", "搬出乾东五所"),
    ("回了乾西阿哥所", "回了乾西阿哥所"),
    ("康雍乾三朝", "康雍乾三朝"),
    ("雍乾之際", "雍乾之际"),
    ("康乾盛世", "康乾盛世"),
    ("乾隆爺", "乾隆爷"),
    ("太子李承乾帶著", "太子李承乾带着"),
    ("秉承乾淨", "秉承干净"),
    ("旋乾转坤的缘故", "旋乾转坤的缘故"),
    ("旋乾轉坤之力", "旋乾转坤之力"),
    ("進士朱乾亨朱家", "进士朱乾亨朱家"),
    ("徐乾学等被控", "徐乾学等被控"),
    ("徐乾學等被控", "徐乾学等被控"),
    # …without breaking the gān words that share the character.
    ("乾股", "干股"),
    ("软豆乾", "软豆干"),
    ("一乾二净", "一干二净"),
    ("乾爹", "干爹"),
])
def test_qian_vs_gan(src, expected):
    assert convert_text(src) == expected


@pytest.mark.parametrize("src,expected", [
    # OpenCC resolves these reading-dependent characters correctly on its own;
    # the cases are pinned so a future config change cannot regress them.
    ("徵发徭役", "征发徭役"),          # 徵 zhēng "levy" → 征
    ("宫商角徵羽", "宫商角徵羽"),      # 徵 zhǐ, the pentatonic note, stays 徵
    ("藉此机会", "借此机会"),          # 藉 jiè → 借
    ("声名狼藉", "声名狼藉"),          # 藉 jí stays 藉
    ("剃髮易服", "剃发易服"),
    ("五穀丰登", "五谷丰登"),
])
def test_reading_dependent_characters(src, expected):
    assert convert_text(src) == expected


@pytest.mark.parametrize("src,expected", [
    # 著 as aspect particle → 着.
    ("看著书", "看着书"),
    ("背负著", "背负着"),
    ("雨哗啦啦的下著", "雨哗啦啦的下着"),
    # 著 as zhù stays 著.
    ("著名的", "著名的"),
    ("他的著作", "他的著作"),
    ("成绩显著", "成绩显著"),
    ("土著居民", "土著居民"),
    # Both readings in one line.
    ("看著著名的原著", "看着著名的原著"),
])
def test_zhe_vs_zhu(src, expected):
    assert convert_text(src) == expected


@pytest.mark.parametrize("src,expected", [
    # A zhù bigram must not be protected when it straddles a word boundary:
    # the 著 belongs to the preceding verb, and the next char starts a new word.
    ("比划著名什么", "比划着名什么"),      # 比划+着, not 著名
    ("暗中谋划著名什么", "暗中谋划着名什么"),
    ("古籍写著作者的名字", "古籍写着作者的名字"),  # 写+着, not 著作
    ("他笑著称赞", "他笑着称赞"),           # 笑+着, not 著称
    ("讨论著事情", "讨论着事情"),           # 讨论+着, not 论著
    ("都是编著玩的", "都是编着玩的"),        # 编+着, not 编著
    # Book 106's Taiwanese-sourced chapters: verbs missing from the lookbehind
    # list, caught by the lookahead on what follows instead.
    ("赵兴梳理著名单", "赵兴梳理着名单"),     # 梳理+着 名单
    ("也在发挥著作用", "也在发挥着作用"),     # 发挥+着 作用
    ("便不应奔著名去", "便不应奔着名去"),     # 奔+着 名
    ("他盯著名额不放", "他盯着名额不放"),
    ("喊著名字", "喊着名字"),
    ("他们正写著作业", "他们正写着作业"),
    ("双方进行著作战", "双方进行着作战"),
    # 彰显/凸显/突显 + 着, not 显著 (book 182 ch18).
    ("身軀彰顯著霸道的力量之美", "身躯彰显着霸道的力量之美"),
    ("凸顯著她的身份", "凸显着她的身份"),
    # 配/佩 + 着 before 名贵 (book 187 ch1), not 著名; a real 著名贵族 survives.
    ("腰間配著名貴的玉佩", "腰间配着名贵的玉佩"),
    ("他是一位著名貴族", "他是一位著名贵族"),
    ("突顯著他的野心", "突显着他的野心"),
    # …while the genuine zhù readings still survive.
    ("这是一家著名单位", "这是一家著名单位"),
    ("她的著名单曲", "她的著名单曲"),
    ("以御力著称", "以御力著称"),
    ("这可是仙人著作的", "这可是仙人著作的"),
    ("理解经文著作者的心境", "理解经文著作者的心境"),
    ("抢她著作权", "抢她著作权"),
    ("效果显著", "效果显著"),
    ("效果明顯顯著", "效果明显显著"),
    ("以此彰顯著名品牌", "以此彰显著名品牌"),
    ("臭名昭著的盗贼", "臭名昭著的盗贼"),
])
def test_zhu_word_boundary_straddle(src, expected):
    assert convert_text(src) == expected


@pytest.mark.parametrize("src,expected", [
    # 著 closing a 《book title》 is the verb zhù, "authored by" — never the particle.
    ("《结丹心得——慎独道人著》", "《结丹心得——慎独道人著》"),
    ("《丹经·某某真人著》", "《丹经·某某真人著》"),
    # ...but a particle elsewhere in the same line still converts.
    ("他看著《结丹心得——慎独道人著》", "他看着《结丹心得——慎独道人著》"),
])
def test_zhu_before_closing_bracket(src, expected):
    assert convert_text(src) == expected


def test_idempotent():
    src = "看著書，乾净的大乾王朝，什么著名原著，乾坤袋"
    once = convert_text(src)
    assert convert_text(once) == once


def test_shapes_preserved():
    assert convert_text(None) is None
    assert convert_text(["乾净", "看著"]) == ["干净", "看着"]
    assert convert_text(123) == 123


def test_no_sentinel_leakage():
    """Private-use masking chars must never survive into output."""
    out = convert_text("大乾的著名原著，看著乾坤")
    assert "" not in out and "" not in out
    assert out == "大乾的著名原著，看着乾坤"


@pytest.mark.parametrize("src, expected", [
    # Book 106's qián terms, as a Taiwanese mirror serves them.
    ("乾朝至元", "乾朝至元"),
    ("來到了乾宮", "来到了乾宫"),
    ("乾轉界、五淵乾轉陣", "乾转界、五渊乾转阵"),
    ("羽皇昊乾", "羽皇昊乾"),
    ("乾位進，從乾門進去", "乾位进，从乾门进去"),
    ("丁乾戊坎己巽門", "丁乾戊坎己巽门"),
    # Book 169's Qian Kingdom and its emperor.
    ("乾國的國都，乾帝陛下", "乾国的国都，乾帝陛下"),
    # Book 180's Qianwu Universe Nation (Swallowed Star).
    ("一枚乾巫幣等於一千黑龍幣，乾巫道場", "一枚乾巫币等于一千黑龙币，乾巫道场"),
    ("吃了塊餅乾，乾巫宇宙國", "吃了块饼干，乾巫宇宙国"),
    # Book 184's names; 乾兒 "godson" and 乾糧 still fold.
    ("李乾風看了看徐乾，拿出乾糧給乾兒", "李乾风看了看徐乾，拿出干粮给干儿"),
    # Book 187: the 乾学 region and the 乾/坤 formation positions.
    ("乾學州界第一大宗", "乾学州界第一大宗"),
    ("餘下乾和坤兩個位置", "余下乾和坤两个位置"),
    ("乾皇震怒", "乾皇震怒"),
    # ...and 乾 "dry" in the same line still folds.
    ("乾轉界很乾淨", "乾转界很干净"),
    # 徵 = zhǐ, the pentatonic note.
    ("宮、商、角、徵、羽", "宫、商、角、徵、羽"),
    ("閭暝擅徵音，徵神音，以變徵調起手", "闾暝擅徵音，徵神音，以变徵调起手"),
    ("八徵日輪、血徵", "八徵日轮、血徵"),
    ("徵兵", "征兵"),
    # 著 zhù: 著书 and the year name 著雍; the particle still converts.
    ("道樹著書，著雍祭靈", "道树著书，著雍祭灵"),
    ("看著書", "看着书"),
    ("著書立說", "著书立说"),
    # Bare 著书 is verb + particle + book far more often than "to write books".
    ("包裹著書本，手捲著書，要學著書里", "包裹着书本，手卷着书，要学着书里"),
])
def test_book106_terms(src, expected):
    assert convert_text(src) == expected
    assert convert_text(expected) == expected


@pytest.mark.parametrize("src, expected", [
    # One OpenCC pass leaves these: 徵調 is in its dictionary as the music term
    # 徵调, and a matched neighbouring phrase shadows 於. Book 175 ch48, book 173
    # ch13, book 135.
    ("臨時徵調你們七人作戰", "临时征调你们七人作战"),
    ("直接徵調一批", "直接征调一批"),
    ("有數倍於單系星塵的魔力容量", "有数倍于单系星尘的魔力容量"),
    ("側重於單打獨鬥", "侧重于单打独斗"),
    # ...while the second pass never touches a 乾 the first pass kept
    # (乾縣 has its own test below).
    ("乾隆年間，扭轉乾坤", "乾隆年间，扭转乾坤"),
    ("建的，乾清宮掛的那塊匾", "建的，乾清宫挂的那块匾"),
    # ...and 乾 "dry" still folds on the first pass.
    ("乾淨的乾糧", "干净的干粮"),
    # The pentatonic scale is untouched. (A bare music-term 徵調 now folds to
    # 征调 too: requisition is the reading in every stored chapter; the music
    # terms books actually use are masked — 變徵, 徵音.)
    ("宮商角徵羽", "宫商角徵羽"),
    # The second pass would emit extension-plane glyphs here (𩽾𩾌); the BMP
    # guard still applies to the combined result.
    ("深海鮟鱇魚", "深海鮟鱇鱼"),
])
def test_second_pass(src, expected):
    assert convert_text(src) == expected
    assert convert_text(expected) == expected


def test_second_pass_keeps_first_pass_qian():
    # 乾縣 (Qian County): the first pass recognises qián on the traditional
    # text and gives 乾县; a bare second pass would fold it to 干县. Forward
    # only — OpenCC folds an already-simplified 乾县 on any single pass, and
    # only PROTECTED_TERMS could change that.
    assert convert_text("乾縣的乾陵") == "乾县的乾陵"


@pytest.mark.parametrize("src, expected", [
    # t2s would emit extension-plane glyphs (𫆏 𫘦𬳿 𫄸 𫄧 𫛪) here.
    ("鬼死為聻", "鬼死为聻"),
    ("騊駼宮", "騊駼宫"),
    ("纁裳、綖、鼠化為鴽", "纁裳、綖、鼠化为鴽"),
])
def test_no_extension_plane_output(src, expected):
    out = convert_text(src)
    assert out == expected
    assert all(ord(c) <= 0xFFFF for c in out)


def test_tai_variant_is_simplified():
    """t2s leaves 擡 alone (it files it as a variant); Simplified writes 抬."""
    assert convert_text("他猛擡頭，合力擡動茶几。") == "他猛抬头，合力抬动茶几。"
    assert convert_text("抬头") == "抬头"
