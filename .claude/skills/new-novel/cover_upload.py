"""Preview or upload one selected cover through the admin API. Verify original and all configured sizes."""

from io import BytesIO
from PIL import Image
from workup import ROOT, Workup, identity, parser, require
from cover_images import SIZES

EXT = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp"}


def inspect(data):
    require(0 < len(data) <= 25 * 1024**2, "Empty cover or larger than 25 MiB")
    with Image.open(BytesIO(data)) as im:
        require(im.format in EXT, f"Unsupported format {im.format}")
        im.load()
        return im.format, im.size


def verify(root, bid, data, rel):
    require((root / rel).read_bytes() == data, "Stored original differs")
    for kind, box in SIZES.items():
        path = root / "covers" / f"{bid}_{kind}.webp"
        fmt, size = inspect(path.read_bytes())
        require(
            fmt == "WEBP" and all(0 < x <= y for x, y in zip(size, box)),
            f"Invalid {path}",
        )
        print(kind, size)


def main():
    cli = parser(__doc__, write=True)
    cli.add_argument("image", help="file in logs/bN/ or absolute path")
    cli.add_argument(
        "--replace", action="store_true", help="allow replacing a different cover"
    )
    args = cli.parse_args()
    w = Workup(args)
    path = w.file(args.image)
    data = path.read_bytes()
    fmt, size = inspect(data)
    rel = f"covers/{w.id}.{EXT[fmt]}"
    old = w.book.get("cover_image")
    same = old == rel and (ROOT / rel).is_file() and (ROOT / rel).read_bytes() == data
    print(path, fmt, size, "current", old, "target", rel)
    if same:
        verify(ROOT, w.id, data, rel)
        print("Already installed")
        return
    require(
        not old or args.replace,
        "A different cover exists. Review before using --replace.",
    )
    if not args.apply:
        return
    import t9_client

    endpoint = f"/api/books/{w.id}"
    with t9_client.client(timeout=120) as api:
        live = api.get(endpoint).raise_for_status().json()
        require(
            identity(live) == w.identity and live.get("cover_image") == old,
            "Admin book changed",
        )
        files = {"file": (path.name, data, Image.MIME[fmt])}
        api.post(endpoint + "/cover", files=files).raise_for_status()
        live = api.get(endpoint).raise_for_status().json()
        require(
            identity(live) == w.identity
            and live["cover_image"] == w.refresh()["cover_image"] == rel,
            "Cover verification failed",
        )
    verify(ROOT, w.id, data, rel)


if __name__ == "__main__":
    main()
