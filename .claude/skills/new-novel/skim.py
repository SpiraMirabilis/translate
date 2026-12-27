"""Find common name candidates, panel layouts and matching lines in an audit snapshot."""

import re
from collections import Counter
from workup import ROOT, load, parser

SURNAMES = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜谢邹范彭鲁苏潘葛马方任袁柳史唐薛雷贺倪汤罗郝安常傅余顾孟黄萧尹林钟徐高夏丁白梁齐叶江小红黑伏"


def main():
    cli = parser(__doc__)
    cli.add_argument("pattern", nargs="?", default="岁|年龄|我叫|【姓名|【身份")
    cli.add_argument("--start", type=int, default=1)
    cli.add_argument("--end", type=int)
    cli.add_argument("--limit", type=int, default=60)
    cli.add_argument("--context", type=int, default=0)
    args = cli.parse_args()
    pattern = re.compile(args.pattern)
    rows = load(ROOT / "logs" / f"b{args.book_id}" / "snapshot.json")[
        args.start - 1 : args.end
    ]
    text = "\n".join(x for r in rows for x in r["lines"])
    print(
        "Candidates",
        Counter(
            re.findall(
                "([" + SURNAMES + "][一-鿿]{1,2})(?=[，。！？：「」、说道看笑问的])",
                text,
            )
        ).most_common(args.limit),
    )
    print(
        "Fields",
        Counter(re.findall("【([^【】\\n]{1,12})：", text)).most_common(args.limit),
    )
    hits = 0
    for r in rows:
        lines = r["lines"]
        for k, line in enumerate(lines):
            if pattern.search(line):
                if hits < args.limit:
                    print(
                        r["number"],
                        k,
                        " ".join(
                            lines[max(0, k - args.context) : k + args.context + 1]
                        ),
                    )
                hits += 1
    print("Matches", hits)


if __name__ == "__main__":
    main()
