"""Site Ad Stripper (modules/twkan.py) with its default patterns.

The ad lines are real ones from the scraper's cross-source check (chapter 1 of
我在精神病院學斬神 and 天官賜福 from twkan, uukanshu and novels.com.tw). Each
case runs in Traditional and in Simplified, because Trad→Simp runs before this
module for books that convert.
"""
import pytest

from modules.twkan import TwkanModule, _parse_patterns
from trad_simp import convert_text


def strip(lines):
    """Run the module with no stored settings, i.e. the schema defaults."""
    return TwkanModule().transform_source_lines(list(lines), {"module_settings": {}})


SCRIPTS = [pytest.param(lambda s: s, id="trad"), pytest.param(convert_text, id="simp")]


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("ad, cleaned", [
    # twkan: 69shux marker spliced into a story line, with a trailing 閱讀
    ("炎炎八月。𝟨𝟫𝙨𝙝𝙪𝙭.𝙘𝙤𝙢閱讀", "炎炎八月。"),
    # twkan: marker inside the closing quote
    ("「哦。𝟨𝟫𝕤𝕙𝕦𝕩.𝕔𝕠𝕞」", "「哦。」"),
    # uukanshu: literal backslash-n plus a full-width COM after the sentence
    ("炎炎八月。.\\nＣＯＭ", "炎炎八月。"),
    # ixdzs.tw (book 177): the site name glued onto the end of a sentence…
    ("可她萬沒想到，這還不是最離譜的。新筆趣閣", "可她萬沒想到，這還不是最離譜的。"),
    # …or between a sentence and its closing quote
    ("「大師兄好強啊！」新筆趣閣", "「大師兄好強啊！」"),
    # twkan (book 203): the ad-slot script call, glued on or after a space
    ("身體近乎呈90°彎曲，正在忙碌著。loadAdv(11,0);", "身體近乎呈90°彎曲，正在忙碌著。"),
    ("滿是撕裂開口的面部， loadAdv(10,0);", "滿是撕裂開口的面部， "),
    ("聲音徹底冷了下來。<script>loadAdv(5,0);</script>", "聲音徹底冷了下來。"),
    ("想別的辦法。loadAdv(7,3)他說：「走；快走；」", "想別的辦法。他說：「走；快走；」"),
])
def test_inline_markers_are_cut_and_the_sentence_kept(script, ad, cleaned):
    assert strip(["前一行。", script(ad), "後一行。"]) == ["前一行。", script(cleaned), "後一行。"]


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("ad", [
    "【記住本站域名 讀台灣好書上台灣小說網，ⓣⓦⓚⓐⓝ.ⓒⓞⓜ超省心 】",  # twkan banner
    "這章沒有結束，請點擊下一頁繼續閱讀！",                          # twkan page-break notice
    "繁體小說網首發",                                                # novels.com.tw watermark
    # twkan banner with the domain in Armenian lookalikes (book 182 ch7)
    "本書首發 看台灣小說認準台灣小說網，էաҟąղ.çօʍ超順暢 ,提供給你無錯章節，無亂序章節的閱讀體驗",
])
def test_ad_lines_are_deleted(script, ad):
    assert strip(["前一行。", script(ad), "後一行。"]) == ["前一行。", "後一行。"]


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("ad", [
    # TWKAN sometimes joins the next indented banner to the story (260 ch2/87, 259 ch12).
    "【寫到這裡我希望讀者記一下我們域名 追台灣小說神器台灣小說網，ⓣⓦⓚⓐⓝ.ⓒⓞⓜ超靠譜 】",
    " 台灣小說網解書荒，t̸̸w̸̸k̸̸a̸̸n̸̸.c̸̸o̸̸m̸̸超方便",
    "GOOGLE搜索TWKAN",
    "（請記住 台灣小說網體驗佳，𝔱𝔴𝔨𝔞𝔫.𝔠𝔬𝔪輕鬆讀 網站，觀看最快的章節更新）",
    " 海量台灣小說在台灣小說網，𝖙𝖜𝖐𝖆𝖓.𝖈𝖔𝖒等你尋",
])
def test_joined_twkan_banner(script, ad):
    indent = "\u2003\u2003"
    story = indent + "「因為你喜歡我。」"
    lines = [indent + ad, story + indent + ad, story + indent + ad + indent + "後文。"]
    once = strip(list(map(script, lines)))
    assert once == list(map(script, [story, story + indent + "後文。"]))
    assert strip(once) == once


def test_joined_twkan_banner_obeys_book_rules():
    line = "正文。\u2003\u2003GOOGLE搜索TWKAN"
    def run(patterns):
        ctx = {"module_settings": {"twkan": {"line_delete_patterns": patterns}}}
        return TwkanModule().transform_source_lines([line], ctx)

    assert run("") == [line]
    assert run("twkan") == ["正文。"]
    assert run("twkan\n正文") == []
    assert run("GOOGLE") == []


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("line", [
    "他繼續閱讀這本書，直到深夜。",
    "“我懂了，他在cos盲僧！”",
    "這章的內容還沒有結束。",
    "他打開網頁，輸入了一個.com結尾的網址。",
    "這本繁體小說很好看。",
    "他在筆趣閣看過這本書。",   # the bare site name without 新 is left alone
    "台灣的小說很好看。",
    "他在控制台輸入loadAdvanced(config);然後回車。",
])
def test_real_text_is_left_alone(script, line):
    lines = ["前一行。", script(line)]
    assert strip(lines) == lines


def test_idempotent():
    once = strip(["炎炎八月。𝟨𝟫𝙨𝙝𝙪𝙭.𝙘𝙤𝙢閱讀", "繁體小說網首發", "正文。"])
    assert strip(once) == once == ["炎炎八月。", "正文。"]


def test_default_comment_lines_are_not_patterns():
    for field in TwkanModule.settings_schema:
        if field["type"] != "textarea":
            continue
        default = field["default"]
        assert any(l.startswith("#") for l in default.splitlines()), field["key"]
        patterns = _parse_patterns(default)
        assert patterns and not any(p.startswith("#") for p in patterns), field["key"]


# --- strip_trailing_junk (opt-in per book; book 187's decorated 69shux markers) ---

from modules.twkan import strip_trailing_junk


def strip_with_junk(lines):
    ctx = {"module_settings": {"twkan": {"strip_trailing_junk": True}}}
    return TwkanModule().transform_source_lines(list(lines), ctx)


@pytest.mark.parametrize("line, cleaned", [
    # tail after the sentence, decoration on both sides
    ("道历两万零二十二年，九月初十。ıllıllı ❻➈รⒽ𝓤x.¢𝔬𝔪 ıllıllı", "道历两万零二十二年，九月初十。"),
    ("这种话墨画当然不会傻傻地说出来。♡👽 ➅➈𝐒Ħ𝔲Ⓧ.ᑕ𝓸ᗰ 🍬🍬", "这种话墨画当然不会傻傻地说出来。"),
    # emoji pair with no domain at all
    ("各式各样的东西，让人目不暇接。♚♞  🐻💝", "各式各样的东西，让人目不暇接。"),
    # inside dialogue: the closing quote stays
    ("「前面有妖兽，要绕下远路。🍭💜 ➅❾𝐒卄Ｕx.Č𝐎𝔪 🐜★」", "「前面有妖兽，要绕下远路。」"),
    # lookalike ideographs (丂 乂) inside the marker are not Chinese text
    ("价格最终定在了十枚。◦•●◉✿ ➅➈丂н𝔲x.Ć𝐨м ✿◉●•◦", "价格最终定在了十枚。"),
    # spliced mid-paragraph
    ("境界不足者慎学。▀▄▀▄▀▄ ➅９𝔰ʰยx.𝕔𝐎ϻ ▄▀▄▀▄▀若是境界不够", "境界不足者慎学。若是境界不够"),
    # a decoration full of middle dots, mid-sentence
    ("阵法也不多。(¯`·.¸¸.·´¯`··´¯`·.¸¸.·´¯)这个阵师的水准", "阵法也不多。这个阵师的水准"),
])
def test_trailing_junk_is_stripped(line, cleaned):
    assert strip_trailing_junk(line) == cleaned
    assert strip_trailing_junk(cleaned) == cleaned


@pytest.mark.parametrize("line", [
    "谢谢大家的收藏、推荐和追读哦~(=^_^=)",   # ASCII kaomoji in an author's note
    "他的编号是ＩＤ：１２３４５６。",           # fullwidth letters and digits
    "「……」",
    "→",
    "M4卡宾枪响了。",
    "她哼着歌♪",                                 # a single symbol stays
    "约翰·史密斯走了进来。",                     # a name's middle dot stays
])
def test_trailing_junk_keeps_real_text(line):
    assert strip_trailing_junk(line) == line


def test_marker_only_line_is_dropped():
    assert strip_trailing_junk("  𝟨𝟫sɥnx˙ɔoɯ") is None


def test_trailing_junk_is_off_by_default():
    line = "让人目不暇接。♚♞  🐻💝"
    assert strip([line]) == [line]
    assert strip_with_junk(["前一行。", line, " 𝟨𝟫sɥnx˙ɔoɯ"]) == ["前一行。", "让人目不暇接。"]


def test_filter_lines_pure_behavior():
    from strip_queue_confusable_lines import filter_lines

    content = "keep this line\ntwkan.com spam here\nkeep this too"
    new_content, removed = filter_lines(content, lambda line: "twkan" in line)
    assert removed == ["twkan.com spam here"]
    assert "twkan" not in new_content
    assert "keep this line" in new_content and "keep this too" in new_content


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("before, after", [
    ("地上。閱讀М", "地上。"),
    ("「晚上好。閱讀М歡迎收聽」", "「晚上好。歡迎收聽」"),
    ("「是。閱讀」她說。", "「是。」她說。"),
    ("【遵守的。閱讀】", "【遵守的。】"),
    ("喊聲。閱讀  ", "喊聲。  "),
    ("讀完了。閱讀使人快樂。", "讀完了。閱讀使人快樂。"),
    ("請繼續閱讀。閱讀M碼說明。", "請繼續閱讀。閱讀M碼說明。"),
])
def test_opening_reading_marker(script, before, after):
    module = TwkanModule()
    ctx = {"module_settings": {"twkan": {"strip_opening_reading": True}}}
    lines = ["「誰？」", "", script(before), script("第二句。閱讀")]
    assert strip(lines) == lines
    expected = [lines[0], "", script(after), lines[-1]]
    assert module.transform_source_lines(lines, ctx) == expected
    assert module.transform_source_lines(expected, ctx) == expected


@pytest.mark.parametrize("script", SCRIPTS)
def test_twkan_domainless_banners(script):
    ads = [
        "【默唸三遍網址 請問記住了嗎？沒記住的話下章我再問一遍。69🅂🄷🅄🅇.🄲🄾🄼最好幫我分享到Facebook哦】",
        "【章節開始的時候讓你默唸三遍還記得嗎？分享臉書可能有驚喜哦】",
        "【如果您喜歡本小說，希望您動動小手分享到臉書Facebook，作者感激不盡。】",
        "請記住本書首發域名：。_",
        "中文域名一鍵直達",
    ]
    story = script("他在Facebook上分享了網址。")
    assert strip([story, *map(script, ads)]) == [story]


@pytest.mark.parametrize("script", SCRIPTS)
def test_suduguu_banners(script):
    ads = [
        "【寫到這裡我希望讀者記一下我們域名 書海量，?????.???任你挑 】",
        "（ 超給力，??????????.??????書庫廣 網站，）",
        "（ 解書荒，?????????????????n????.c????o????m????超實用 網站，）",
        "本書首發 解書荒，?????????????????n????.c????o????m????超實用 ,提供給你無錯章節，無亂序章節的閱讀體驗",
        "本書首發 超實用，??????????.??????輕鬆看 ,提供給你無錯章節，無亂序章節的閱讀體驗",
    ]
    story = script("他走了。")
    assert strip([story, *map(script, ads)]) == [story]
    # The arrow marker is cut out, so prose sharing its line survives.
    assert strip([story + "→??????????.??????"]) == [story]


@pytest.mark.parametrize("script", SCRIPTS)
def test_suduguu_patterns_keep_real_text(script):
    lines = [script(l) for l in (
        "有這種素質幹嘛要當四分衛？？？？？」", "“？？？？？”", "「啊?????」", "HP 50→30",
        "讀者寫的，大家書荒的話可以去支持一下。", "這本書首發當天就賣光了。",
        "（他打開了那個網站，）", "（這是什麼????）他問。")]
    assert strip(lines) == lines
